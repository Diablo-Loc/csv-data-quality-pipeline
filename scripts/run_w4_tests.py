"""Week 4 Automated End-to-End Benchmark, Resilience, Concurrency & Log Export Runner.

Runs against the live deployed CloudFormation stack (`csv-quality-pipeline`, `us-east-1`):
  - Phase A: Scale benchmark (10 KB, 1 MB, 10 MB, 45 MB) via real S3 Event -> Step Functions E2E
  - Phase B: Oversize guardrail (> 50 MB: 52 MB file rejected by TriggerLambda)
  - Phase C: S3 duplicate redelivery idempotency check (`ExecutionAlreadyExists`)
  - Phase D: Cross-upload duplicate protection (`skipped_existing_count == expected_valid`)
  - Phase E: Concurrent uploads (4 parallel files, respecting Learner Lab <= 10 concurrency limit)
  - Phase F: Lambda RAM/cost optimization experiment on 45 MB (1024 MB vs 1769 MB)
  - Phase G: Export CloudWatch Logs (.txt), Step Functions executions (.json), and Cost Explorer (.json/.txt)

Usage:
  python scripts/run_w4_tests.py --region us-east-1
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = REPO_ROOT / ".build" / "benchmarks"
EVIDENCE_W4 = REPO_ROOT / "evidence" / "w4"
EVIDENCE_COST = REPO_ROOT / "evidence" / "cost_cleanup"

# AWS Lambda x86_64 pricing in us-east-1 (per GB-second & per request)
LAMBDA_PRICE_PER_GB_SEC = 0.0000166667
LAMBDA_PRICE_PER_REQ = 0.0000002

REPORT_RE = re.compile(
    r"REPORT RequestId:\s+(?P<req>\S+)\s+Duration:\s+(?P<dur>[\d.]+)\s+ms\s+"
    r"Billed Duration:\s+(?P<billed>\d+)\s+ms\s+Memory Size:\s+(?P<mem>\d+)\s+MB\s+"
    r"Max Memory Used:\s+(?P<maxmem>\d+)\s+MB(?:\s+Init Duration:\s+(?P<init>[\d.]+)\s+ms)?"
)


def _deterministic_exec_name(bucket: str, key: str, etag: str) -> tuple[str, str]:
    clean_etag = etag.strip('"')
    digest = hashlib.sha256(f"{bucket}/{key}:{clean_etag}".encode("utf-8")).hexdigest()[:24]
    return f"job-{digest}", f"csv-{digest}"


def _wait_execution(sfn_client, sfn_arn: str, exec_name: str, timeout_sec: int = 360) -> dict[str, Any]:
    exec_arn = sfn_arn.replace(":stateMachine:", ":execution:") + f":{exec_name}"
    deadline = time.time() + timeout_sec
    last_err = None
    while time.time() < deadline:
        try:
            desc = sfn_client.describe_execution(executionArn=exec_arn)
            if desc["status"] != "RUNNING":
                return desc
        except ClientError as exc:
            last_err = exc
        time.sleep(2)
    raise TimeoutError(f"Execution {exec_name} did not finish within {timeout_sec}s (last_err={last_err})")


def _upload_and_track(s3_client, sfn_client, input_bucket: str, sfn_arn: str, local_path: Path, s3_key: str) -> dict[str, Any]:
    t_up0 = time.perf_counter()
    s3_client.upload_file(str(local_path), input_bucket, s3_key)
    upload_sec = round(time.perf_counter() - t_up0, 2)

    head = s3_client.head_object(Bucket=input_bucket, Key=s3_key)
    etag = str(head["ETag"]).strip('"')
    size_bytes = int(head["ContentLength"])
    job_id, exec_name = _deterministic_exec_name(input_bucket, s3_key, etag)

    desc = _wait_execution(sfn_client, sfn_arn, exec_name, timeout_sec=960)
    e2e_ms = int((desc["stopDate"] - desc["startDate"]).total_seconds() * 1000)
    output_raw = desc.get("output", "{}")
    output_json = json.loads(output_raw) if output_raw else {}

    return {
        "file": local_path.name,
        "s3_key": s3_key,
        "etag": etag,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 3),
        "upload_sec": upload_sec,
        "job_id": job_id,
        "execution_name": exec_name,
        "status": desc["status"],
        "e2e_ms": e2e_ms,
        "sfn_output_bytes": len(output_raw.encode("utf-8")),
        "output": output_json,
    }


def _export_lambda_logs(logs_client, fn_name: str, start_ms: int, out_path: Path) -> list[dict[str, Any]]:
    log_group = f"/aws/lambda/{fn_name}"
    events: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {"logGroupName": log_group, "startTime": start_ms}
    while True:
        resp = logs_client.filter_log_events(**kwargs)
        events.extend(resp.get("events", []))
        token = resp.get("nextToken")
        if not token:
            break
        kwargs["nextToken"] = token

    lines = [
        f"LogGroup: {log_group}",
        f"ExportedAtUTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        f"EventCount: {len(events)}",
        "=" * 90,
    ]
    reports: list[dict[str, Any]] = []
    for ev in events:
        ts = datetime.fromtimestamp(ev["timestamp"] / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        msg = ev["message"].rstrip("\n")
        lines.append(f"[{ts}] {msg}")
        m = REPORT_RE.search(msg)
        if m:
            reports.append(
                {
                    "timestamp": ts,
                    "request_id": m.group("req"),
                    "duration_ms": float(m.group("dur")),
                    "billed_ms": int(m.group("billed")),
                    "memory_mb": int(m.group("mem")),
                    "max_memory_mb": int(m.group("maxmem")),
                    "init_ms": float(m.group("init")) if m.group("init") else None,
                }
            )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return reports


def _calc_lambda_usd(memory_mb: int, billed_ms: int) -> float:
    gb_sec = (memory_mb / 1024.0) * (billed_ms / 1000.0)
    return gb_sec * LAMBDA_PRICE_PER_GB_SEC + LAMBDA_PRICE_PER_REQ


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Week 4 live AWS benchmarks and export text evidence.")
    parser.add_argument("--region", default="us-east-1", choices=["us-east-1", "us-west-2"])
    parser.add_argument("--stack-name", default="csv-quality-pipeline")
    parser.add_argument(
        "--only-45mb",
        action="store_true",
        help="Run only the tuned 45 MB end-to-end verification and export w4_45mb_tuned_result.json",
    )
    args = parser.parse_args()

    if not (BENCH_DIR / "bench_45mb.csv").exists():
        print("[ERROR] Benchmark files missing. Run: python scripts/generate_test_data.py --suite")
        return 1

    EVIDENCE_W4.mkdir(parents=True, exist_ok=True)
    EVIDENCE_COST.mkdir(parents=True, exist_ok=True)

    session = boto3.Session(region_name=args.region)
    sts = session.client("sts")
    cfn = session.client("cloudformation")
    s3 = session.client("s3")
    sfn = session.client("stepfunctions")
    lmb = session.client("lambda")
    logs = session.client("logs")
    ce = session.client("ce", region_name="us-east-1")

    identity = sts.get_caller_identity()
    account_id = identity["Account"]
    stack = cfn.describe_stacks(StackName=args.stack_name)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}

    input_bucket = outputs["InputBucketName"]
    reports_bucket = outputs["ReportsBucketName"]
    sfn_arn = outputs["StateMachineArn"]

    run_start_ms = int(time.time() * 1000) - 5000
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    print("=" * 82)
    print(f"WEEK 4 LIVE AWS BENCHMARK & VERIFICATION | {now_str}")
    print(f"Account: {account_id} | Region: {args.region} | Stack: {args.stack_name}")
    print("=" * 82)

    if args.only_45mb:
        print("\n[Tuned 45 MB E2E] Uploading bench_45mb.csv as uploads/bench/bench_45mb_tuned.csv...")
        local_45 = BENCH_DIR / "bench_45mb.csv"
        rec = _upload_and_track(s3, sfn, input_bucket, sfn_arn, local_45, "uploads/bench/bench_45mb_tuned.csv")
        out = rec["output"]
        rep_html_key = out.get("report_html_key")
        err_csv_key = out.get("errors_csv_key")
        stg_key = out.get("valid_staging_key")
        rec["artifacts_bytes"] = {
            "report_html": s3.head_object(Bucket=reports_bucket, Key=rep_html_key)["ContentLength"] if rep_html_key else 0,
            "errors_full_csv": s3.head_object(Bucket=reports_bucket, Key=err_csv_key)["ContentLength"] if err_csv_key else 0,
            "valid_csv_gz": s3.head_object(Bucket=reports_bucket, Key=stg_key)["ContentLength"] if stg_key else 0,
        }
        print("Waiting 12s for CloudWatch Logs flush...")
        time.sleep(12)
        load_reps = _export_lambda_logs(logs, "csv-val-loader", run_start_ms, EVIDENCE_W4 / "w4_cloudwatch_logs_loader_45mb_tuned.txt")
        val_reps = _export_lambda_logs(logs, "csv-val-validator", run_start_ms, EVIDENCE_W4 / "w4_cloudwatch_logs_validator_45mb_tuned.txt")
        rec["validator_cw_reports"] = val_reps
        rec["loader_cw_reports"] = load_reps
        (EVIDENCE_W4 / "w4_45mb_tuned_result.json").write_text(
            json.dumps(rec, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        print(
            f"[RESULT] status={rec['status']} | e2e={rec['e2e_ms']}ms | validate={out.get('duration_ms')}ms | "
            f"load={out.get('load_duration_ms')}ms | rows={out.get('total_rows')} "
            f"(valid={out.get('valid_count')}, written={out.get('written_count')}, skipped={out.get('skipped_existing_count')}, err={out.get('error_count')}) | "
            f"sfn_payload={rec['sfn_output_bytes']}B"
        )
        if load_reps:
            print("Loader CW REPORT:", load_reps[-1])
        return 0

    results: dict[str, Any] = {
        "timestamp_utc": now_str,
        "account_id": account_id,
        "region": args.region,
        "stack_name": args.stack_name,
        "scale_benchmarks": [],
        "oversize_guardrail": {},
        "idempotency_redelivery": {},
        "cross_upload_duplicate": {},
        "concurrent_uploads": [],
        "memory_optimization": {},
    }

    # --- PHASE A: Scale benchmarks (10 KB -> 1 MB -> 10 MB -> 45 MB) ---
    print("\n[Phase A] Scale Benchmarks via live S3 Event -> Step Functions E2E...")
    for fname in ("bench_10kb.csv", "bench_1mb.csv", "bench_10mb.csv", "bench_45mb.csv"):
        local_f = BENCH_DIR / fname
        s3_key = f"uploads/bench/{fname}"
        print(f"  -> Uploading & tracking {fname} ({local_f.stat().st_size / (1024 * 1024):.3f} MB)...")
        rec = _upload_and_track(s3, sfn, input_bucket, sfn_arn, local_f, s3_key)
        out = rec["output"]
        # Capture S3 report artifact sizes
        rep_html_key = out.get("report_html_key")
        err_csv_key = out.get("errors_csv_key")
        stg_key = out.get("valid_staging_key")
        rec["artifacts_bytes"] = {
            "report_html": s3.head_object(Bucket=reports_bucket, Key=rep_html_key)["ContentLength"] if rep_html_key else 0,
            "errors_full_csv": s3.head_object(Bucket=reports_bucket, Key=err_csv_key)["ContentLength"] if err_csv_key else 0,
            "valid_csv_gz": s3.head_object(Bucket=reports_bucket, Key=stg_key)["ContentLength"] if stg_key else 0,
        }
        results["scale_benchmarks"].append(rec)
        print(
            f"     [OK] {rec['status']} | e2e={rec['e2e_ms']}ms | validate={out.get('duration_ms')}ms | "
            f"load={out.get('load_duration_ms')}ms | rows={out.get('total_rows')} "
            f"(valid={out.get('valid_count')}, written={out.get('written_count')}, err={out.get('error_count')}) | "
            f"sfn_payload={rec['sfn_output_bytes']}B"
        )

    # --- PHASE B: Oversize guardrail (> 50 MB) ---
    print("\n[Phase B] Oversize Guardrail Test (52 MB > 50 MB limit)...")
    oversize_f = BENCH_DIR / "bench_52mb_oversize.csv"
    oversize_key = "uploads/bench/bench_52mb_oversize.csv"
    s3.upload_file(str(oversize_f), input_bucket, oversize_key)
    head_over = s3.head_object(Bucket=input_bucket, Key=oversize_key)
    over_job, over_exec = _deterministic_exec_name(input_bucket, oversize_key, head_over["ETag"])
    time.sleep(10)
    exec_started = True
    try:
        sfn.describe_execution(executionArn=sfn_arn.replace(":stateMachine:", ":execution:") + f":{over_exec}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ExecutionDoesNotExist":
            exec_started = False
        else:
            raise
    results["oversize_guardrail"] = {
        "file": oversize_f.name,
        "size_bytes": int(head_over["ContentLength"]),
        "size_mb": round(int(head_over["ContentLength"]) / (1024 * 1024), 3),
        "step_functions_started": exec_started,
        "expected_rejected": not exec_started,
    }
    print(f"  [OK] 52 MB upload -> Step Functions started = {exec_started} (expected False)")

    # --- PHASE C: Duplicate S3 Event Redelivery Idempotency ---
    print("\n[Phase C] S3 Event Redelivery Idempotency Test...")
    b10 = results["scale_benchmarks"][0]
    redelivery_event = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": input_bucket},
                    "object": {"key": b10["s3_key"], "size": b10["size_bytes"], "eTag": b10["etag"]},
                }
            }
        ]
    }
    inv = lmb.invoke(FunctionName="csv-val-trigger", Payload=json.dumps(redelivery_event).encode("utf-8"))
    redelivery_resp = json.loads(inv["Payload"].read().decode("utf-8"))
    results["idempotency_redelivery"] = redelivery_resp
    print(
        f"  [OK] Redelivered {b10['s3_key']} -> started={len(redelivery_resp['started'])}, "
        f"skipped_duplicate={len(redelivery_resp['skipped_duplicate'])} (expected 0, 1)"
    )

    # --- PHASE D: Cross-Upload Duplicate Protection ---
    print("\n[Phase D] Cross-Upload Duplicate Protection Test (re-upload 10 KB under new key)...")
    reup_rec = _upload_and_track(
        s3, sfn, input_bucket, sfn_arn, BENCH_DIR / "bench_10kb.csv", "uploads/bench/bench_10kb_reupload.csv"
    )
    results["cross_upload_duplicate"] = reup_rec
    re_out = reup_rec["output"]
    print(
        f"  [OK] {reup_rec['status']} | written={re_out.get('written_count')} "
        f"(expected 0), skipped_existing={re_out.get('skipped_existing_count')} (expected 73)"
    )

    # --- PHASE E: Concurrent Uploads (4 parallel files <= 10 Lab limit) ---
    print("\n[Phase E] Concurrent Uploads Test (4 parallel files, respecting <= 10 Lab limit)...")
    conc_files = [BENCH_DIR / f"concurrent_0{i}.csv" for i in range(1, 5)]
    t_conc0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(_upload_and_track, s3, sfn, input_bucket, sfn_arn, f, f"uploads/concurrent/{f.name}")
            for f in conc_files
        ]
        conc_results = [f.result() for f in futs]
    conc_wall_ms = int((time.perf_counter() - t_conc0) * 1000)
    results["concurrent_uploads"] = {
        "parallel_files": len(conc_results),
        "total_wall_ms": conc_wall_ms,
        "all_succeeded": all(r["status"] == "SUCCEEDED" for r in conc_results),
        "runs": conc_results,
    }
    print(f"  [OK] 4 concurrent executions finished in {conc_wall_ms}ms | all_succeeded={results['concurrent_uploads']['all_succeeded']}")

    # --- PHASE F: Memory / Cost Optimization Experiment on 45 MB (1024 MB vs 1769 MB) ---
    print("\n[Phase F] Lambda Memory Optimization Experiment on 45 MB (1024 MB vs 1769 MB)...")
    opt_payload_1024 = {
        "job_id": "job-w4-opt-1024mb",
        "bucket": input_bucket,
        "key": "uploads/bench/bench_45mb.csv",
        "reports_bucket": reports_bucket,
    }
    inv_1024 = lmb.invoke(FunctionName="csv-val-validator", Payload=json.dumps(opt_payload_1024).encode("utf-8"))
    out_1024 = json.loads(inv_1024["Payload"].read().decode("utf-8"))

    # Temporarily scale ValidateCSV to 1769 MB (1 full vCPU) and measure
    lmb.update_function_configuration(FunctionName="csv-val-validator", MemorySize=1769)
    lmb.get_waiter("function_updated_v2").wait(FunctionName="csv-val-validator")

    opt_payload_1769 = {
        "job_id": "job-w4-opt-1769mb",
        "bucket": input_bucket,
        "key": "uploads/bench/bench_45mb.csv",
        "reports_bucket": reports_bucket,
    }
    inv_1769 = lmb.invoke(FunctionName="csv-val-validator", Payload=json.dumps(opt_payload_1769).encode("utf-8"))
    out_1769 = json.loads(inv_1769["Payload"].read().decode("utf-8"))

    # Restore baseline 1024 MB
    lmb.update_function_configuration(FunctionName="csv-val-validator", MemorySize=1024)
    lmb.get_waiter("function_updated_v2").wait(FunctionName="csv-val-validator")

    # Wait briefly for CloudWatch Logs flush before exporting
    print("\n[Phase G] Waiting 12s for CloudWatch Logs flush, then exporting text & JSON evidence...")
    time.sleep(12)

    trig_reports = _export_lambda_logs(logs, "csv-val-trigger", run_start_ms, EVIDENCE_W4 / "w4_cloudwatch_logs_trigger.txt")
    val_reports = _export_lambda_logs(logs, "csv-val-validator", run_start_ms, EVIDENCE_W4 / "w4_cloudwatch_logs_validator.txt")
    load_reports = _export_lambda_logs(logs, "csv-val-loader", run_start_ms, EVIDENCE_W4 / "w4_cloudwatch_logs_loader.txt")

    # Match memory optimization REPORT entries (last 1024 MB vs 1769 MB runs)
    rep_1024 = next((r for r in reversed(val_reports) if r["memory_mb"] == 1024), None)
    rep_1769 = next((r for r in reversed(val_reports) if r["memory_mb"] == 1769), None)
    results["memory_optimization"] = {
        "mem_1024mb": {
            "handler_duration_ms": out_1024.get("duration_ms"),
            "cw_report": rep_1024,
            "est_cost_usd": round(_calc_lambda_usd(1024, rep_1024["billed_ms"]), 8) if rep_1024 else None,
        },
        "mem_1769mb": {
            "handler_duration_ms": out_1769.get("duration_ms"),
            "cw_report": rep_1769,
            "est_cost_usd": round(_calc_lambda_usd(1769, rep_1769["billed_ms"]), 8) if rep_1769 else None,
        },
    }
    results["cloudwatch_report_summary"] = {
        "trigger_invocations": len(trig_reports),
        "validator_invocations": len(val_reports),
        "loader_invocations": len(load_reports),
        "validator_max_memory_mb": max((r["max_memory_mb"] for r in val_reports), default=0),
        "loader_max_memory_mb": max((r["max_memory_mb"] for r in load_reports), default=0),
    }

    # Export Step Functions executions list
    execs = sfn.list_executions(stateMachineArn=sfn_arn, maxResults=50)["executions"]
    (EVIDENCE_W4 / "w4_stepfunctions_executions.json").write_text(
        json.dumps(execs, indent=2, default=str), encoding="utf-8"
    )

    # Export Cost Explorer by Service & by Project Tag (last 30 days)
    today = datetime.now(timezone.utc).date()
    start_30d = (today - timedelta(days=30)).isoformat()
    end_today = (today + timedelta(days=1)).isoformat()
    ce_by_service = ce.get_cost_and_usage(
        TimePeriod={"Start": start_30d, "End": end_today},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
    )
    try:
        ce_by_tag = ce.get_cost_and_usage(
            TimePeriod={"Start": start_30d, "End": end_today},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "TAG", "Key": "Project"}],
        )
    except ClientError as exc:
        ce_by_tag = {"warning": str(exc)}

    (EVIDENCE_COST / "w4_cost_explorer.json").write_text(
        json.dumps({"by_service": ce_by_service, "by_project_tag": ce_by_tag}, indent=2, default=str),
        encoding="utf-8",
    )

    # Save full JSON and concise human-readable TXT benchmark summary
    (EVIDENCE_W4 / "w4_benchmark_results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )

    summary_lines = [
        f"WEEK 4 BENCHMARK & VERIFICATION SUMMARY ({now_str})",
        f"Account: {account_id} | Region: {args.region} | Stack: {args.stack_name}",
        "=" * 95,
        "1. SCALE BENCHMARKS (Live S3 Event -> Step Functions -> DynamoDB + S3 HTML Report + SNS):",
        f"{'File':<16} {'Size(MB)':>8} {'Rows':>8} {'Valid':>7} {'Err':>6} {'E2E(ms)':>8} {'Val(ms)':>8} {'Load(ms)':>9} {'HTML(KB)':>9} {'GZ(KB)':>8} {'SFN(B)':>7}",
    ]
    for r in results["scale_benchmarks"]:
        o = r["output"]
        ab = r["artifacts_bytes"]
        summary_lines.append(
            f"{r['file']:<16} {r['size_mb']:>8.3f} {o.get('total_rows',0):>8,} {o.get('valid_count',0):>7,} "
            f"{o.get('error_count',0):>6,} {r['e2e_ms']:>8,} {o.get('duration_ms',0):>8,} "
            f"{o.get('load_duration_ms',0):>9,} {ab['report_html']/1024:>9.1f} {ab['valid_csv_gz']/1024:>8.1f} "
            f"{r['sfn_output_bytes']:>7,}"
        )
    summary_lines.extend(
        [
            "",
            f"2. OVERSIZE GUARDRAIL (52 MB): step_functions_started={results['oversize_guardrail']['step_functions_started']} (PASS={results['oversize_guardrail']['expected_rejected']})",
            f"3. IDEMPOTENCY REDELIVERY: started={len(redelivery_resp['started'])}, skipped_duplicate={len(redelivery_resp['skipped_duplicate'])}",
            f"4. CROSS-UPLOAD DUPLICATE (10 KB reupload): written={re_out.get('written_count')}, skipped_existing={re_out.get('skipped_existing_count')}",
            f"5. CONCURRENT UPLOADS (4 files): all_succeeded={results['concurrent_uploads']['all_succeeded']}, wall_ms={conc_wall_ms}",
            f"6. MEMORY OPTIMIZATION (45 MB ValidateCSV): 1024MB={results['memory_optimization']['mem_1024mb']} | 1769MB={results['memory_optimization']['mem_1769mb']}",
            f"7. PEAK MEMORY OBSERVED: validator={results['cloudwatch_report_summary']['validator_max_memory_mb']} MB, loader={results['cloudwatch_report_summary']['loader_max_memory_mb']} MB",
        ]
    )
    summary_text = "\n".join(summary_lines) + "\n"
    (EVIDENCE_W4 / "w4_benchmark_summary.txt").write_text(summary_text, encoding="utf-8")

    print("\n" + summary_text)
    print("All text & JSON evidence exported to evidence/w4/ and evidence/cost_cleanup/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

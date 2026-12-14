"""AWS Lambda handler for ValidateCSV step."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import tempfile
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError

from .report import render_html_report
from .validator import validate_csv_file

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEFAULT_MAX_HTML_ERRORS = 500
SSM_MAX_HTML_ERRORS_PARAM = os.environ.get(
    "SSM_MAX_HTML_ERRORS_PARAM", "/csv-quality-pipeline/config/max-html-error-rows"
)

def _get_max_html_error_rows(ssm_client) -> int:
    try:
        resp = ssm_client.get_parameter(Name=SSM_MAX_HTML_ERRORS_PARAM)
        val = int(resp["Parameter"]["Value"])
        return max(1, val)
    except (ClientError, KeyError, ValueError) as exc:
        logger.warning(
            json.dumps(
                {
                    "event": "ssm_fallback",
                    "parameter": SSM_MAX_HTML_ERRORS_PARAM,
                    "reason": str(exc),
                    "fallback": DEFAULT_MAX_HTML_ERRORS,
                }
            )
        )
        return DEFAULT_MAX_HTML_ERRORS

def _emit_cloudwatch_metrics(cw_client, summary, duration_ms: int) -> None:
    """Publish custom data-quality metrics to CloudWatch (non-fatal if disabled)."""
    namespace = os.environ.get("METRICS_NAMESPACE", "CSVQualityPipeline")
    try:
        cw_client.put_metric_data(
            Namespace=namespace,
            MetricData=[
                {"MetricName": "TotalRows", "Value": float(summary.total_rows), "Unit": "Count"},
                {"MetricName": "ValidRows", "Value": float(summary.valid_count), "Unit": "Count"},
                {"MetricName": "InvalidRows", "Value": float(summary.invalid_count), "Unit": "Count"},
                {"MetricName": "DuplicateRows", "Value": float(summary.duplicate_count), "Unit": "Count"},
                {"MetricName": "ValidationDurationMs", "Value": float(duration_ms), "Unit": "Milliseconds"},
            ],
        )
    except ClientError as exc:
        logger.warning(json.dumps({"event": "cw_metric_warning", "error": str(exc)}))

def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Validate an uploaded S3 CSV file and store report.html, errors_full.csv, valid.csv.gz."""
    start = time.perf_counter()

    source_bucket = event["bucket"]
    source_key = event["key"]
    job_id = event["job_id"]
    reports_bucket = event.get("reports_bucket") or os.environ["REPORTS_BUCKET"]

    s3 = boto3.client("s3")
    ssm = boto3.client("ssm")
    cw = boto3.client("cloudwatch")

    max_html_rows = _get_max_html_error_rows(ssm)

    report_html_key = f"reports/{job_id}/report.html"
    errors_csv_key = f"reports/{job_id}/errors_full.csv"
    valid_staging_key = f"staging/{job_id}/valid.csv.gz"

    with tempfile.TemporaryDirectory(prefix="csv_val_") as tmp_dir:
        tmp = Path(tmp_dir)
        local_input = tmp / "input.csv"
        local_valid_gz = tmp / "valid.csv.gz"
        local_errors_csv = tmp / "errors_full.csv"

        s3.download_file(source_bucket, source_key, str(local_input))

        summary = validate_csv_file(
            csv_path=local_input,
            job_id=job_id,
            source_name=f"s3://{source_bucket}/{source_key}",
            valid_staging_path=local_valid_gz,
            errors_csv_path=local_errors_csv,
            max_html_error_rows=max_html_rows,
        )

        errors_s3_uri = f"s3://{reports_bucket}/{errors_csv_key}" if summary.has_errors_csv else None
        html_content = render_html_report(
            summary=summary,
            max_html_error_rows=max_html_rows,
            errors_csv_s3_uri=errors_s3_uri,
        )

        # Upload HTML report (always created)
        s3.put_object(
            Bucket=reports_bucket,
            Key=report_html_key,
            Body=html_content.encode("utf-8"),
            ContentType="text/html; charset=utf-8",
            ServerSideEncryption="AES256",
        )

        # Upload full errors CSV if any errors occurred
        if summary.has_errors_csv and local_errors_csv.exists():
            s3.upload_file(
                str(local_errors_csv),
                reports_bucket,
                errors_csv_key,
                ExtraArgs={"ContentType": "text/csv; charset=utf-8", "ServerSideEncryption": "AES256"},
            )
        else:
            errors_csv_key = None

        # Upload compressed valid staging CSV only when valid_count > 0
        if summary.has_valid_staging and local_valid_gz.exists():
            s3.upload_file(
                str(local_valid_gz),
                reports_bucket,
                valid_staging_key,
                ExtraArgs={"ContentType": "application/gzip", "ServerSideEncryption": "AES256"},
            )
        else:
            valid_staging_key = None

    duration_ms = int((time.perf_counter() - start) * 1000)
    _emit_cloudwatch_metrics(cw, summary, duration_ms)

    # Compact metadata-only payload (< 5 KiB, well under Step Functions 256 KiB limit)
    result = {
        "job_id": job_id,
        "source_bucket": source_bucket,
        "source_key": source_key,
        "status": summary.status,
        "schema_valid": summary.schema_valid,
        "total_rows": summary.total_rows,
        "valid_count": summary.valid_count,
        "invalid_count": summary.invalid_count,
        "duplicate_count": summary.duplicate_count,
        "error_count": summary.error_count,
        "reports_bucket": reports_bucket,
        "report_html_key": report_html_key,
        "errors_csv_key": errors_csv_key,
        "valid_staging_key": valid_staging_key,
        "max_html_error_rows": max_html_rows,
        "duration_ms": duration_ms,
    }
    logger.info(json.dumps({"event": "validate_csv_complete", **result}))
    return result

"""AWS Lambda handler for LoadValidData step."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import tempfile
import time
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from .loader import DEFAULT_MAX_WORKERS, load_staged_csv_to_dynamodb, save_job_audit_record

logger = logging.getLogger()
logger.setLevel(logging.INFO)

def _emit_load_metrics(cw_client, written: int, skipped: int, duration_ms: int) -> None:
    namespace = os.environ.get("METRICS_NAMESPACE", "CSVQualityPipeline")
    try:
        cw_client.put_metric_data(
            Namespace=namespace,
            MetricData=[
                {"MetricName": "RecordsWritten", "Value": float(written), "Unit": "Count"},
                {"MetricName": "RecordsSkippedExisting", "Value": float(skipped), "Unit": "Count"},
                {"MetricName": "LoadDurationMs", "Value": float(duration_ms), "Unit": "Milliseconds"},
            ],
        )
    except ClientError as exc:
        logger.warning(json.dumps({"event": "cw_metric_warning", "error": str(exc)}))

def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Download valid.csv.gz from S3 Reports, load into DynamoDB, and write job audit summary."""
    start = time.perf_counter()

    job_id = event["job_id"]
    reports_bucket = event.get("reports_bucket") or os.environ["REPORTS_BUCKET"]
    valid_staging_key = event["valid_staging_key"]

    records_table = os.environ.get("RECORDS_TABLE", "csv_valid_records")
    jobs_table = os.environ.get("JOBS_TABLE", "csv_validation_jobs")
    max_workers = int(os.environ.get("LOADER_MAX_WORKERS", str(DEFAULT_MAX_WORKERS)))

    s3 = boto3.client("s3")
    ddb_config = Config(
        max_pool_connections=max(50, max_workers + 10),
        retries={"max_attempts": 10, "mode": "adaptive"},
    )
    ddb = boto3.client("dynamodb", config=ddb_config)
    cw = boto3.client("cloudwatch")

    with tempfile.TemporaryDirectory(prefix="csv_load_") as tmp_dir:
        local_gz = Path(tmp_dir) / "valid.csv.gz"
        s3.download_file(reports_bucket, valid_staging_key, str(local_gz))

        load_res = load_staged_csv_to_dynamodb(
            staging_gz_path=local_gz,
            ddb_client=ddb,
            records_table=records_table,
            job_id=job_id,
            max_workers=max_workers,
        )

    load_duration_ms = int((time.perf_counter() - start) * 1000)

    result = dict(event)
    result.update(
        {
            "records_table": records_table,
            "jobs_table": jobs_table,
            "staged_rows_read": load_res.total_staged,
            "written_count": load_res.written_count,
            "skipped_existing_count": load_res.skipped_existing_count,
            "load_duration_ms": load_duration_ms,
        }
    )

    if jobs_table:
        save_job_audit_record(ddb, jobs_table, result)

    _emit_load_metrics(cw, load_res.written_count, load_res.skipped_existing_count, load_duration_ms)

    logger.info(json.dumps({"event": "load_valid_data_complete", **result}))
    return result

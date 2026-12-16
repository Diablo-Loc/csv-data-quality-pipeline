"""AWS Lambda handler for S3 -> Step Functions trigger with guardrails and idempotency."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DEFAULT_MAX_FILE_SIZE_MB = 50
BYTES_PER_MB = 1024 * 1024
DEFAULT_ALLOWED_PREFIX = "uploads/"
SSM_MAX_FILE_SIZE_PARAM = os.environ.get(
    "SSM_MAX_FILE_SIZE_PARAM", "/csv-quality-pipeline/config/max-file-size-mb"
)

def _get_max_file_size_bytes(ssm_client) -> int:
    try:
        resp = ssm_client.get_parameter(Name=SSM_MAX_FILE_SIZE_PARAM)
        mb = int(resp["Parameter"]["Value"])
        return max(1, mb) * BYTES_PER_MB
    except (ClientError, KeyError, ValueError) as exc:
        logger.warning(
            json.dumps(
                {
                    "event": "ssm_fallback",
                    "parameter": SSM_MAX_FILE_SIZE_PARAM,
                    "reason": str(exc),
                    "fallback_mb": DEFAULT_MAX_FILE_SIZE_MB,
                }
            )
        )
        return DEFAULT_MAX_FILE_SIZE_MB * BYTES_PER_MB

def build_deterministic_ids(bucket: str, key: str, etag: str) -> tuple[str, str]:
    """Generate stable job_id and Step Functions execution_name from bucket, key, and ETag."""
    clean_etag = etag.strip('"')
    raw = f"{bucket}/{key}:{clean_etag}".encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()[:24]
    return f"job-{digest}", f"csv-{digest}"

def validate_upload_metadata(
    key: str,
    size_bytes: int,
    max_bytes: int,
    allowed_prefix: str = DEFAULT_ALLOWED_PREFIX,
) -> tuple[bool, str | None]:
    """Check S3 key prefix, .csv extension, and file size bounds before starting Step Functions."""
    if not key or key.endswith("/"):
        return False, "FOLDER_MARKER"
    if allowed_prefix and not key.startswith(allowed_prefix):
        return False, f"INVALID_PREFIX (expected prefix '{allowed_prefix}')"
    if not key.lower().endswith(".csv"):
        return False, "INVALID_EXTENSION (expected .csv)"
    if size_bytes <= 0:
        return False, "EMPTY_FILE (0 bytes)"
    if size_bytes > max_bytes:
        max_mb = max_bytes / BYTES_PER_MB
        return False, f"FILE_TOO_LARGE ({size_bytes} bytes > {max_mb:.0f} MB limit)"
    return True, None

def _emit_rejected_metric(cw_client, count: int) -> None:
    if count <= 0:
        return
    namespace = os.environ.get("METRICS_NAMESPACE", "CSVQualityPipeline")
    try:
        cw_client.put_metric_data(
            Namespace=namespace,
            MetricData=[{"MetricName": "RejectedUploads", "Value": float(count), "Unit": "Count"}],
        )
    except ClientError as exc:
        logger.warning(json.dumps({"event": "cw_metric_warning", "error": str(exc)}))

def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Handle S3 ObjectCreated events and start Step Functions with compact metadata."""
    state_machine_arn = os.environ["STATE_MACHINE_ARN"]
    reports_bucket = os.environ["REPORTS_BUCKET"]
    allowed_prefix = os.environ.get("ALLOWED_PREFIX", DEFAULT_ALLOWED_PREFIX)

    ssm = boto3.client("ssm")
    s3 = boto3.client("s3")
    sfn = boto3.client("stepfunctions")
    cw = boto3.client("cloudwatch")

    max_bytes = _get_max_file_size_bytes(ssm)

    started: list[dict[str, Any]] = []
    skipped_duplicate: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for record in event.get("Records", []):
        s3_info = record.get("s3", {})
        bucket = s3_info.get("bucket", {}).get("name", "")
        obj = s3_info.get("object", {})
        key = unquote_plus(obj.get("key", ""))
        etag = str(obj.get("eTag", "")).strip('"')
        size_bytes = obj.get("size")

        if size_bytes is None and bucket and key:
            head = s3.head_object(Bucket=bucket, Key=key)
            size_bytes = int(head.get("ContentLength", 0))
            if not etag:
                etag = str(head.get("ETag", "")).strip('"')
        size_bytes = int(size_bytes or 0)

        ok, reason = validate_upload_metadata(
            key=key,
            size_bytes=size_bytes,
            max_bytes=max_bytes,
            allowed_prefix=allowed_prefix,
        )
        if not ok:
            item = {"bucket": bucket, "key": key, "size_bytes": size_bytes, "reason": reason}
            rejected.append(item)
            logger.warning(json.dumps({"event": "upload_rejected", **item}))
            continue

        job_id, execution_name = build_deterministic_ids(bucket, key, etag)
        payload = {
            "job_id": job_id,
            "bucket": bucket,
            "key": key,
            "etag": etag,
            "size_bytes": size_bytes,
            "reports_bucket": reports_bucket,
        }

        try:
            resp = sfn.start_execution(
                stateMachineArn=state_machine_arn,
                name=execution_name,
                input=json.dumps(payload),
            )
            entry = {
                "job_id": job_id,
                "execution_name": execution_name,
                "execution_arn": resp.get("executionArn", ""),
                "key": key,
            }
            started.append(entry)
            logger.info(json.dumps({"event": "execution_started", **entry}))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ExecutionAlreadyExists":
                entry = {"job_id": job_id, "execution_name": execution_name, "key": key}
                skipped_duplicate.append(entry)
                logger.info(json.dumps({"event": "duplicate_event_skipped", **entry}))
            else:
                raise

    _emit_rejected_metric(cw, len(rejected))

    return {
        "started": started,
        "skipped_duplicate": skipped_duplicate,
        "rejected": rejected,
    }

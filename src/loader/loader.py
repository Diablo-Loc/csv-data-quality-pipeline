"""DynamoDB conditional loader for validated student CSV records."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
from pathlib import Path
from typing import Any, Iterable

from botocore.exceptions import ClientError

DEFAULT_MAX_WORKERS = 25
DEFAULT_BATCH_WINDOW = 500

@dataclass
class LoadResult:
    total_staged: int
    written_count: int
    skipped_existing_count: int

def _build_record_item(row: dict[str, str], job_id: str, loaded_at: str) -> dict[str, dict[str, str]]:
    """Convert a validated staging CSV row into a DynamoDB low-level AttributeValue map."""
    return {
        "student_id": {"S": row["student_id"]},
        "full_name": {"S": row["full_name"]},
        "email": {"S": row["email"]},
        "major": {"S": row["major"]},
        "gpa": {"N": str(row["gpa"])},
        "enrollment_date": {"S": row["enrollment_date"]},
        "credits": {"N": str(row["credits"])},
        "notes": {"S": row.get("notes", "")},
        "source_job_id": {"S": job_id},
        "loaded_at": {"S": loaded_at},
    }

def _put_single_record(ddb_client, table_name: str, item: dict[str, dict[str, str]]) -> bool:
    """Insert one record without overwriting existing student_id. Returns True if written, False if skipped."""
    try:
        ddb_client.put_item(
            TableName=table_name,
            Item=item,
            ConditionExpression="attribute_not_exists(student_id)",
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise

def _iter_batches(rows: Iterable[dict[str, str]], batch_size: int) -> Iterable[list[dict[str, str]]]:
    batch: list[dict[str, str]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch

def load_staged_csv_to_dynamodb(
    staging_gz_path: Path,
    ddb_client,
    records_table: str,
    job_id: str,
    max_workers: int = DEFAULT_MAX_WORKERS,
    batch_window: int = DEFAULT_BATCH_WINDOW,
) -> LoadResult:
    """Stream valid.csv.gz and write records to DynamoDB using bounded-concurrency conditional PutItem."""
    loaded_at = datetime.now(timezone.utc).isoformat()
    total_staged = 0
    written_count = 0
    skipped_existing_count = 0
    workers = max(1, min(max_workers, 50))

    with gzip.open(staging_gz_path, "rt", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for batch in _iter_batches(reader, batch_window):
                futures = [
                    executor.submit(
                        _put_single_record,
                        ddb_client,
                        records_table,
                        _build_record_item(row, job_id, loaded_at),
                    )
                    for row in batch
                ]
                for future in as_completed(futures):
                    total_staged += 1
                    if future.result():
                        written_count += 1
                    else:
                        skipped_existing_count += 1

    return LoadResult(
        total_staged=total_staged,
        written_count=written_count,
        skipped_existing_count=skipped_existing_count,
    )

def save_job_audit_record(
    ddb_client,
    jobs_table: str,
    job_summary: dict,
) -> None:
    """Persist job execution metadata and counts into csv_validation_jobs."""
    now_iso = datetime.now(timezone.utc).isoformat()
    item: dict[str, dict[str, Any]] = {
        "job_id": {"S": str(job_summary["job_id"])},
        "source_bucket": {"S": str(job_summary.get("source_bucket", ""))},
        "source_key": {"S": str(job_summary.get("source_key", ""))},
        "status": {"S": str(job_summary.get("status", "COMPLETED"))},
        "schema_valid": {"BOOL": bool(job_summary.get("schema_valid", True))},
        "total_rows": {"N": str(int(job_summary.get("total_rows", 0)))},
        "valid_count": {"N": str(int(job_summary.get("valid_count", 0)))},
        "invalid_count": {"N": str(int(job_summary.get("invalid_count", 0)))},
        "duplicate_count": {"N": str(int(job_summary.get("duplicate_count", 0)))},
        "error_count": {"N": str(int(job_summary.get("error_count", 0)))},
        "written_count": {"N": str(int(job_summary.get("written_count", 0)))},
        "skipped_existing_count": {"N": str(int(job_summary.get("skipped_existing_count", 0)))},
        "report_html_key": {"S": str(job_summary.get("report_html_key", ""))},
        "load_duration_ms": {"N": str(int(job_summary.get("load_duration_ms", 0)))},
        "processed_at": {"S": now_iso},
    }
    if job_summary.get("errors_csv_key"):
        item["errors_csv_key"] = {"S": str(job_summary["errors_csv_key"])}
    if job_summary.get("valid_staging_key"):
        item["valid_staging_key"] = {"S": str(job_summary["valid_staging_key"])}

    ddb_client.put_item(TableName=jobs_table, Item=item)

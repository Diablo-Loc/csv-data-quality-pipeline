"""Unit tests for LoadValidData Lambda (conditional PutItem, cross-upload duplicates, job audit)."""

from __future__ import annotations

import csv
import gzip
from pathlib import Path
import threading

from botocore.exceptions import ClientError
import pytest

from src.loader import handler as loader_handler
from src.loader.loader import load_staged_csv_to_dynamodb


def _make_staged_gz(path: Path, rows: list[list[str]]) -> Path:
    headers = [
        "student_id",
        "full_name",
        "email",
        "major",
        "gpa",
        "enrollment_date",
        "credits",
        "notes",
    ]
    with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        writer.writerows(rows)
    return path


class FakeDynamoDB:
    """Thread-safe in-memory DynamoDB mock supporting ConditionExpression attribute_not_exists(student_id)."""

    def __init__(self, initial_records: dict[str, dict] | None = None, fail_code: str | None = None) -> None:
        self._lock = threading.Lock()
        self.records: dict[str, dict] = dict(initial_records or {})
        self.jobs: dict[str, dict] = {}
        self.fail_code = fail_code
        self.last_condition: str | None = None

    def put_item(self, TableName: str, Item: dict, ConditionExpression: str | None = None) -> dict:
        if self.fail_code:
            raise ClientError(
                {"Error": {"Code": self.fail_code, "Message": "Simulated DynamoDB error"}},
                "PutItem",
            )
        with self._lock:
            if TableName == "csv_validation_jobs":
                self.jobs[Item["job_id"]["S"]] = Item
                return {}

            self.last_condition = ConditionExpression
            sid = Item["student_id"]["S"]
            if ConditionExpression == "attribute_not_exists(student_id)" and sid in self.records:
                raise ClientError(
                    {"Error": {"Code": "ConditionalCheckFailedException", "Message": "Item already exists"}},
                    "PutItem",
                )
            self.records[sid] = Item
            return {}


def test_load_staged_csv_inserts_all_new_records(tmp_path: Path) -> None:
    gz = _make_staged_gz(
        tmp_path / "valid.csv.gz",
        [
            ["0017", "Trần Thị Minh Anh", "minhanh@hcmute.edu.vn", "SE", "3.80", "2023-09-01", "110", "Honor"],
            ["24110107", "Nguyễn Đăk Lộc", "24110107@student.hcmute.edu.vn", "IT", "3.65", "2024-09-05", "92", ""],
            ["0018", "Lê Hoàng Nam", "hoangnam@hcmute.edu.vn", "CS", "3.25", "2024-09-05", "64", "OK"],
        ],
    )
    ddb = FakeDynamoDB()

    res = load_staged_csv_to_dynamodb(
        staging_gz_path=gz,
        ddb_client=ddb,
        records_table="csv_valid_records",
        job_id="job-load-1",
        max_workers=4,
        batch_window=2,
    )

    assert res.total_staged == 3
    assert res.written_count == 3
    assert res.skipped_existing_count == 0
    assert ddb.last_condition == "attribute_not_exists(student_id)"
    assert ddb.records["0017"]["gpa"] == {"N": "3.80"}
    assert ddb.records["0017"]["credits"] == {"N": "110"}
    assert ddb.records["0017"]["source_job_id"] == {"S": "job-load-1"}
    assert ddb.records["24110107"]["full_name"] == {"S": "Nguyễn Đăk Lộc"}


def test_cross_upload_duplicate_preserves_existing_record(tmp_path: Path) -> None:
    existing_item = {
        "student_id": {"S": "0017"},
        "full_name": {"S": "Original Record"},
        "source_job_id": {"S": "job-old"},
    }
    ddb = FakeDynamoDB(initial_records={"0017": existing_item})
    gz = _make_staged_gz(
        tmp_path / "valid.csv.gz",
        [
            ["0017", "Attempt Overwrite", "new@hcmute.edu.vn", "IT", "2.00", "2025-01-01", "10", "Should skip"],
            ["0019", "New Student", "new19@hcmute.edu.vn", "AI", "3.90", "2025-01-01", "80", "Should write"],
        ],
    )

    res = load_staged_csv_to_dynamodb(
        staging_gz_path=gz,
        ddb_client=ddb,
        records_table="csv_valid_records",
        job_id="job-load-2",
    )

    assert res.total_staged == 2
    assert res.written_count == 1
    assert res.skipped_existing_count == 1
    assert ddb.records["0017"]["full_name"] == {"S": "Original Record"}
    assert ddb.records["0017"]["source_job_id"] == {"S": "job-old"}
    assert "0019" in ddb.records


def test_unexpected_dynamodb_error_propagates_for_step_functions_catch(tmp_path: Path) -> None:
    gz = _make_staged_gz(
        tmp_path / "valid.csv.gz",
        [["0017", "A", "a@hcmute.edu.vn", "IT", "3.50", "2024-09-05", "60", ""]],
    )
    ddb = FakeDynamoDB(fail_code="InternalServerError")

    with pytest.raises(ClientError):
        load_staged_csv_to_dynamodb(
            staging_gz_path=gz,
            ddb_client=ddb,
            records_table="csv_valid_records",
            job_id="job-err",
        )


def test_loader_lambda_handler_writes_records_job_audit_and_metrics(monkeypatch, tmp_path: Path) -> None:
    sample_gz = _make_staged_gz(
        tmp_path / "source_valid.csv.gz",
        [
            ["0017", "First Student", "s17@hcmute.edu.vn", "SE", "3.80", "2023-09-01", "100", ""],
            ["0018", "Second Student", "s18@hcmute.edu.vn", "IT", "3.50", "2024-09-01", "70", ""],
        ],
    )
    ddb = FakeDynamoDB(initial_records={"0017": {"student_id": {"S": "0017"}, "full_name": {"S": "Old"}}})
    metrics_sent: list[dict] = []

    class FakeS3:
        def download_file(self, bucket: str, key: str, filename: str) -> None:
            Path(filename).write_bytes(sample_gz.read_bytes())

    class FakeCW:
        def put_metric_data(self, Namespace: str, MetricData: list[dict]) -> None:
            metrics_sent.extend(MetricData)

    def fake_client(service_name: str, **kwargs):
        return {"s3": FakeS3(), "dynamodb": ddb, "cloudwatch": FakeCW()}[service_name]

    monkeypatch.setattr(loader_handler.boto3, "client", fake_client)
    monkeypatch.setenv("RECORDS_TABLE", "csv_valid_records")
    monkeypatch.setenv("JOBS_TABLE", "csv_validation_jobs")

    event = {
        "job_id": "job-h2",
        "source_bucket": "csv-val-input",
        "source_key": "uploads/students.csv",
        "status": "COMPLETED_WITH_ERRORS",
        "schema_valid": True,
        "total_rows": 4,
        "valid_count": 2,
        "invalid_count": 1,
        "duplicate_count": 1,
        "error_count": 2,
        "reports_bucket": "csv-val-reports",
        "report_html_key": "reports/job-h2/report.html",
        "errors_csv_key": "reports/job-h2/errors_full.csv",
        "valid_staging_key": "staging/job-h2/valid.csv.gz",
    }

    out = loader_handler.lambda_handler(event)

    assert out["written_count"] == 1
    assert out["skipped_existing_count"] == 1
    assert out["staged_rows_read"] == 2
    assert "job-h2" in ddb.jobs
    assert ddb.jobs["job-h2"]["written_count"] == {"N": "1"}
    assert ddb.jobs["job-h2"]["skipped_existing_count"] == {"N": "1"}
    assert len(metrics_sent) == 3

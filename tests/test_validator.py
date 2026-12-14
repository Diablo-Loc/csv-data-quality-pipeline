"""Unit tests for ValidateCSV (schema, Pydantic v2 values, duplicates, HTML report, security)."""

from __future__ import annotations

import csv
import gzip
from pathlib import Path

from src.validator.report import render_html_report
from src.validator.validator import sanitize_csv_cell, validate_csv_file

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample-data"

def _read_gzip_csv(path: Path) -> list[dict[str, str]]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))

def _read_plain_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))

def test_valid_students_csv_preserves_leading_zeros(tmp_path: Path) -> None:
    valid_gz = tmp_path / "valid.csv.gz"
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=SAMPLE_DIR / "01_valid_students.csv",
        job_id="job-tc01",
        source_name="01_valid_students.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=err_csv,
    )

    assert summary.schema_valid is True
    assert summary.status == "COMPLETED"
    assert summary.total_rows == 5
    assert summary.valid_count == 5
    assert summary.invalid_count == 0
    assert summary.duplicate_count == 0
    assert summary.error_count == 0
    assert summary.has_valid_staging is True
    assert summary.has_errors_csv is False
    assert valid_gz.exists()
    assert not err_csv.exists()

    staged = _read_gzip_csv(valid_gz)
    assert len(staged) == 5
    assert staged[1]["student_id"] == "0017"
    assert staged[0]["full_name"] == "Nguyễn Đăk Lộc"

def test_design_doc_3row_sanity_case(tmp_path: Path) -> None:
    """Exact 3-row sanity case from docs/architecture_design.md Section 3."""
    valid_gz = tmp_path / "valid.csv.gz"
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=SAMPLE_DIR / "02_design_sanity_3rows.csv",
        job_id="job-sanity",
        source_name="02_design_sanity_3rows.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=err_csv,
    )

    assert summary.schema_valid is True
    assert summary.status == "COMPLETED_WITH_ERRORS"
    assert summary.total_rows == 3
    assert summary.valid_count == 1
    assert summary.invalid_count == 1
    assert summary.duplicate_count == 1
    assert summary.error_count == 2

    staged = _read_gzip_csv(valid_gz)
    assert [r["student_id"] for r in staged] == ["0017"]

    errs = _read_plain_csv(err_csv)
    assert len(errs) == 2
    assert errs[0]["error_type"] == "DUPLICATE_IN_FILE"
    assert errs[0]["row_number"] == "3"
    assert "row 2" in errs[0]["message"]
    assert errs[1]["error_type"] == "VALUE_ERROR"
    assert errs[1]["column"] == "email"
    assert errs[1]["row_number"] == "4"

def test_schema_missing_duplicate_and_extra_headers(tmp_path: Path) -> None:
    valid_gz = tmp_path / "valid.csv.gz"
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=SAMPLE_DIR / "03_missing_and_duplicate_header.csv",
        job_id="job-schema-err",
        source_name="03_missing_and_duplicate_header.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=err_csv,
    )

    assert summary.schema_valid is False
    assert summary.status == "FAILED_SCHEMA"
    assert summary.has_valid_staging is False
    assert not valid_gz.exists()
    assert summary.has_errors_csv is True
    joined = " | ".join(summary.schema_messages)
    assert "Duplicate column header(s): major" in joined
    assert "Missing required column(s): email" in joined
    assert "Unexpected extra column(s): phone" in joined

def test_invalid_row_does_not_block_later_valid_id_and_mixed_errors(tmp_path: Path) -> None:
    valid_gz = tmp_path / "valid.csv.gz"
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=SAMPLE_DIR / "04_mixed_errors_xss_formula.csv",
        job_id="job-mixed",
        source_name="04_mixed_errors_xss_formula.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=err_csv,
    )

    assert summary.schema_valid is True
    assert summary.status == "COMPLETED_WITH_ERRORS"
    assert summary.total_rows == 6
    # Row 3 (0021 valid) and Row 7 (0024 boundary valid) must pass
    assert summary.valid_count == 2
    # Row 2 (0021 bad email), Row 5 (0022), Row 6 (0023) fail value checks
    assert summary.invalid_count == 3
    # Row 4 (0021 second valid) flagged as duplicate referencing Row 3
    assert summary.duplicate_count == 1

    staged = _read_gzip_csv(valid_gz)
    assert [r["student_id"] for r in staged] == ["0021", "0024"]

    dup_items = [e for e in summary.sample_errors if e.error_type == "DUPLICATE_IN_FILE"]
    assert len(dup_items) == 1
    assert dup_items[0].row_number == 4
    assert "row 3" in dup_items[0].message

def test_header_only_csv(tmp_path: Path) -> None:
    valid_gz = tmp_path / "valid.csv.gz"
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=SAMPLE_DIR / "05_header_only.csv",
        job_id="job-empty-rows",
        source_name="05_header_only.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=err_csv,
    )

    assert summary.schema_valid is True
    assert summary.status == "COMPLETED_EMPTY"
    assert summary.total_rows == 0
    assert summary.valid_count == 0
    assert summary.has_valid_staging is False
    assert summary.has_errors_csv is False

def test_zero_byte_file_fails_schema_gracefully(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.csv"
    empty_file.write_text("", encoding="utf-8")

    summary = validate_csv_file(
        csv_path=empty_file,
        job_id="job-zero",
        source_name="empty.csv",
        valid_staging_path=tmp_path / "valid.csv.gz",
        errors_csv_path=tmp_path / "errors.csv",
    )

    assert summary.schema_valid is False
    assert summary.status == "FAILED_SCHEMA"

def test_utf8_bom_vietnamese_file(tmp_path: Path) -> None:
    valid_gz = tmp_path / "valid.csv.gz"
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=SAMPLE_DIR / "06_utf8_bom_vietnamese.csv",
        job_id="job-bom",
        source_name="06_utf8_bom_vietnamese.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=err_csv,
    )

    assert summary.schema_valid is True
    assert summary.status == "COMPLETED"
    assert summary.valid_count == 1
    staged = _read_gzip_csv(valid_gz)
    assert staged[0]["student_id"] == "0099"
    assert staged[0]["full_name"] == "Hoàng Thị Mỹ Duyên"

def test_html_xss_escaping_and_csv_formula_neutralization(tmp_path: Path) -> None:
    csv_file = tmp_path / "security.csv"
    csv_file.write_text(
        "student_id,full_name,email,major,gpa,enrollment_date,credits,notes\n"
        "0050,Test Student,=HYPERLINK(\"http://evil\"),<script>alert(1)</script>,3.50,2024-09-05,60,test\n",
        encoding="utf-8",
    )
    err_csv = tmp_path / "errors_full.csv"

    summary = validate_csv_file(
        csv_path=csv_file,
        job_id="job-sec",
        source_name="security.csv",
        valid_staging_path=tmp_path / "valid.csv.gz",
        errors_csv_path=err_csv,
    )

    html_doc = render_html_report(summary, max_html_error_rows=500, errors_csv_s3_uri="s3://b/errors_full.csv")
    assert "<script>" not in html_doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_doc

    errs = _read_plain_csv(err_csv)
    email_err = [e for e in errs if e["column"] == "email"][0]
    assert email_err["raw_value"].startswith("'=HYPERLINK")
    assert sanitize_csv_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_csv_cell("+1+1") == "'+1+1"
    assert sanitize_csv_cell("@cmd") == "'@cmd"

def test_max_html_error_rows_cap_keeps_full_csv(tmp_path: Path) -> None:
    csv_file = tmp_path / "many_errors.csv"
    lines = ["student_id,full_name,email,major,gpa,enrollment_date,credits,notes"]
    for i in range(12):
        lines.append(f"010{i},Student {i},bad-email-{i},IT,3.50,2024-09-05,50,note")
    csv_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    err_csv = tmp_path / "errors_full.csv"
    summary = validate_csv_file(
        csv_path=csv_file,
        job_id="job-cap",
        source_name="many_errors.csv",
        valid_staging_path=tmp_path / "valid.csv.gz",
        errors_csv_path=err_csv,
        max_html_error_rows=5,
    )

    assert summary.error_count == 12
    assert len(summary.sample_errors) == 5
    errs = _read_plain_csv(err_csv)
    assert len(errs) == 12

    html_doc = render_html_report(summary, max_html_error_rows=5, errors_csv_s3_uri="s3://reports/errors_full.csv")
    assert "Showing first <strong>5</strong> of <strong>12</strong> errors" in html_doc

def test_chunked_duplicate_tracking_across_chunks(tmp_path: Path) -> None:
    csv_file = tmp_path / "chunks.csv"
    csv_file.write_text(
        "student_id,full_name,email,major,gpa,enrollment_date,credits,notes\n"
        "0001,A,a@hcmute.edu.vn,IT,3.1,2024-09-05,50,\n"
        "0002,B,b@hcmute.edu.vn,SE,3.2,2024-09-05,50,\n"
        "0003,C,c@hcmute.edu.vn,CS,3.3,2024-09-05,50,\n"
        "0004,D,d@hcmute.edu.vn,AI,3.4,2024-09-05,50,\n"
        "0001,A Dup,adup@hcmute.edu.vn,IT,3.5,2024-09-05,50,\n",
        encoding="utf-8",
    )

    summary = validate_csv_file(
        csv_path=csv_file,
        job_id="job-chunks",
        source_name="chunks.csv",
        valid_staging_path=tmp_path / "valid.csv.gz",
        errors_csv_path=tmp_path / "errors.csv",
        chunk_size=2,
    )

    assert summary.valid_count == 4
    assert summary.duplicate_count == 1
    assert summary.sample_errors[0].row_number == 6
    assert "row 2" in summary.sample_errors[0].message

def test_malformed_csv_parser_error_handled_cleanly(tmp_path: Path) -> None:
    bad_file = tmp_path / "malformed.csv"
    bad_file.write_text(
        "student_id,full_name,email,major,gpa,enrollment_date,credits,notes\n"
        "0001,A,a@hcmute.edu.vn,IT,3.1,2024-09-05,50,ok\n"
        "0002,B,b@hcmute.edu.vn,IT,3.1,2024-09-05,50,extra,col,boom\n",
        encoding="utf-8",
    )
    valid_gz = tmp_path / "valid.csv.gz"

    summary = validate_csv_file(
        csv_path=bad_file,
        job_id="job-bad",
        source_name="malformed.csv",
        valid_staging_path=valid_gz,
        errors_csv_path=tmp_path / "errors.csv",
    )

    assert summary.schema_valid is False
    assert summary.status == "FAILED_SCHEMA"
    assert not valid_gz.exists()

def test_lambda_handler_uploads_artifacts_and_returns_compact_metadata(monkeypatch, tmp_path: Path) -> None:
    """Verify ValidateCSV Lambda handler wiring without touching real AWS."""
    from src.validator import handler as validator_handler

    uploaded_objects: dict[str, bytes] = {}
    uploaded_files: dict[str, bytes] = {}
    metrics_sent: list[dict] = []

    class FakeS3:
        def download_file(self, bucket: str, key: str, filename: str) -> None:
            Path(filename).write_bytes((SAMPLE_DIR / "02_design_sanity_3rows.csv").read_bytes())

        def put_object(self, Bucket: str, Key: str, Body: bytes, **kwargs) -> None:
            uploaded_objects[f"{Bucket}/{Key}"] = Body

        def upload_file(self, filename: str, bucket: str, key: str, **kwargs) -> None:
            uploaded_files[f"{bucket}/{key}"] = Path(filename).read_bytes()

    class FakeSSM:
        def get_parameter(self, Name: str) -> dict:
            return {"Parameter": {"Value": "500"}}

    class FakeCW:
        def put_metric_data(self, Namespace: str, MetricData: list[dict]) -> None:
            metrics_sent.extend(MetricData)

    def fake_boto3_client(service_name: str):
        return {"s3": FakeS3(), "ssm": FakeSSM(), "cloudwatch": FakeCW()}[service_name]

    monkeypatch.setattr(validator_handler.boto3, "client", fake_boto3_client)
    monkeypatch.setenv("REPORTS_BUCKET", "test-reports-bucket")

    resp = validator_handler.lambda_handler(
        {"bucket": "test-input-bucket", "key": "uploads/sanity.csv", "job_id": "job-h1"}
    )

    assert resp["schema_valid"] is True
    assert resp["status"] == "COMPLETED_WITH_ERRORS"
    assert resp["valid_count"] == 1
    assert resp["error_count"] == 2
    assert "test-reports-bucket/reports/job-h1/report.html" in uploaded_objects
    assert "test-reports-bucket/reports/job-h1/errors_full.csv" in uploaded_files
    assert "test-reports-bucket/staging/job-h1/valid.csv.gz" in uploaded_files
    assert len(metrics_sent) == 5

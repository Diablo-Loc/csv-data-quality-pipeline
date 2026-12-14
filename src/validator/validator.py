"""Core CSV validation logic (file/schema, pandas + Pydantic v2 values, in-file duplicates)."""

from __future__ import annotations

from collections import Counter
import csv
from dataclasses import dataclass, field
import gzip
from pathlib import Path
from typing import TextIO

import pandas as pd
from pydantic import ValidationError

from .models import REQUIRED_COLUMNS, StudentRecord

DEFAULT_CHUNK_SIZE = 10_000
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

@dataclass
class ValidationErrorItem:
    row_number: int
    column: str
    error_type: str
    raw_value: str
    message: str

@dataclass
class ValidationSummary:
    job_id: str
    source_name: str
    status: str
    schema_valid: bool
    total_rows: int = 0
    valid_count: int = 0
    invalid_count: int = 0
    duplicate_count: int = 0
    error_count: int = 0
    errors_by_type: dict[str, int] = field(default_factory=dict)
    errors_by_column: dict[str, int] = field(default_factory=dict)
    sample_errors: list[ValidationErrorItem] = field(default_factory=list)
    schema_messages: list[str] = field(default_factory=list)
    has_errors_csv: bool = False
    has_valid_staging: bool = False

def sanitize_csv_cell(value: str) -> str:
    """Neutralize spreadsheet formula injection when exporting untrusted values to CSV."""
    if value and value[0] in FORMULA_PREFIXES:
        return "'" + value
    return value

def _check_header(csv_path: Path) -> tuple[bool, list[str]]:
    """Inspect raw CSV header before pandas runs so duplicate headers are never silently renamed."""
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
    except UnicodeDecodeError as exc:
        return False, [f"File is not valid UTF-8 / UTF-8-BOM: {exc}"]
    except csv.Error as exc:
        return False, [f"Malformed CSV header: {exc}"]

    if header is None or all(col.strip() == "" for col in header):
        return False, ["CSV file is empty or missing a header row"]

    cleaned = [col.strip() for col in header]
    errors: list[str] = []

    counts = Counter(cleaned)
    duplicates = sorted(col for col, cnt in counts.items() if cnt > 1)
    if duplicates:
        errors.append(f"Duplicate column header(s): {', '.join(duplicates)}")

    expected_set = set(REQUIRED_COLUMNS)
    actual_set = set(cleaned)

    missing = [col for col in REQUIRED_COLUMNS if col not in actual_set]
    if missing:
        errors.append(f"Missing required column(s): {', '.join(missing)}")

    extra = sorted(actual_set - expected_set)
    if extra:
        errors.append(f"Unexpected extra column(s): {', '.join(extra)}")

    return len(errors) == 0, errors

def validate_csv_file(
    csv_path: Path,
    job_id: str,
    source_name: str,
    valid_staging_path: Path,
    errors_csv_path: Path,
    max_html_error_rows: int = 500,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> ValidationSummary:
    """Validate a CSV file in chunks and write errors_full.csv / valid.csv.gz when applicable."""
    schema_ok, schema_messages = _check_header(csv_path)
    if not schema_ok:
        sample_errors = [
            ValidationErrorItem(
                row_number=1,
                column="__header__",
                error_type="SCHEMA_ERROR",
                raw_value="",
                message=msg,
            )
            for msg in schema_messages
        ]
        _write_errors_csv_from_list(errors_csv_path, sample_errors)
        return ValidationSummary(
            job_id=job_id,
            source_name=source_name,
            status="FAILED_SCHEMA",
            schema_valid=False,
            error_count=len(sample_errors),
            errors_by_type={"SCHEMA_ERROR": len(sample_errors)},
            errors_by_column={"__header__": len(sample_errors)},
            sample_errors=sample_errors[:max_html_error_rows],
            schema_messages=schema_messages,
            has_errors_csv=True,
            has_valid_staging=False,
        )

    total_rows = 0
    valid_count = 0
    invalid_count = 0
    duplicate_count = 0
    error_count = 0
    errors_by_type: Counter[str] = Counter()
    errors_by_column: Counter[str] = Counter()
    sample_errors: list[ValidationErrorItem] = []

    # Maps valid student_id -> first 1-based CSV row number where a VALID record appeared
    seen_valid_ids: dict[str, int] = {}

    valid_gz_fh: TextIO | None = None
    valid_writer: csv.writer | None = None
    err_fh: TextIO | None = None
    err_writer: csv.writer | None = None

    def record_error(item: ValidationErrorItem) -> None:
        nonlocal error_count, err_fh, err_writer
        error_count += 1
        errors_by_type[item.error_type] += 1
        errors_by_column[item.column] += 1
        if len(sample_errors) < max_html_error_rows:
            sample_errors.append(item)
        if err_writer is None:
            errors_csv_path.parent.mkdir(parents=True, exist_ok=True)
            err_fh = errors_csv_path.open("w", encoding="utf-8", newline="")
            err_writer = csv.writer(err_fh)
            err_writer.writerow(["row_number", "column", "error_type", "raw_value", "message"])
        err_writer.writerow(
            [
                item.row_number,
                item.column,
                item.error_type,
                sanitize_csv_cell(item.raw_value),
                sanitize_csv_cell(item.message),
            ]
        )

    def write_valid_row(record: StudentRecord) -> None:
        nonlocal valid_gz_fh, valid_writer
        if valid_writer is None:
            valid_staging_path.parent.mkdir(parents=True, exist_ok=True)
            valid_gz_fh = gzip.open(valid_staging_path, "wt", encoding="utf-8", newline="")
            valid_writer = csv.writer(valid_gz_fh)
            valid_writer.writerow(REQUIRED_COLUMNS)
        valid_writer.writerow(
            [
                record.student_id,
                record.full_name,
                record.email,
                record.major,
                f"{record.gpa:.2f}",
                record.enrollment_date.isoformat(),
                record.credits,
                record.notes,
            ]
        )

    try:
        chunks = pd.read_csv(
            csv_path,
            dtype=str,
            keep_default_na=False,
            skip_blank_lines=False,
            encoding="utf-8-sig",
            chunksize=chunk_size,
        )
        # Header is line 1; first data row is line 2
        row_number = 1
        for chunk in chunks:
            chunk.columns = [str(c).strip() for c in chunk.columns]
            for raw_row in chunk.to_dict(orient="records"):
                row_number += 1
                total_rows += 1

                # Stage 2: Value validation via Pydantic v2
                try:
                    record = StudentRecord.model_validate(raw_row)
                except ValidationError as exc:
                    invalid_count += 1
                    for err in exc.errors():
                        col = str(err["loc"][0]) if err.get("loc") else "__row__"
                        raw_val = str(raw_row.get(col, ""))[:200]
                        msg = str(err.get("msg", "Invalid value")).removeprefix("Value error, ")
                        record_error(
                            ValidationErrorItem(
                                row_number=row_number,
                                column=col,
                                error_type="VALUE_ERROR",
                                raw_value=raw_val,
                                message=msg,
                            )
                        )
                    continue

                # Stage 3: In-file duplicate check (runs AFTER value validation)
                first_row = seen_valid_ids.get(record.student_id)
                if first_row is not None:
                    duplicate_count += 1
                    record_error(
                        ValidationErrorItem(
                            row_number=row_number,
                            column="student_id",
                            error_type="DUPLICATE_IN_FILE",
                            raw_value=record.student_id,
                            message=f"Duplicate student_id '{record.student_id}' (first valid at row {first_row})",
                        )
                    )
                    continue

                seen_valid_ids[record.student_id] = row_number
                valid_count += 1
                write_valid_row(record)

    except (pd.errors.ParserError, UnicodeDecodeError, csv.Error) as exc:
        parse_msg = f"Malformed CSV structure while reading rows: {exc}"
        record_error(
            ValidationErrorItem(
                row_number=total_rows + 2,
                column="__file__",
                error_type="PARSE_ERROR",
                raw_value="",
                message=parse_msg,
            )
        )
        if valid_gz_fh is not None:
            valid_gz_fh.close()
            valid_gz_fh = None
        if valid_staging_path.exists():
            valid_staging_path.unlink()
        if err_fh is not None:
            err_fh.close()
            err_fh = None
        return ValidationSummary(
            job_id=job_id,
            source_name=source_name,
            status="FAILED_SCHEMA",
            schema_valid=False,
            total_rows=total_rows,
            valid_count=0,
            invalid_count=invalid_count,
            duplicate_count=duplicate_count,
            error_count=error_count,
            errors_by_type=dict(errors_by_type),
            errors_by_column=dict(errors_by_column),
            sample_errors=sample_errors,
            schema_messages=[parse_msg],
            has_errors_csv=True,
            has_valid_staging=False,
        )
    finally:
        if valid_gz_fh is not None:
            valid_gz_fh.close()
        if err_fh is not None:
            err_fh.close()

    if total_rows == 0:
        status = "COMPLETED_EMPTY"
    elif error_count == 0:
        status = "COMPLETED"
    else:
        status = "COMPLETED_WITH_ERRORS"

    return ValidationSummary(
        job_id=job_id,
        source_name=source_name,
        status=status,
        schema_valid=True,
        total_rows=total_rows,
        valid_count=valid_count,
        invalid_count=invalid_count,
        duplicate_count=duplicate_count,
        error_count=error_count,
        errors_by_type=dict(errors_by_type),
        errors_by_column=dict(errors_by_column),
        sample_errors=sample_errors,
        schema_messages=[],
        has_errors_csv=error_count > 0,
        has_valid_staging=valid_count > 0,
    )

def _write_errors_csv_from_list(path: Path, items: list[ValidationErrorItem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["row_number", "column", "error_type", "raw_value", "message"])
        for item in items:
            writer.writerow(
                [
                    item.row_number,
                    item.column,
                    item.error_type,
                    sanitize_csv_cell(item.raw_value),
                    sanitize_csv_cell(item.message),
                ]
            )

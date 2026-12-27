"""Unit tests for synthetic benchmark CSV generator (scripts/generate_test_data.py)."""

from __future__ import annotations

from pathlib import Path

from scripts.generate_test_data import generate_csv
from src.validator.validator import validate_csv_file


def test_generated_csv_matches_validator_exact_counts(tmp_path: Path) -> None:
    csv_path = tmp_path / "bench_test.csv"
    stats = generate_csv(
        output_path=csv_path,
        target_bytes=25 * 1024,
        id_prefix="TST",
        invalid_ratio=0.15,
        duplicate_ratio=0.10,
        long_notes=True,
        seed=24110107,
    )

    assert stats.size_bytes >= 25 * 1024
    assert stats.total_rows == stats.expected_valid + stats.expected_invalid + stats.expected_duplicate
    assert stats.expected_valid > 0
    assert stats.expected_invalid > 0
    assert stats.expected_duplicate > 0

    summary = validate_csv_file(
        csv_path=csv_path,
        job_id="job-gen-test",
        source_name=csv_path.name,
        valid_staging_path=tmp_path / "valid.csv.gz",
        errors_csv_path=tmp_path / "errors_full.csv",
        max_html_error_rows=500,
    )

    assert summary.schema_valid is True
    assert summary.total_rows == stats.total_rows
    assert summary.valid_count == stats.expected_valid
    assert summary.invalid_count == stats.expected_invalid
    assert summary.duplicate_count == stats.expected_duplicate


def test_generator_is_deterministic_with_same_seed(tmp_path: Path) -> None:
    file_a = tmp_path / "a.csv"
    file_b = tmp_path / "b.csv"

    stats_a = generate_csv(file_a, target_bytes=12 * 1024, id_prefix="DET", seed=42)
    stats_b = generate_csv(file_b, target_bytes=12 * 1024, id_prefix="DET", seed=42)

    assert stats_a.total_rows == stats_b.total_rows
    assert file_a.read_bytes() == file_b.read_bytes()

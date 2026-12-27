"""Generate deterministic synthetic CSV test files (10 KB up to >50 MB) for Week 4 benchmarking.

Writes generated files into gitignored `.build/benchmarks/` by default so large CSVs
are never committed to Git.

Usage:
  python scripts/generate_test_data.py --suite
  python scripts/generate_test_data.py --output .build/benchmarks/custom.csv --target-bytes 1048576 --id-prefix CUST
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import random
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / ".build" / "benchmarks"

HEADERS = [
    "student_id",
    "full_name",
    "email",
    "major",
    "gpa",
    "enrollment_date",
    "credits",
    "notes",
]

MAJORS = ["IT", "SE", "CS", "DS", "IS", "CE", "AI"]
FIRST_NAMES = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Võ", "Đỗ", "Bùi", "Phan", "Đặng"]
MIDDLE_NAMES = ["Văn", "Thị", "Minh", "Hoàng", "Gia", "Ngọc", "Thanh", "Đăk", "Mỹ", "Quốc"]
LAST_NAMES = ["Lộc", "An", "Bình", "Khoa", "Tùng", "Anh", "Nam", "Huy", "Trâm", "Duyên"]

# Realistic academic note padding (~380 chars, safely below the 500-char Pydantic limit)
LONG_NOTE_TEMPLATE = (
    "Semester 1 2026-2027 academic advising record for HCMUTE Faculty of Information Technology "
    "undergraduate student cohort; verified course registration, prerequisite completion, "
    "laboratory safety orientation, and credit transfer audit trail for batch {prefix} row {idx:06d}. "
    "Student enrolled in Cloud Computing CLCO332779 serverless data pipeline validation benchmark."
)


@dataclass
class GeneratedFileStats:
    filename: str
    size_bytes: int
    size_mb: float
    total_rows: int
    expected_valid: int
    expected_invalid: int
    expected_duplicate: int


def generate_csv(
    output_path: Path,
    target_bytes: int,
    id_prefix: str = "24",
    invalid_ratio: float = 0.10,
    duplicate_ratio: float = 0.05,
    long_notes: bool = True,
    seed: int = 24110107,
) -> GeneratedFileStats:
    """Generate a synthetic student CSV reaching at least target_bytes with exact expected counts."""
    rng = random.Random(seed)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    valid_ids: list[str] = []
    total_rows = 0
    expected_valid = 0
    expected_invalid = 0
    expected_duplicate = 0

    with output_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADERS)
        written_bytes = fh.tell()

        seq = 1
        while written_bytes < target_bytes:
            roll = rng.random()
            full_name = f"{rng.choice(FIRST_NAMES)} {rng.choice(MIDDLE_NAMES)} {rng.choice(LAST_NAMES)}"
            major = rng.choice(MAJORS)
            gpa = f"{rng.uniform(2.0, 4.0):.2f}"
            year = rng.choice([2022, 2023, 2024, 2025])
            month = rng.randint(1, 12)
            day = rng.randint(1, 28)
            enroll_date = f"{year:04d}-{month:02d}-{day:02d}"
            credits = str(rng.randint(15, 160))
            notes = (
                LONG_NOTE_TEMPLATE.format(prefix=id_prefix, idx=seq)
                if long_notes
                else f"Batch {id_prefix} enrollment row {seq}"
            )

            # Decide row category: duplicate (only if we already emitted a valid ID), invalid, or valid
            if valid_ids and roll < duplicate_ratio:
                sid = rng.choice(valid_ids)
                email = f"dup.{sid.lower()}.{seq}@student.hcmute.edu.vn"
                row = [sid, full_name, email, major, gpa, enroll_date, credits, notes]
                expected_duplicate += 1
            elif roll < duplicate_ratio + invalid_ratio:
                sid = f"{id_prefix}{seq:06d}"
                err_kind = seq % 4
                if err_kind == 0:
                    email = f"invalid-email-{seq}"
                elif err_kind == 1:
                    email = f"{sid.lower()}@student.hcmute.edu.vn"
                    gpa = "4.85"  # out of range
                elif err_kind == 2:
                    email = f"{sid.lower()}@student.hcmute.edu.vn"
                    major = "INVALID_MAJOR"
                else:
                    email = f"{sid.lower()}@student.hcmute.edu.vn"
                    credits = "-10"
                row = [sid, full_name, email, major, gpa, enroll_date, credits, notes]
                expected_invalid += 1
            else:
                sid = f"{id_prefix}{seq:06d}"
                email = f"{sid.lower()}@student.hcmute.edu.vn"
                row = [sid, full_name, email, major, gpa, enroll_date, credits, notes]
                # Keep a bounded sample pool for random duplicates so memory stays tiny
                if len(valid_ids) < 2000:
                    valid_ids.append(sid)
                expected_valid += 1

            writer.writerow(row)
            total_rows += 1
            seq += 1

            # Check file byte position periodically for fast generation
            if total_rows % 25 == 0 or target_bytes <= 100_000:
                fh.flush()
                written_bytes = output_path.stat().st_size

    final_size = output_path.stat().st_size
    return GeneratedFileStats(
        filename=output_path.name,
        size_bytes=final_size,
        size_mb=round(final_size / (1024 * 1024), 3),
        total_rows=total_rows,
        expected_valid=expected_valid,
        expected_invalid=expected_invalid,
        expected_duplicate=expected_duplicate,
    )


def generate_benchmark_suite(out_dir: Path, seed: int = 24110107) -> list[GeneratedFileStats]:
    """Generate the full Week 4 benchmark, oversize guardrail, and concurrency suite."""
    specs = [
        # (filename, target_bytes, id_prefix, invalid_ratio, duplicate_ratio, long_notes)
        ("bench_10kb.csv", 10 * 1024, "B10K", 0.15, 0.05, False),
        ("bench_1mb.csv", 1 * 1024 * 1024, "B01M", 0.10, 0.05, True),
        ("bench_10mb.csv", 10 * 1024 * 1024, "B10M", 0.10, 0.05, True),
        ("bench_45mb.csv", 45 * 1024 * 1024, "B45M", 0.10, 0.05, True),
        ("bench_52mb_oversize.csv", 52 * 1024 * 1024, "B52M", 0.05, 0.02, True),
        ("concurrent_01.csv", 50 * 1024, "CC01", 0.10, 0.05, False),
        ("concurrent_02.csv", 50 * 1024, "CC02", 0.10, 0.05, False),
        ("concurrent_03.csv", 50 * 1024, "CC03", 0.10, 0.05, False),
        ("concurrent_04.csv", 50 * 1024, "CC04", 0.10, 0.05, False),
    ]

    results: list[GeneratedFileStats] = []
    for idx, (fname, size_b, prefix, inv_r, dup_r, long_n) in enumerate(specs):
        stats = generate_csv(
            output_path=out_dir / fname,
            target_bytes=size_b,
            id_prefix=prefix,
            invalid_ratio=inv_r,
            duplicate_ratio=dup_r,
            long_notes=long_n,
            seed=seed + idx,
        )
        results.append(stats)
        print(
            f"[GENERATED] {stats.filename:<26} | {stats.size_mb:>6.3f} MB | "
            f"rows={stats.total_rows:>6,} (valid={stats.expected_valid:,}, "
            f"invalid={stats.expected_invalid:,}, dup={stats.expected_duplicate:,})"
        )

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Manifest saved to: {manifest_path}")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic CSV benchmark files.")
    parser.add_argument("--suite", action="store_true", help="Generate full Week 4 benchmark suite")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for --suite")
    parser.add_argument("--output", type=Path, help="Single output CSV file path")
    parser.add_argument("--target-bytes", type=int, default=10240, help="Target byte size for single file")
    parser.add_argument("--id-prefix", default="TEST", help="student_id prefix for single file")
    parser.add_argument("--seed", type=int, default=24110107, help="Deterministic RNG seed")
    args = parser.parse_args()

    if args.suite:
        generate_benchmark_suite(args.out_dir, seed=args.seed)
        return 0

    if not args.output:
        parser.error("Specify either --suite or --output <path>.")

    stats = generate_csv(
        output_path=args.output,
        target_bytes=args.target_bytes,
        id_prefix=args.id_prefix,
        seed=args.seed,
    )
    print(json.dumps(asdict(stats), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

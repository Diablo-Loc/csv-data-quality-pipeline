"""Build POSIX-safe AWS Lambda ZIP archives for Python 3.12 (x86_64) on Windows/Linux/macOS.

Outputs (inside gitignored .build/dist/):
  - pydantic_layer.zip  (contains top-level python/ folder for Lambda /opt/python)
  - validator.zip       (handler: validator.handler.lambda_handler)
  - loader.zip          (handler: loader.handler.lambda_handler)
  - trigger.zip         (handler: trigger.handler.lambda_handler)

Usage:
  python scripts/package.py
  python scripts/package.py --skip-layer   # repackage Lambda code only
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = REPO_ROOT / ".build"
DIST_DIR = BUILD_DIR / "dist"
LAYER_ROOT = BUILD_DIR / "layer_pydantic"
LAYER_PYTHON_DIR = LAYER_ROOT / "python"

LAMBDA_PACKAGES = ("validator", "loader", "trigger")
SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache"}


def zip_directory_posix(source_dir: Path, zip_path: Path, arc_prefix: str = "") -> None:
    """Create a ZIP using forward-slash POSIX paths so AWS Lambda Linux reads imports cleanly."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(source_dir.rglob("*")):
            if not file_path.is_file():
                continue
            if any(part in SKIP_DIR_NAMES for part in file_path.parts):
                continue
            if file_path.suffix in {".pyc", ".pyo"}:
                continue
            rel = file_path.relative_to(source_dir).as_posix()
            arcname = f"{arc_prefix}/{rel}" if arc_prefix else rel
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            # Ensure world-readable permissions inside AWS Lambda Linux runtime
            info.external_attr = 0o100644 << 16
            zf.writestr(info, file_path.read_bytes())


def build_pydantic_layer() -> Path:
    if LAYER_ROOT.exists():
        shutil.rmtree(LAYER_ROOT)
    LAYER_PYTHON_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--platform",
        "manylinux2014_x86_64",
        "--implementation",
        "cp",
        "--python-version",
        "3.12",
        "--only-binary=:all:",
        "--upgrade",
        "--no-cache-dir",
        "--target",
        str(LAYER_PYTHON_DIR),
        "pydantic>=2.6.0,<3.0.0",
    ]
    print("[1/2] Installing pydantic v2 Linux x86_64 (cp312) wheels...")
    subprocess.run(cmd, check=True)

    # Verify compiled pydantic_core Linux .so exists inside layer
    so_files = list(LAYER_PYTHON_DIR.rglob("*cpython-312*linux*.so"))
    if not so_files:
        raise RuntimeError("Missing cpython-312 Linux .so inside pydantic layer; check pip output.")

    # Remove dist-info/bin bloat if present
    for bloat in LAYER_PYTHON_DIR.glob("*.dist-info"):
        shutil.rmtree(bloat, ignore_errors=True)

    layer_zip = DIST_DIR / "pydantic_layer.zip"
    zip_directory_posix(LAYER_ROOT, layer_zip)
    size_mb = layer_zip.stat().st_size / (1024 * 1024)
    print(f"      Built {layer_zip.relative_to(REPO_ROOT)} ({size_mb:.2f} MB) | SO: {so_files[0].name}")
    return layer_zip


def build_lambda_zips() -> None:
    print("[2/2] Packaging Lambda function archives...")
    for pkg in LAMBDA_PACKAGES:
        src_dir = REPO_ROOT / "src" / pkg
        out_zip = DIST_DIR / f"{pkg}.zip"
        zip_directory_posix(src_dir, out_zip, arc_prefix=pkg)
        size_kb = out_zip.stat().st_size / 1024
        print(f"      Built {out_zip.relative_to(REPO_ROOT)} ({size_kb:.1f} KB) | Handler: {pkg}.handler.lambda_handler")


def main() -> int:
    parser = argparse.ArgumentParser(description="Package Pydantic Lambda Layer and Lambda functions.")
    parser.add_argument("--skip-layer", action="store_true", help="Skip rebuilding pydantic_layer.zip")
    args = parser.parse_args()

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    if not args.skip_layer:
        build_pydantic_layer()
    build_lambda_zips()
    print("Done. All archives are ready in .build/dist/ (gitignored).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

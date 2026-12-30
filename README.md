# Pipeline for Validating the Quality of Uploaded CSV Data

- **Course:** Cloud Computing (`CLCO332779`) — HCMUTE, Round 2, HK1 2026–2027
- **Instructor:** TS. Huỳnh Xuân Phụng
- **Student:** `Nguyễn Đăk Lộc`
- **StudentID:** `24110107`
- **Scope:** Phase 1 (AWS Academy Learner Lab)

## Overview

Event-driven serverless data validation pipeline on AWS for user-uploaded CSV files (`≤ 50 MB`). Uploading a CSV file to Amazon S3 automatically triggers an AWS Step Functions workflow that validates schema, field values (`pandas` + `Pydantic v2`), and in-file duplicates, writes an XSS-safe HTML error report back to S3, loads valid records into Amazon DynamoDB (`csv_valid_records`) without overwriting existing items, records job summaries (`csv_validation_jobs`), and sends result or error notifications via Amazon SNS.

**Main architecture flow:**  
`S3 (Input)` → `Lambda (Trigger, 256 MB)` → `Step Functions (7 states)` → `Lambda (Validate, 1024 MB)` → `S3 (HTML Report + Errors CSV + Staging GZ)` → `Choice` → `Lambda (Load, 3008 MB / 64 workers)` → `DynamoDB (csv_valid_records & csv_validation_jobs)` → `SNS (Email)`

Supporting services: `SSM Parameter Store` (Standard Tier free config), `CloudWatch` (7-day logs, 9 custom metrics, 4-widget dashboard, 3 alarms), and `CloudFormation` (24 logical resources, 0 IAM resources reusing `LabRole`).

**Architecture diagrams:** [architecture_final.png](docs/architecture_final.png) ([PDF](docs/architecture_final.pdf) | [draw.io](docs/architecture_final.drawio)) — Week 1 proposal archived at [architecture_v1.png](docs/architecture_v1.png).

## End-to-End Data Flow (S3 → DynamoDB `csv_valid_records`)

1. **Upload (`S3 Input`):** A user uploads a CSV file (`≤ 50 MB`) under `uploads/` in the private `csv-val-input-<account>-us-east-1` bucket (Block Public Access, SSE-S3, HTTPS-only `DenyInsecureTransport`, 30-day lifecycle).
2. **Event Trigger & Guardrail (`TriggerLambda`):** An S3 `ObjectCreated` event invokes `csv-val-trigger`. It URL-decodes the key (`unquote_plus`), reads `/csv-quality-pipeline/config/max-file-size-mb` (`50`) from SSM Parameter Store, rejects invalid prefixes, non-`.csv` extensions, empty files, or files `> 50 MB`, and computes a deterministic `job_id` / `execution_name` via `SHA-256(bucket/key:etag)` so redelivered S3 events hit `ExecutionAlreadyExists` and are skipped idempotently. Only compact JSON metadata (`< 1 KiB`) is passed to Step Functions.
3. **Validation & Artifacts (`ValidateCSV` via Step Functions):** `csv-val-validator` (Python 3.12 with `AWSSDKPandas-Python312:16` + custom `csv-val-pydantic-py312` layer) downloads the CSV to `/tmp`, checks exact 8 required headers (`student_id, full_name, email, major, gpa, enrollment_date, credits, notes`) before `pandas` runs, streams chunks (`chunksize=10,000`, `dtype=str`, `utf-8-sig`) through `Pydantic v2`, and flags in-file `student_id` duplicates **after** value validation. It writes:
   - `reports/<job_id>/report.html` (always generated; HTML-escaped, capped at `max-html-error-rows=500` from SSM),
   - `reports/<job_id>/errors_full.csv` (generated when `error_count > 0`; formula-injection neutralized),
   - `staging/<job_id>/valid.csv.gz` (generated only when `valid_count > 0`).
4. **Branching (`Step Functions Choice`):**
   - If `schema_valid == true` **and** `valid_count > 0` → transitions to `LoadValidData`.
   - Otherwise → transitions to `SkipLoad` (`written_count = 0`, `skipped_existing_count = 0`) and notifies via SNS without touching DynamoDB.
5. **Conditional Load into DynamoDB (`LoadValidData` → `csv_valid_records`):** `csv-val-loader` (`3008 MB`, `900s` timeout, `LOADER_MAX_WORKERS=64`) streams `staging/<job_id>/valid.csv.gz` in 500-row windows with bounded-concurrency `ThreadPoolExecutor` and inserts each valid record into **`csv_valid_records`** (`PK: student_id`) using conditional `PutItem` (`ConditionExpression="attribute_not_exists(student_id)"`). Existing student records from prior uploads are preserved (`skipped_existing_count`), and a job summary is stored in **`csv_validation_jobs`** (`PK: job_id`). Scaling `LoadValidData` from `512 MB` to `3008 MB` improved write throughput ~5.0× (`~548 PutItem/s`), completing a `45.004 MB` (`105,575`-row) CSV end-to-end in `178.9s`.
6. **Notification & Observability (`SNS` + `CloudWatch`):** Step Functions publishes a PII-free result email (or a `Catch` failure alert) to Amazon SNS. All Lambdas emit structured JSON logs (7-day retention) and 9 custom metrics under namespace `CSVQualityPipeline`, visualized on a CloudWatch Dashboard with failure alarms routed to SNS.

## AWS Learner Lab Constraints

- **Region:** `us-east-1`
- **IAM:** Reuses pre-existing `LabRole` only (zero IAM users/roles created in CloudFormation)
- **Lambda concurrency:** ≤ 10 concurrent executions respected during load testing
- **Max test file size:** ≤ 50 MB enforced at `TriggerLambda`
- **No custom VPC:** Serverless services communicate over AWS-managed HTTPS endpoints (avoids NAT Gateway cost)
- **Cleanup:** Empty S3 buckets and delete the CloudFormation stack after every lab session; zero credentials stored in Git.

## Resource Tagging Plan

| Key | Value |
| :--- | :--- |
| `Project` | `csv-quality-pipeline` |
| `Owner` | `24110107` |
| `Course` | `CLCO332779` |
| `Environment` | `dev` |

## Repository Structure

```text
.
├── docs/           # Architecture diagrams (v1 & final drawio/png/pdf) and architecture_design.md
├── evidence/       # Un-cropped AWS Console/CLI screenshots & text/JSON logs (w1..w4, cost_cleanup)
├── infra/          # CloudFormation template (template.yaml - 24 resources, 0 IAM) and ASL (state_machine.asl.json)
├── sample-data/    # Sample CSV test datasets (valid, 3-row sanity, schema error, mixed XSS/formula, header-only, UTF-8 BOM)
├── scripts/        # Packaging (package.py), IaC deploy/cleanup (.ps1), benchmark generator & live W4 test runner
├── src/            # Lambda source code (trigger, validator, loader)
├── tests/          # Automated unit, generator & infrastructure tests (31 pytest cases)
└── worklogs/       # Weekly worklogs (Appendix A) and AI usage declaration (Appendix B)
```

## Local Testing & Packaging

```powershell
# 1. Install local dev/test dependencies
pip install -r requirements.txt

# 2. Run automated unit, generator, ASL, and CloudFormation tests (31 tests)
python -m pytest -v

# 3. Generate deterministic local benchmark datasets (10 KB .. 45 MB, 52 MB oversize, 4 concurrent) in .build/benchmarks/
python scripts/generate_test_data.py --suite

# 4. Build POSIX-safe Lambda ZIPs and Pydantic v2 Python 3.12 Linux layer (.build/dist/)
python scripts/package.py
```

## Deploy & Cleanup on AWS Learner Lab (`us-east-1`)

> **Prerequisites:** Active AWS Academy Learner Lab session credentials configured in `~/.aws/credentials` (outside this repository) and `AWS CLI v2` installed.

### Deploy 100% of Infrastructure via CloudFormation
```powershell
.\scripts\deploy.ps1 -AlertEmail "your-email@example.com"
```
After deployment finishes (`CREATE_COMPLETE`), open your email inbox and click **Confirm subscription** on the AWS SNS confirmation email before uploading test CSV files:
```powershell
aws s3 cp sample-data/04_mixed_errors_xss_formula.csv s3://csv-val-input-<ACCOUNT_ID>-us-east-1/uploads/
```

### Clean Up All Resources (End of Session)
```powershell
.\scripts\cleanup.ps1
```
The cleanup script empties the S3 buckets first (required before CloudFormation can remove S3 buckets), deletes the `csv-quality-pipeline` stack, removes the temporary deployment artifacts bucket, and verifies `Remaining = 0` for all project resources.

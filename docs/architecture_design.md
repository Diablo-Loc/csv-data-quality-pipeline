# Architecture Design v1 — Week 1 Proposal

- **Project:** Pipeline for Validating the Quality of Uploaded CSV Data *(Group: Serverless)*
- **Course:** Cloud Computing (`CLCO332779`) — HCMUTE | **Student:** `24110107`
- **Environment:** AWS Academy Learner Lab (`us-east-1`, `LabRole`)
- **Diagrams:** [architecture_v1.png](architecture_v1.png) | [architecture_v1.pdf](architecture_v1.pdf) | [architecture_v1.drawio](architecture_v1.drawio)

This document defines the proposed Phase 1 architecture for validating student CSV uploads (≤ 50 MB) before storing valid records in DynamoDB, generating an HTML error report on S3, and sending email notifications via SNS. It describes the **v1 design proposal**; end-to-end deployment and testing happen in Weeks 2–4.

---

## 1. End-to-End Processing Flow

| Step | Flow | Behavior |
| :--- | :--- | :--- |
| **1** | `User → S3 Input` | Uploads a CSV file (≤ 50 MB) under `uploads/` in the private Input bucket. |
| **2** | `S3 Input → TriggerLambda` | `ObjectCreated` event invokes `TriggerLambda`, which validates path, `.csv` extension, and file size against `max-file-size-mb`. Rejected files are logged without starting the workflow. |
| **3** | `TriggerLambda → Step Functions` | Calls `StartExecution` with metadata only (`bucket`, `key`, `etag`, `size_bytes`, `job_id`) — never CSV contents. |
| **4a / 4b** | `ValidateCSV ↔ S3 Input / Reports` | Reads the CSV from `S3 Input`, validates schema/values/duplicates (`pandas` + `Pydantic v2`), writes `report.html` (plus `errors_full.csv` and `valid.csv.gz` when applicable) to `S3 Reports`, and returns only status, counts, and S3 keys. |
| **5** | `Choice → LoadValidData → S3 Reports` | Runs `LoadValidData` only when `schema_valid == true` and `valid_count > 0`, reading staged rows from `S3 Reports`. |
| **6** | `LoadValidData → DynamoDB` | Writes valid records using the duplicate policy in Section 4 and returns written/skipped counts. |
| **7** | `Workflow → SNS` | The `No` branch and successful load both transition to `Publish result`. Runtime/service errors caught by `Catch` route to `Publish failure`. |
| **8** | `SNS → Subscriber Email` | Sends job ID, status, counts, and report S3 reference (never raw student PII). |

**Key design choices:**
- **Two separate S3 buckets (`Input` vs `Reports`):** Prevents report/staging writes from re-triggering the input workflow (avoids recursive invocation).
- **Metadata-only workflow state:** Step Functions has a **256 KiB** payload limit; CSV inputs (≤ 50 MB) and intermediate outputs stay in S3 while the state machine carries compact JSON metadata.
- **Retry vs Catch:** Limited retries apply only to transient AWS service errors, never to invalid user data.

---

## 2. Service Choices & Learner Lab Constraints

| Service | Role | Rationale & Learner Lab Considerations | Alternative Not Chosen |
| :--- | :--- | :--- | :--- |
| **Amazon S3** (2 buckets) | Input CSVs, HTML reports, full error CSV, staging | Durable object storage with Block Public Access, SSE-S3, HTTPS-only policy, and 30-day lifecycle expiration (lifecycle does not replace session cleanup). | Single bucket (higher recursive-trigger risk). |
| **AWS Lambda** (3 functions) | `TriggerLambda`, `ValidateCSV`, `LoadValidData` | Event-driven pay-per-use (`$0` idle); decoupled functions are easy to test independently. `ValidateCSV` uses `pandas` + `Pydantic` on Python 3.12; RAM/duration near 50 MB must be benchmarked in Week 4. Respects Learner Lab limit (`≤ 10` concurrent executions). | EC2 (idle hourly cost, patching overhead); AWS Glue (heavy startup for ≤ 50 MB, Lab concurrency = 1). |
| **AWS Step Functions** (Standard) | Orchestrates Validate → Choice → Load → Notify | Clear visual state tracking, `Choice` skips unnecessary DB writes, built-in `Retry`/`Catch` error paths. | Direct Lambda-to-Lambda chaining (poor visibility and error handling). |
| **Amazon DynamoDB** | Stores valid records & job summaries | Serverless key-value store with On-Demand billing (suited to irregular test traffic) and encryption at rest. | Amazon RDS (hourly compute cost risks Lab budget, requires VPC/stop-start management). |
| **Amazon SNS** | Completion & technical-error email alerts | Decouples notifications from validation logic; integrates directly with Step Functions and CloudWatch Alarms; email subscription requires confirmation. | Amazon SES (extra sandbox/domain verification). |
| **IAM `LabRole`** | Execution role for Lambda & Step Functions | Reuses the Learner Lab pre-existing role (creating IAM users/roles is prohibited). Actual write/deploy permissions per service still require runtime verification in Weeks 2–3. | Custom least-privilege IAM roles (blocked by Lab). |
| **SSM Parameter Store** | Stores `max-file-size-mb=50`, `max-html-error-rows=500` | Standard Tier is free (`$0`) and removes hardcoded limits. Diagram v1 shows `ValidateCSV` reading report config; `TriggerLambda` lookup will be added to the final diagram if wired in code. | Secrets Manager (`$0.40`/secret/month); hardcoded constants. |
| **Amazon CloudWatch** | Logs (7-day retention), custom metrics, alarms, dashboard | Diagnoses failures beyond email alerts; alarms notify SNS on Lambda/workflow errors. Icons in v1 are planned monitoring, not yet deployed. | External monitoring tools (cost and credentials overhead). |
| **AWS CloudFormation** | Reproducible IaC deploy & cleanup | Native AWS IaC that reuses existing `LabRole` (does not create `LabRole` or confirm SNS emails automatically). | AWS CDK (requires IAM bootstrap role blocked in Lab). |

### Availability, Security, Cost & No Custom VPC
- **Availability:** Managed serverless services reduce server operations, with `Retry`/`Catch` for transient faults; this remains a single-region (`us-east-1`) design without multi-region failover.
- **Security:** Private S3 buckets (Block Public Access, SSE-S3, HTTPS-only `DenyInsecureTransport`), DynamoDB encryption at rest, no PII in SNS emails, and no credentials in Git.
- **No Custom VPC:** All services communicate over AWS-managed HTTPS endpoints; attaching Lambda to a private VPC would require a NAT Gateway (~`$32`/month) and add ENI overhead without benefit for Phase 1.
- **Cost:** Pay-per-use serverless model (`$0` idle), 30-day S3 lifecycle, 7-day log retention, free SSM Standard Tier, and end-of-session cleanup. Actual costs will be measured via Cost Explorer and CloudWatch metrics in Week 4.

---

## 3. CSV Schema & Validation Rules

Proposed sample dataset (`students.csv`, 8 columns — self-defined for Phase 1 testing):

| Column | Type | Validation Rule |
| :--- | :--- | :--- |
| `student_id` | Required string | Non-empty after trim; read as string to preserve leading zeros; duplicate key. |
| `full_name` | Required string | Non-empty; supports UTF-8 Vietnamese characters. |
| `email` | Required string | Valid email syntax (syntax check only, not mailbox existence). |
| `major` | Required string | Non-empty; validated against allowed major codes (`IT, SE, CS, DS, IS, CE, AI`). |
| `gpa` | Required float | Finite number in range `0.00` to `4.00`. |
| `enrollment_date` | Required date | Valid calendar date in `YYYY-MM-DD` format. |
| `credits` | Required integer | Integer `>= 0` (upper bound `<= 200`). |
| `notes` | Optional string | May be empty; trimmed, HTML-escaped in reports, sanitized for CSV export. |

### Validation Order & S3 Outputs
1. **File & Schema Check:** Verify readability/UTF-8 decoding and exact 8 required headers (missing, extra, or duplicate column names fail at file level; `notes` column must exist even if cells are empty).
2. **Value Validation:** `pandas` reads rows in chunks (`student_id` kept as string) and `Pydantic v2` validates each row, recording 1-based row numbers and error reasons.
3. **In-File Duplicate Check:** Runs **after** value validation — the first **valid** row for a `student_id` is kept; subsequent valid rows with the same ID are flagged as duplicates. An invalid row does **not** block a later valid row with the same ID.

**Artifacts written per job to `S3 Reports` (isolated by `job_id`):**
- `reports/<job_id>/report.html`: Full summary counts and up to `max-html-error-rows` (500 from SSM) escaped error rows; validation still checks 100% of rows beyond the display cap.
- `reports/<job_id>/errors_full.csv`: Complete error list (private access; neutralized against spreadsheet formula injection).
- `staging/<job_id>/valid.csv.gz`: Compressed valid rows written only when `valid_count > 0`.

*(Planned 3-row sanity case: valid `0017` + duplicate valid `0017` + `0018` with bad email → 1 staged row and 2 logged errors; to be executed in Week 2.)*

---

## 4. DynamoDB Design, Duplicate Policy & Tagging

| Table | Partition Key | Purpose |
| :--- | :--- | :--- |
| `csv_valid_records` | `student_id` (`String`) | Stores accepted student records plus `source_job_id` for traceability. |
| `csv_validation_jobs` | `job_id` (`String`) | Tracks file metadata, status, validation/write/skip counts, report S3 key, and errors. |

*(Step 6 in `architecture_v1.png` illustrates writing valid records; if `csv_validation_jobs` updates are added across all branches in Weeks 2–3, the final diagram will reflect them. Neither table was created in Week 1.)*

### Handling Three Distinct Duplicate Cases
1. **In-file duplicates:** Filtered in `ValidateCSV` before staging (Section 3).
2. **Cross-upload duplicates:** v1 policy preserves existing records in `csv_valid_records` using conditional `PutItem` with `attribute_not_exists(student_id)` (note: standard `PutItem` overwrites, and `BatchWriteItem` does not support condition expressions). Skipped conflicts are recorded in job results and SNS summaries rather than the pre-load HTML validation report.
3. **Redelivered S3 events:** S3 may deliver duplicate events for the same upload. A deterministic job/execution name derived from object key and ETag helps prevent duplicate runs (`StartExecution` returns an active run for identical name + input, or raises `ExecutionAlreadyExists` if closed/different), and redelivery tests in Week 4 will verify both DB writes and email behavior.

### Resource Tagging Plan

| Tag Key | Value |
| :--- | :--- |
| `Project` | `csv-quality-pipeline` |
| `Owner` | `24110107` |
| `Course` | `CLCO332779` |
| `Environment` | `dev` |

---

## 5. Week 1 Learner Lab Pre-Flight Summary (Dec 9, 2026)

Week 1 verified environment readiness and created/cleaned up initial foundation resources in `us-east-1` (un-cropped screenshots stored in `evidence/w1/`):

| Area | Verified in Week 1 | Remaining (Weeks 2–4) |
| :--- | :--- | :--- |
| **Region & IAM** | `us-east-1` active; `LabRole` ARN resolved (`01_lab_preflight_cli.png`). | Verify actual deploy/write permissions for Lambda, Step Functions, DynamoDB, SNS, CloudFormation. |
| **Pandas Layer & Cost** | Retrieved `AWSSDKPandas-Python312:16` metadata; Cost Explorer API responded (`01_lab_preflight_cli.png`). | Attach and import Pandas + Pydantic in Lambda; measure real cost after pipeline runs. |
| **S3 Foundation** | Created both private buckets with Block Public Access, SSE-S3, HTTPS-only policy, 30-day lifecycle, and 4 tags (`02_s3_buckets_console.png`, `03_s3_security_tags.png`). | Recreate via CloudFormation and wire S3 event notifications. |
| **SSM Parameters** | Created `max-file-size-mb` (`50`) and `max-html-error-rows` (`500`) in Standard Tier with 4 tags (`04_ssm_parameters.png`). | Read dynamically inside Lambda handlers. |
| **Session Cleanup** | Deleted Week 1 buckets and SSM parameters (`Remaining S3 = 0`, `Remaining SSM = 0`; `05_w1_cleanup.png`, commit `5e682f6`). | Full CloudFormation stack cleanup script and final cost report. |

---

## References
- AWS Step Functions — Service Quotas (`https://docs.aws.amazon.com/step-functions/latest/dg/service-quotas.html`)
- AWS Step Functions — `StartExecution` API (`https://docs.aws.amazon.com/step-functions/latest/apireference/API_StartExecution.html`)
- Amazon S3 — Event Notifications (`https://docs.aws.amazon.com/AmazonS3/latest/userguide/EventNotifications.html`)
- Amazon DynamoDB — `PutItem` & `BatchWriteItem` APIs (`https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/`)

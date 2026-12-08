# Pipeline for Validating the Quality of Uploaded CSV Data

- **Course:** Cloud Computing (`CLCO332779`) — HCMUTE, Round 2, HK1 2026–2027
- **Instructor:** TS.Huỳnh Xuân Phụng
- **Student:** `Nguyễn Đăk Lộc`
- **StudentID:** `24110107`
- **Scope:** Phase 1 (AWS Academy Learner Lab)

## Overview

Serverless data validation pipeline on AWS for uploaded CSV files (≤ 50 MB). When a CSV file is uploaded to S3, the workflow checks schema, field values (`pandas` + `pydantic`), and duplicates, writes an HTML error report back to S3, loads valid records into DynamoDB, and sends a result summary via SNS.

**Main flow:**  
`S3 (Input)` → `Lambda (Trigger)` → `Step Functions` → `Lambda (Validate)` → `S3 (HTML Report)` + `Lambda (Load)` → `DynamoDB` → `SNS (Email)`

Supporting services: `SSM Parameter Store` (config), `CloudWatch` (logs, metrics, alarms, dashboard), `CloudFormation` (IaC).

## AWS Learner Lab Constraints

- **Region:** `us-east-1`
- **IAM:** Uses `LabRole` only (no IAM user/role creation)
- **Lambda concurrency:** ≤ 10 concurrent executions
- **Max test file size:** ≤ 50 MB
- **Cleanup:** Delete/clean up resources after each lab session; no credentials stored in Git.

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
├── docs/           # Architecture diagram and design notes
├── evidence/       # Un-cropped AWS Console/CLI screenshots (w1..w4, cost_cleanup)
├── infra/          # CloudFormation templates and Step Functions definition
├── sample-data/    # Small CSV test cases
├── scripts/        # Helper scripts for deployment, testing, and cleanup
├── src/            # Lambda source code (trigger, validator, loader)
├── tests/          # Unit tests (pytest)
└── worklogs/       # Weekly worklogs (Appendix A) and AI declaration (Appendix B)
```

## Deploy & Cleanup

*(To be updated with full CloudFormation `deploy` and `cleanup` commands once IaC templates are finalized in Week 3.)*

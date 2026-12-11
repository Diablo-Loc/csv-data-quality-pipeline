# Weekly Worklog — Week 1 (Appendix A)

**Week:** 1 (`04/12/2026` – `11/12/2026`)  
**Student:** `24110107` *(Solo — Team Leader)*  
**Project:** Pipeline for Validating the Quality of Uploaded CSV Data *(Group: Serverless)*  
**Repository:** `https://github.com/Diablo-Loc/csv-data-quality-pipeline`

> *Note: Verify each hour entry against your actual time spent before final submission.*

| Date | Task performed | Hours | AWS services / resources | Evidence (link / file) | Problems & how solved |
| :--- | :--- | ---: | :--- | :--- | :--- |
| 04/12 | Registered approved topic on HCMUTE portal; reviewed official topic requirements (Phase 1 vs Phase 2–3), 9-criterion evaluation rubric, and AWS Learner Lab limits (`us-east-1`, `LabRole`, Lambda concurrency ≤ 10, CSV ≤ 50 MB) | 1.5 | Planning / Documentation | Portal registration approval | Clarified mandatory Phase 1 services (`S3`, `Step Functions`, `Lambda`, `DynamoDB`, `SNS`) and excluded Phase 2–3 / custom VPC from initial scope |
| 08/12 | Finalized 4-week milestone plan; installed `AWS CLI v2.43.4`; initialized Git repo `csv-data-quality-pipeline` with folder layout, `.gitignore` (blocking credentials/keys), `README.md`, and resource tagging plan; pushed to GitHub | 2.0 | Git / GitHub, AWS CLI v2 | `README.md`; `.gitignore`; commit `e474650` | `aws` CLI was not installed on Windows → installed via `winget install Amazon.AWSCLI` and reopened PowerShell |
| 09/12 | Connected to AWS Learner Lab (`us-east-1`), verified `LabRole`, service permissions, Cost Explorer, and `AWSSDKPandas-Python312:16` layer; created 2 private S3 buckets (Block Public Access, SSE-S3, `DenyInsecureTransport` HTTPS policy, 30d lifecycle, 4 tags) and 2 SSM Parameter Store Standard parameters (`max-file-size-mb=50`, `max-html-error-rows=500`) via Console; verified via CLI and cleaned up all Week 1 resources at session end | 2.5 | IAM (`LabRole`), S3 (`csv-val-input-*`, `csv-val-reports-*`), SSM Parameter Store, Lambda Layer, Cost Explorer | `evidence/w1/01_lab_preflight_cli.png` .. `05_w1_cleanup.png`; commit `5e682f6` | 1) Notepad saved `~/.aws/credentials` as `credentials.txt` → fixed filename and added `~/.aws/config`. 2) PowerShell split comma in Cost Explorer `--time-period` → quoted `"Start=...,End=..."`. 3) `list-layer-versions` denied on public layer → verified with `get-layer-version-by-arn` (`:16`). |
| 11/12 | Studied Step Functions payload limits (256 KiB), DynamoDB conditional `PutItem` vs `BatchWriteItem`, and duplicate/XSS handling; drew Architecture Diagram v1 with AWS Icons in draw.io, exported clean PNG and single-page PDF; wrote and refined `docs/architecture_design.md` | 2.5 | Architecture Design (`S3`, `Lambda`, `Step Functions`, `DynamoDB`, `SNS`, `SSM`, `CloudWatch`, `CloudFormation`) | `docs/architecture_v1.drawio`; `docs/architecture_v1.png`; `docs/architecture_v1.pdf`; `docs/architecture_design.md`; commit `aa3666d` | 1) Fixed diagram step numbering gap (`4b → 5b` to `5`) and turned off grid lines on PNG/PDF export. 2) Fixed machine-translated technical terms in early English draft (e.g., `Environment=dev`) so doc matches diagram and actual AWS tags. |
| **Total** | | **8.5** | | | |

---

## Week 1 Deliverables Summary
- **Architecture diagram v1 & service justification:** `docs/architecture_v1.png`, `docs/architecture_v1.pdf`, `docs/architecture_v1.drawio`, `docs/architecture_design.md`
- **Git repository & tagging plan:** `https://github.com/Diablo-Loc/csv-data-quality-pipeline` (`Project=csv-quality-pipeline`, `Owner=24110107`, `Course=CLCO332779`, `Environment=dev`)
- **First AWS Learner Lab resources & cleanup:** `evidence/w1/01_lab_preflight_cli.png` through `evidence/w1/05_w1_cleanup.png` (un-cropped, showing Account ID, `us-east-1`, and timestamps)
- **AI usage declared:** `worklogs/ai_usage_declaration.md`

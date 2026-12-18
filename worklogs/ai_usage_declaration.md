# AI Usage Declaration & Team Contribution (Appendix B)

**Project:** Pipeline for Validating the Quality of Uploaded CSV Data *(Group: Serverless)*  
**Course:** Cloud Computing (`CLCO332779`) — HCMUTE  
**Student:** Nguyễn Đăk Lộc (`24110107`)

| Part of the work | AI tool | What you asked / used it for | How you checked and adapted the result |
| :--- | :--- | :--- | :--- |
| Topic selection & Week 1 planning | ChatGPT, Gemini (Antigravity) | Compare course topics against solo workload, map official requirements to the 9-criterion rubric, and structure a 4-week plan | Cross-checked all requirements directly against the HCMUTE portal description and `Student_Project_Guide_and_Rubric.docx`; kept scope strictly to Phase 1 |
| Repository setup (`.gitignore`, `README.md`) | Gemini (Antigravity) | Draft concise `.gitignore` security rules and initial `README.md` structure | Reviewed every blocked secret pattern and tagging table; created folders, initialized Git, and pushed commits manually to GitHub (`e474650`) |
| Learner Lab pre-flight & Console guidance (Week 1) | Gemini (Antigravity) | Get AWS CLI verification commands and S3/SSM security setup steps (`DenyInsecureTransport`, SSE-S3, lifecycle) | Executed all CLI checks and created/deleted S3 buckets and SSM parameters manually in my own AWS Learner Lab account (`us-east-1`); troubleshot Notepad `.txt`, PowerShell quoting, and `get-layer-version-by-arn`; captured un-cropped evidence `01..05` |
| Architecture diagram v1 review & `docs/architecture_design.md` (Week 1) | Gemini (Antigravity) | Review my draw.io diagram for numbering/export issues; tighten and fix English translation errors in my architecture design draft | Drew `architecture_v1.drawio` and exported PNG/PDF myself; rejected unnecessary diagram arrows and kept accurate labels (`5. GetObject`, `pandas + Pydantic`); verified all technical terms, tag values (`dev`), and references in `architecture_design.md` before committing (`aa3666d`) |
| Week 1 worklog formatting | Gemini (Antigravity) | Format Week 1 worklog into Appendix A Markdown table | Verified all dates, real commit hashes (`e474650`, `5e682f6`, `aa3666d`), evidence filenames, actual problems encountered, and hours before submitting |
| Core Lambda modules & unit tests (`src/validator/`, `src/loader/`, `src/trigger/`, `tests/`) (Week 2) | Gemini (Antigravity) | Generate initial Python modules for chunked `pandas`/`Pydantic v2` CSV validation, XSS-safe HTML report, conditional DynamoDB `PutItem` loader, S3 trigger guardrails, sample CSVs, and `pytest` unit tests | Read through every module and design choice; corrected Vietnamese sample data (`Nguyễn Đăk Lộc`), verified `skip_blank_lines=False`, formula-injection neutralization, duplicate ordering, and conditional `PutItem` behavior; ran `pytest -v` locally (20/20 passed) and inspected rendered HTML report before committing (`2d577c8`, `6543ab3`) |
| Lambda packaging & live AWS deployment/testing (`scripts/package.py`, CLI commands) (Week 2) | Gemini (Antigravity) | Write POSIX-safe ZIP/layer packaging script for `pydantic` `cp312` Linux wheels and AWS CLI commands for component deployment, invocation, and cleanup | Built `pydantic_layer.zip` (2.57 MB) and Lambda ZIPs locally; deployed all resources (`S3`, `SSM`, `DynamoDB`, custom layer, 3 Lambdas with `LabRole` + 4 tags) in my own Learner Lab account (`us-east-1`); executed 7 live invocations, fixed Windows UTF-8 CLI encoding (`chcp 65001`), verified live S3 `report.html`, DynamoDB items, CloudWatch logs/metrics, and cleanup (`Remaining = 0`); captured 7 un-cropped screenshots (`5882f3a`, `093b20f`) |
| Week 2 worklog formatting | Gemini (Antigravity) | Format Week 2 worklog (Appendix A) and portal report structure matching Week 1 instructor feedback | Checked actual logged hours from `Time_work.txt` (8.8h), verified all real commit hashes, evidence files, and live AWS metrics before submitting |

---

## Team Contribution

| Student | Main responsibilities | Total hours (4 weeks) | Signature |
| :--- | :--- | ---: | :--- |
| Student 1: Nguyễn Đăk Lộc (`24110107`, Solo — Team Leader) | Full project ownership: architecture design, AWS Learner Lab setup, Lambda/Step Functions/DynamoDB/SNS implementation, CloudFormation IaC, CloudWatch monitoring, testing, cost & cleanup, report, and demo video | *(In progress — W1: 8.5h, W2: 8.8h; Cumulative: 17.3h)* | |

*I declare that this project is my own work, carried out in my AWS Learner Lab account, and that all AI assistance and external sources are acknowledged above.*

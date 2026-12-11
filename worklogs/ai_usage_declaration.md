# AI Usage Declaration & Team Contribution (Appendix B)

**Project:** Pipeline for Validating the Quality of Uploaded CSV Data *(Group: Serverless)*  
**Course:** Cloud Computing (`CLCO332779`) — HCMUTE  
**Student:** `24110107`

| Part of the work | AI tool | What you asked / used it for | How you checked and adapted the result |
| :--- | :--- | :--- | :--- |
| Repository setup (`.gitignore`, `README.md`) | Gemini (Antigravity) | Draft concise `.gitignore` security rules and initial `README.md` structure | Reviewed every blocked secret pattern and tagging table; created folders, initialized Git, and pushed commits manually to GitHub (`e474650`) |
| Learner Lab pre-flight & Console guidance | Gemini (Antigravity) | Get AWS CLI verification commands and S3/SSM security setup steps (`DenyInsecureTransport`, SSE-S3, lifecycle) | Executed all CLI checks and created/deleted S3 buckets and SSM parameters manually in my own AWS Learner Lab account (`us-east-1`); troubleshot Notepad `.txt`, PowerShell quoting, and `get-layer-version-by-arn`; captured un-cropped evidence `01..05` |
| Architecture diagram v1 review & `docs/architecture_design.md` | Gemini (Antigravity) | Review my draw.io diagram for numbering/export issues; tighten and fix English translation errors in my architecture design draft | Drew `architecture_v1.drawio` and exported PNG/PDF myself; rejected unnecessary diagram arrows and kept accurate labels (`5. GetObject`, `pandas + Pydantic`); verified all technical terms, tag values (`dev`), and references in `architecture_design.md` before committing (`aa3666d`) |
| Week 1 worklog formatting | Gemini (Antigravity) | Format Week 1 worklog into Appendix A Markdown table | Verified all dates, real commit hashes (`e474650`, `5e682f6`, `aa3666d`), evidence filenames, actual problems encountered, and hours before submitting |

---

## Team Contribution

| Student | Main responsibilities | Total hours (4 weeks) | Signature |
| :--- | :--- | ---: | :--- |
| Student 1: `24110107` *(Solo — Team Leader)* | Full project ownership: architecture design, AWS Learner Lab setup, Lambda/Step Functions/DynamoDB/SNS implementation, CloudFormation IaC, CloudWatch monitoring, testing, cost & cleanup, report, and demo video | *(In progress — Week 1: 8.5h)* | |

*I declare that this project is my own work, carried out in my AWS Learner Lab account, and that all AI assistance and external sources are acknowledged above.*

# 05 - Cross-Model Adversarial Review

- **Code Author(s):** `{{AUTHOR}}`
- **Independent Reviewer(s):** `{{REVIEWER}}`
- **Diff Base:** `develop`
- **Review Verdict:** `PENDING` (`APPROVED` | `CHANGES_REQUESTED`)

## Findings

### CRITICAL (Must Fix Before Release)
- None yet.

### WARNING (Fix or Document Explicit Rationale)
- None yet.

### INFO (Optional / Non-Blocking)
- None yet.

## Security & Reliability Sign-Off
- [ ] Multi-tenant `CompanyID` / RBAC / IDOR checked
- [ ] Dual-DB (PostgreSQL + MSSQL) safe + migration `down()` verified
- [ ] No hardcoded secrets / plaintext connection strings / PII in logs
- [ ] Cross-repo contracts (API / Queue / Webhook) match across producers & consumers
- [ ] All affected automated checks & runtime/browser QA green

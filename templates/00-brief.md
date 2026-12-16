# 00 - Task Brief

- **Task ID:** `{{TASK_ID}}`
- **Title:** `{{TITLE}}`
- **Type:** `{{MODE}}` (`feature` | `bug` | `hotfix` | `refactor`)
- **Lane:** `{{LANE}}` (`S` small | `M` default | `L` cross-repo/schema/payroll/money/auth | `H` hotfix)
- **ClickUp URL:** _(paste link)_
- **Affected Repos:** `{{REPOS}}`
- **Release Branch:** `{{BRANCH}}` _(same branch name across all affected repos)_
- **Base Branch:** `{{BASE}}`
- **Created:** `{{DATE}}`

## Problem Statement
_(1-3 sentences: what user/business problem are we solving?)_

## Acceptance Criteria
- [ ] AC1:
- [ ] AC2:
- [ ] AC3:

## Non-Goals / Out of Scope
- _(Explicitly state what we will NOT touch to prevent scope creep)_

## Constraints & Risks
- Dual-DB (PG + MSSQL)? `Yes / No`
- Multi-tenant / RBAC impact? `Yes / No`
- Cross-repo API / Queue / DB contract impact? `Yes / No`
- Production migration / backfill required? `Yes / No`

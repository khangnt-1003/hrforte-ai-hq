---
name: council
description: Orchestrate the HRForte multi-model AI Engineering Team (Antigravity Lead + Claude Architect + Codex Critic) across hr-leave-module, hrf-back-dnc, time-tracker-api, and hrforte-web-app. Use when starting a ClickUp task, new feature, complex bug, or production hotfix requiring multi-model debate, plan approval, implementation, cross-model review, and staged release.
metadata:
  source: hrforte-core
---

# HRForte Multi-Model AI Council Workflow

Coordinates **Antigravity** (Lead / FE / Browser QA / Release), **Claude Code** (Principal BE Architect), and **Codex CLI** (Adversarial Critic & Edge-Case Hunter) via the shared Blackboard at `<WORKSPACE>/_ai-hq/tasks/<TASK_ID>/`.

> Cross-platform scripts live in `<WORKSPACE>/_ai-hq/scripts/`:
> - **Windows:** `powershell -ExecutionPolicy Bypass -File <WORKSPACE>\_ai-hq\scripts\council.ps1 ...`
> - **macOS (iMac):** `<WORKSPACE>/_ai-hq/scripts/council.sh ...`

## Hard Governance Rules
1. **Two Mandatory Human Gates:**
   - **Human Gate #1:** STOP and ask the user to approve `03-plan.md` before writing production code.
   - **Human Gate #2:** STOP and ask the user to approve `05-review.md` + `06-release.md` before `git push`, deployment branch merges (`dev`/`mia`/`map-stag`), or `gh pr create`.
2. **Never Mark Your Own Homework:** Code written by Claude MUST be reviewed by Codex (and vice versa). UI changes in `hrforte-web-app` MUST be verified in a real browser.
3. **Max 2 Debate Rounds:** No rambling AI-to-AI chat. Every round outputs *Assumptions, Concrete Recommendation, Risks (`file:line`)*.
4. **One-Way Deploy Only:** NEVER merge `deployment/*` back into a feature/release branch. Always checkout back to `<RELEASE_BRANCH>` across every touched repo.

## 6-Stage Execution Procedure

### Stage 1: Intake & Multi-Repo Research
1. Initialize the Blackboard:
   - Windows: `powershell -ExecutionPolicy Bypass -File ..\_ai-hq\scripts\council.ps1 init -TaskId <TASK_ID> -Title "<TITLE>" -Mode <feature|bug|hotfix> -Repos <repo1,repo2>`
   - macOS: `../_ai-hq/scripts/council.sh init --task-id <TASK_ID> --title "<TITLE>" --mode <feature|bug|hotfix> --repos <repo1,repo2>`
2. Fill `00-brief.md` from the ClickUp task (ACs, non-goals, affected repos, release branch).
3. Inspect affected code across repos and run `blast-radius` + `cross-repo-contract`. Record evidence in `01-research.md`.

### Stage 2: Structured Council Debate & Plan
1. Run cross-model debate (Claude Round 1 Proposal -> Codex Round 1 Adversarial Critique):
   - Windows: `powershell -ExecutionPolicy Bypass -File ..\_ai-hq\scripts\council.ps1 debate -TaskId <TASK_ID>`
   - macOS: `../_ai-hq/scripts/council.sh debate --task-id <TASK_ID>`
2. Synthesize accepted/rejected critiques in `02-debate.md` (Round 2) and write the single concrete, dependency-ordered plan in `03-plan.md`.
3. **PAUSE AT HUMAN GATE #1:** Present a concise summary of `03-plan.md` + key trade-offs and wait for user approval.

### Stage 3: Parallel Implementation
1. Ensure every affected repo is on the same `<RELEASE_BRANCH>` (use `council.ps1 worktree` if parallelizing edits inside one repo).
2. Load `tdd-characterization` and `unslop-refactor` + repo domain skills.
3. Implement strictly per `03-plan.md`. Log changed files in `04-impl-log.md`.

### Stage 4: Hard Verification Gate
- Load `verify-runtime`. Run real build, lint, cycle check, unit tests, and Browser QA (for `hrforte-web-app`).
- Paste exact commands and exit codes into `04-impl-log.md`.

### Stage 5: Cross-Model Adversarial Review
1. Run independent review across all affected repos:
   - Windows: `powershell -ExecutionPolicy Bypass -File ..\_ai-hq\scripts\council.ps1 review -TaskId <TASK_ID> -Author <claude|codex|antigravity>`
   - macOS: `../_ai-hq/scripts/council.sh review --task-id <TASK_ID> --author <claude|codex|antigravity>`
2. Load `adversarial-review`. Fix EVERY `CRITICAL` finding and re-verify before proceeding.

### Stage 6: Controlled Release Pipeline
1. **PAUSE AT HUMAN GATE #2:** Show verification evidence (`04-impl-log.md`), review verdict (`05-review.md`), and exact git/deploy/PR actions in `06-release.md`.
2. After approval:
   - Conventional commit & push `<RELEASE_BRANCH>`.
   - Deploy sequentially (`dev` -> `mia` -> `map-stag`) following `deploy` rules and checkout back to `<RELEASE_BRANCH>`.
   - Create GitHub PR into `develop` via `gh pr create --base develop` using the `pr` template + ClickUp link + verification summary.
   - Suggest `/docs` if architecture or domain rules changed.

## Hotfix Fast-Track
For urgent production hotfixes (`-Mode hotfix`): compress Stage 2 to 1 concise critique pass, but **NEVER skip** `blast-radius`, `verify-runtime`, `adversarial-review`, or the two Human Gates.

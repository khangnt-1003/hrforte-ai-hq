# 06 - Release & PR Checklist ({{TASK_ID}})

- **Release Branch:** `{{BRANCH}}`  |  **Base:** `{{BASE}}`
- **Human Gate #2:** tracked in `meta.json` (review sha + code fingerprint per repo). The user approves with
  `council approve --task-id {{TASK_ID}} --gate release`. Any code change afterwards makes it STALE and the guard
  hook refuses push/deploy.
- **After Gate #2 the steps below run without further prompts** (autonomy policy, `config/repos.json`): the user
  approved exactly this code. The guard still asks for AI-resolved merge conflicts, force push and PR merge, and
  refuses code that differs from the approved fingerprint. Report every step in the summary.

## Before Gate #2
- [ ] `council next` says `6-release-gate` (verify passed on the current code, review is current, 0 open CRITICAL)
- [ ] Browser QA / migration evidence recorded in `04-impl-log.md` where relevant
- [ ] All repos on `{{BRANCH}}`; `git status` shows only the intended changes

## Release (autonomous after Gate #2; record each step here)
- [ ] Commit (conventional message: `feat:` / `fix:` / `refactor:` ... + ClickUp ID) in each repo
- [ ] Sync `{{BRANCH}}` with latest `origin/{{BASE}}`, re-run `council verify` if anything merged
- [ ] Push `{{BRANCH}}`
- [ ] Deploy with the repo's `deploy` skill: `deployment/dev` -> `deployment/mia` -> `deployment/map-stag`
      (only the envs the user names), verify CI/CD after each
- [ ] Every touched repo checked out back on `{{BRANCH}}` (`git branch --show-current`)
- [ ] PR to `{{BASE}}` (`gh pr create --base {{BASE}}`) with ClickUp link + verification summary

## Pull Requests
| Repo | PR URL | CI green | ClickUp updated | Docs updated |
|---|---|---|---|---|
| | | [ ] | [ ] | [ ] |

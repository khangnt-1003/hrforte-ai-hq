# 06 - Release & PR Checklist

- **Human Gate #2 Status:** `PENDING_APPROVAL` _(change to `APPROVED` before push/deploy/PR)_
- **Release Branch:** `<RELEASE_BRANCH>`
- **Base Branch:** `develop`

## Pre-Release Safety Checks
- [ ] `05-review.md` verdict is `APPROVED` with 0 unresolved `CRITICAL` findings
- [ ] All repos are on `<RELEASE_BRANCH>` with clean `git status`
- [ ] Conventional commit messages verified (`feat:`, `fix:`, `refactor:`, etc.)

## Deployment Pipeline (Strict One-Way Flow)
> NEVER merge `deployment/*` back into `<RELEASE_BRANCH>`. Always checkout back to `<RELEASE_BRANCH>` at the end!

- [ ] Sync `<RELEASE_BRANCH>` with latest `origin/develop`
- [ ] Push `<RELEASE_BRANCH>`
- [ ] Deploy to `deployment/dev` & verify CI/CD
- [ ] Deploy to `deployment/mia` & verify CI/CD
- [ ] Deploy to `deployment/map-stag` & verify CI/CD
- [ ] Verified every touched repo is checked back out on `<RELEASE_BRANCH>`

## GitHub Pull Requests -> `develop`
| Repo | PR URL | ClickUp Updated | Wiki `/docs` Updated |
|---|---|---|---|
| `hr-leave-module` | | [ ] | [ ] |
| `hrf-back-dnc` | | [ ] | [ ] |
| `time-tracker-api` | | [ ] | [ ] |
| `hrforte-web-app` | | [ ] | [ ] |

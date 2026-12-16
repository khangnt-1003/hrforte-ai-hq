---
name: council
description: Run an HRForte task through the multi-model AI council (Claude architect, Codex critic, Antigravity lead, with automatic fallback when a model is out of quota) and two human gates. Use when starting a ClickUp feature, bug or hotfix, or when the user gives a requirement directly in chat without a ClickUp task, for hr-leave-module, hrf-back-dnc, time-tracker-api or hrforte-web-app; when the user says "council"; or to know the current stage/gate of a task. Not for one-line fixes or questions.
metadata:
  source: ai-hq
---

# HRForte multi-model council

The CLI lives in `_ai-hq/scripts/` next to the company repos (the workspace). Call it as
`../_ai-hq/scripts/council.sh <command>` (macOS/Linux) or `..\_ai-hq\scripts\council.ps1 <command>` (Windows).
State lives in `_ai-hq/tasks/<TASK_ID>/` (git-ignored). **Always start with `council next --task-id <ID>`**:
it reads the state and prints the one next step, so you never guess the stage.

## Rules nobody skips
1. **Human Gate #1 (plan)** and **Human Gate #2 (release)** are approved by the user, never by you.
   `council approve` always asks the user. Approvals are tied to a sha256: editing the plan or the code
   afterwards makes them STALE. At push time the guard fingerprints the commit being pushed, so commit exactly
   the reviewed working tree. `--dry-run` output never counts as evidence for Gate #2.
2. **Shipping after Gate #2 is autonomous** (`config/repos.json` "autonomy"): Claude Code commits, pushes the
   release branch, deploys to `deployment/{dev,mia,map-stag}` and opens the PR without asking, because the user
   approved that exact code at Gate #2. The guard still asks for AI-resolved merge conflicts, force push, PR merge,
   and refuses anything that does not match the approved code. Report every commit/push/deploy afterwards.
3. The author of the code never reviews it alone: `council review --author <you>` picks other models.
4. Deploy is one-way: release branch -> `deployment/{dev,mia,map-stag}`. Never the reverse. End on the release branch.

## Lanes (choose at `init`, by blast radius)
| Lane | When | Ceremony |
|---|---|---|
| `S` | one repo, no contract/schema/payroll/auth change | proposal + critique, 1 reviewer |
| `M` (default) | normal feature/bug | research + proposal + critique + synthesis, 2 reviewers |
| `L` | cross-repo contract, schema, payroll/tax, money, auth | M + architect rebuttal round |
| `H` (hotfix) | production incident | no research, short debate, 2 reviewers, gates kept |

## Stages
1. Start the task, one of:
   - From ClickUp: read the task with your ClickUp connector, save its name + description + ACs to a file, then
     `council init -t CU-<id> --request-file <file> --repos ... --lane M --branch <release-branch>`
     (or `--clickup <id|url>` when `CLICKUP_API_TOKEN` is set).
   - **No ClickUp task, the user just tells you what they want**: write their words to a file and run
     `council init --request-file <file> --repos ... --lane <S|M|L|H>` (task id `REQ-<date>-<slug>` is generated).
   - By hand: `council init -t <ID> --title "..." --repos ...`, then the user fills `00-brief.md`.
   With a request, the lead model drafts `00-brief.md`. **Show the draft to the user, apply their corrections,
   and stop**: the user confirms it (`council confirm-brief -t <ID>`; the guard asks them) before research.
2. `council research` (lead reads the repos read-only -> `01-research.md`). Use `council blast <Symbol>` for exact
   cross-repo references, then `blast-radius` and `cross-repo-contract`.
3. `council debate` -> `02-debate.md` + `03-plan.md`. Summarize the plan for the user and **stop at Gate #1**.
4. Implement exactly the plan with `tdd-characterization`, `unslop-refactor` and the repo's own skills.
5. `council verify` (non-mutating checks from `config/repos.json`, results appended to `04-impl-log.md`)
   plus browser QA for `hrforte-web-app` UI changes. NO-TESTS / NOT-RUN rows mean nothing proved the change:
   Gate #2 stays closed for sensitive changes (migration, auth, payroll...) until a test runs or you record
   `- <what> (<repo>): PASS | <how> | <result>` under "Manual Evidence" in `04-impl-log.md` (TODO, pending,
   FAIL do not count; per label only the newest line counts, so append a new line after re-testing); UI changes need a `- Browser QA: PASS | ...` line. A real verify that fails after
   Gate #2 withdraws the approval.
6. `council review --author <claude|codex|agy>` -> `05-review.md` + `findings.json`. Fix every CRITICAL,
   `council triage --id R1-2 --status fixed`, verify and review again (a CRITICAL marked fixed on unchanged
   code keeps Gate #2 closed; dismissing a CRITICAL needs `--note` with evidence). Round 2+ reviewers see the
   earlier findings, so triaged ones are not re-reported. Reviewers also report each acceptance criterion
   (`ac_coverage`); a review that skips an AC of the brief does not count, and one "missing" blocks Gate #2. Wrong lane or a repo was missing:
   `council update -t <ID> --lane L --add-repo <repo> --branch <repo>=<branch>` (raising the lane revokes the
   gates and asks for the bigger lane's research, debate and reviewers again). `council next` uses the same
   checks as `approve --gate release`, so trust what it says.
7. **Stop at Gate #2.** Show `04-impl-log.md`, `05-review.md`, `06-release.md`. After the user approves:
   commit -> push -> deploy (the repo's `deploy` skill) -> PR to `develop`, without further prompts.
   Text you write for `hrforte-web-app` (commit, PR, ClickUp, comments, `en-US.json`) uses no em/en dash.
8. Fill `07-retro.md` (lessons to promote into skills), then `council close`.

## Models, quota and measurement
- `council models`: who plays which role and the fallback chain. When a model hits its quota, the next profile in
  the chain takes over automatically and the exhausted one cools down (default 60 min). Critic and reviewers are
  never the architect/author and prefer another model family. `council models --reset` clears cooldowns.
- `council doctor --live`: one tiny prompt per model to see which ones answer right now; shows `agy usage`.
- `council metrics --days 30`: tasks, reviewer precision, model failures/quota, skill usage per tool, guard
  decisions, plus suggestions. Triage every finding so the precision numbers mean something.

## Working with the repos' own spec workflows
- `hrforte-web-app`: `feature-spec-to-code` (its resume file is `<features_dir>/<slug>/context.md`, decisions in
  `decisions.md`). If the feature has one, **that skill owns the phases and gates**.
- `hr-leave-module`: GitHub Spec Kit (`specs/NNN-<slug>/`, `/speckit-specify` -> `-plan` -> `-tasks` -> `-implement`)
  plus `hrf-review`. If a spec folder exists, Spec Kit owns spec/plan/tasks.
In both cases do not create a second council task for the same work. Use council only as an extra opinion:
`council debate` on the plan, or `council review` as an extra cross-model reviewer (it runs `hrf-review`'s
detector for hr-leave-module and gives its output to the reviewers).

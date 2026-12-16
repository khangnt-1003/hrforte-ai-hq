# AGENTS.md: working on `_ai-hq` itself

`_ai-hq` is the user's private orchestration repo for the HRForte company repos that sit next to it
(`../hr-leave-module`, `../hrf-back-dnc`, `../time-tracker-api`, `../hrforte-web-app`). Read `docs/ARCHITECTURE.md` first:
it has the flow diagram and the code map.

## Commands
```bash
python3 -m unittest discover -s tests      # must stay green; uses throw-away git repos, never real ones
python3 scripts/check_skills.py            # must report 0 errors after any skill edit
python3 scripts/sync_skills.py --check     # which checkout/worktree misses or has outdated skills (writes nothing)
./scripts/council.sh --dry-run <command>   # exercise the CLI without calling models or running checks
./scripts/council.sh models               # role chains / cooldowns; `doctor --live` pings real models
```

## Rules
- Python standard library only, 3.9+, must work on macOS and Windows. Shell/PowerShell files stay thin wrappers.
- `config/repos.json` is the single source of truth for repos and verify commands. Verify commands must never modify
  files (`--write`, `--fix` are forbidden there).
- `hooks/guard.py` enforces the user's autonomy policy (`config/repos.json` "autonomy"): routine commit/push/PR/deploy
  run, risky deploys (`hqlib.change_risk`), gates, migrations, force push, PR merge and destructive git ask; reverse
  deploys, protected pushes, ungated releases and secret reads are refused. Never loosen it beyond what the user
  decided. Add a test in `tests/test_guard.py` for every rule you add or change.
- Who ships: Claude Code (guard), agy when the user allows it in its session (`AGY_DENY` keeps protected pushes,
  force push, history rewrites, PR merge, gates out), Codex never (`HANDOFF_ONLY`). Keep those lists in
  `scripts/install_guards.py` in step with the guard.
- Model calls go through `scripts/models.py` (profiles, role chains, quota fallback). Never call a CLI directly.
- Skills: frontmatter `name` = folder name; `description` says what it does and **when to use it** ("Use when ...");
  facts must match the real repos (run `check_skills.py`). Prefer the company repo's own skill when it covers the topic.
- Do not write machine-specific paths (`e:\...`, `/Users/...`) into skills: use `../<repo>` or `../_ai-hq`.
- `tasks/` holds company data and is git-ignored: never commit it, never paste it into public places.
- This repo: commit is routine; a push to its `main` asks the user (protected branch of a non-company repo).

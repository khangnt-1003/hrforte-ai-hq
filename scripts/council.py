#!/usr/bin/env python3
"""HRForte multi-model AI Council: one cross-platform CLI (macOS, Linux, Windows).

Flow (see docs/ARCHITECTURE.md for the diagram):

  init -> [fill 00-brief.md] -> research -> debate -> approve --gate plan (HUMAN)
       -> implement -> verify -> review -> triage/fix -> approve --gate release (HUMAN)
       -> commit / push / deploy / PR (autonomous after Gate #2, see config/repos.json "autonomy") -> retro -> close

Models only ever get READ-ONLY access to the repos here. Nothing in this script commits,
pushes, merges or deploys. Approving a gate is a human action (the guard hook asks you).
Dry runs (--dry-run) never count as evidence for a gate.

Run `council.py <command> -h` for options. `council.py next --task-id X` tells you what to do.
"""
from __future__ import annotations

import argparse
import difflib
import unicodedata
import urllib.error
import urllib.request
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402
import models  # noqa: E402

# Lanes: how much ceremony a task gets. Pick by blast radius, not by gut feeling.
LANES = {
    "S": {"desc": "Small: one repo, no contract/schema/payroll change",
          "research": False, "steps": ["proposal", "critique"], "synthesis": None, "reviewers": 1},
    "M": {"desc": "Medium: default; one or two repos, normal risk",
          "research": True, "steps": ["proposal", "critique"], "synthesis": "lead", "reviewers": 2},
    "L": {"desc": "Large: cross-repo contract, schema, payroll/tax, money or auth",
          "research": True, "steps": ["proposal", "critique", "rebuttal"], "synthesis": "lead", "reviewers": 2},
    "H": {"desc": "Hotfix: production incident; short debate, review never skipped",
          "research": False, "steps": ["proposal", "critique"], "synthesis": "architect", "reviewers": 2},
}
SEVERITIES = hq.SEVERITIES
LANE_RANK = {"S": 0, "M": 1, "H": 1, "L": 2}


def plan_hash(t: hq.Task) -> str:
    return t.plan_hash()


def review_is_stale(t: hq.Task, rv: dict) -> bool:
    return bool(rv.get("plan")) and rv["plan"] != plan_hash(t)


def required_reviewers(t: hq.Task) -> int:
    """What the task's CURRENT lane needs (a lane upgrade must not reuse a smaller review)."""
    rv = t.meta.get("review") or {}
    return max(int(rv.get("required", 1)), LANES.get(t.meta.get("lane", "M"), LANES["M"])["reviewers"])
DRY_RUN = False


class CouncilError(Exception):
    pass


ERRORS = (CouncilError, hq.GitError, hq.TaskBusy, models.NoModelAvailable, models.ModelError)


# =========================================================================== prompt building

def native_skills(repo: Path) -> list[str]:
    """Skills the company repo itself ships (git-tracked)."""
    out = hq.git(repo, "ls-files", ".agents/skills")
    return sorted({line.split("/")[2] for line in out.splitlines() if line.count("/") >= 3})


def installed_skills(repo: Path) -> dict[str, str]:
    """name -> description of every skill in the checkout (the repo's own + synced _ai-hq shared/overlay ones)."""
    out: dict[str, str] = {}
    for f in sorted((repo / ".agents" / "skills").glob("*/SKILL.md")):
        m = re.search(r"^description:\s*(.+)$", hq.read(f), re.M)
        out[f.parent.name] = (m.group(1).strip().strip('"') if m else "")
    return out


WORD = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
STOP = {"when", "with", "this", "that", "from", "into", "use", "used", "using", "before", "after", "change", "changes",
        "code", "file", "files", "repo", "task", "should", "must", "never", "only", "each", "every", "also", "their",
        "fix", "bug", "add", "the", "and", "for", "not", "you", "are", "all", "any", "new", "get", "set", "its"}
# Short domain terms that are meaningful despite their length (other words need 4+ letters).
ACRONYMS = {"gps", "utc", "ot", "hr", "cpf", "epf", "api", "jwt", "sso", "pdf", "sql", "ui", "ux", "qa", "tz", "pg",
            "ef", "dto", "orm", "csv", "otp", "sla", "kpi", "pto", "iam", "acl", "id", "dst", "cron", "sqs", "sns", "s3"}
# Vietnamese requests -> the English words skills are described with.
VI_ALIASES = {
    "chấm công": "attendance clock time-tracking timesheet", "tăng ca": "overtime ot", "nghỉ phép": "leave",
    "ngày phép": "leave balance", "số dư phép": "leave balance", "bảng lương": "payroll payslip",
    "phiếu lương": "payslip payroll", "tính lương": "payroll", "lương": "payroll salary", "làm tròn": "rounding precision",
    "phân quyền": "rbac authorization permission ownership", "quyền": "permission rbac", "ca qua đêm": "overnight shift",
    "ca làm": "shift schedule", "lịch làm": "schedule shift", "đồng bộ": "sync consistency", "định vị": "gps location",
    "vị trí": "gps location", "múi giờ": "timezone utc", "phê duyệt": "approval workflow", "duyệt": "approval",
    "thông báo": "notification", "hàng đợi": "queue", "báo cáo": "report", "thuế": "tax statutory",
    "bảo hiểm": "insurance statutory", "đăng nhập": "login auth", "giao diện": "ui frontend", "kiểm thử": "test",
    "tái cấu trúc": "refactor", "hợp đồng api": "api contract", "nhân viên": "employee",
}


def route_words(text: str) -> set[str]:
    low = text.lower()
    low += " " + " ".join(v for k, v in VI_ALIASES.items() if k in low)
    out = set()
    for w in WORD.findall(low):
        for part in {w, *w.split("-")}:
            if part not in STOP and (len(part) >= 4 or part in ACRONYMS):
                out.add(part)
    return out


def route_skills(skills: dict[str, str], text: str, limit: int = 6) -> list[str]:
    """Skill router: the skills whose name/description share the most words with the task text
    (domain acronyms like GPS/UTC/OT and Vietnamese terms like "chấm công" included)."""
    words = route_words(text)
    scored = []
    for name, desc in skills.items():
        vocab = route_words(f"{name} {desc}")
        score = len(words & vocab) + 3 * sum(part in words for part in name.split("-"))
        if score:
            scored.append((-score, name))
    if not scored:
        return []
    floor = max(2, -min(scored)[0] * 0.4)  # drop one-common-word matches that trail a clear winner
    return [n for sc, n in sorted(scored) if -sc >= floor][:limit]


def access_block(task: hq.Task) -> str:
    lines = ["=== CODE ACCESS (READ-ONLY) ===",
             "You can and MUST read these repositories directly. Read the real code and trace the flow "
             "before claiming anything; do not rely only on the documents pasted below."]
    for name in task.repos:
        p = task.repo_dir(name)
        if not p.is_dir():
            lines.append(f"- {name}: MISSING at {p}")
            continue
        skills = installed_skills(p)
        head = hq.git(p, "log", "-1", "--format=%h %s")[:100]
        dirty = len(hq.git(p, "status", "--porcelain").splitlines())
        lines.append(f"- {name}: {p} (branch {hq.current_branch(p) or '?'}, HEAD {head or '?'}, "
                     f"{dirty} uncommitted file(s); no need to run git status/branch/log to learn this)")
        picked = route_skills(skills, f"{task.meta.get('title', '')}\n{hq.read(task.path('00-brief.md'))}")
        for n in picked:
            lines.append(f"    - most relevant skill `{n}`: {skills[n][:180]} (read .agents/skills/{n}/SKILL.md)")
        rest = [n for n in skills if n not in picked]
        if rest:
            lines.append(f"    - other skills in this repo: {', '.join(rest)}")
    lines += [
        f"- Task blackboard (read-only for you): {task.dir}",
        "",
        "Before proposing or reviewing anything, read each repo's AGENTS.md (and CLAUDE.md if present): "
        "they hold the repo's mandatory invariants (e.g. API backward compatibility, repository ownership).",
        "How to understand a flow: entrypoint (controller / queue consumer / cron / UI page) -> service -> "
        "repository or query -> side effects (DB tables, cache keys, queues, webhooks, other repos). "
        "Cite `file:line` for every claim. If a repo ships a native skill for the topic (e.g. project-context, "
        "hrf-review, cross-db-typeorm-migration), read its SKILL.md and apply it.",
        "Prefer your built-in file search / read tools. Shell access is read-only and limited to git read "
        "commands (`git log`, `git -C <repo path> status`, ...), rg/grep/find/ls and simple text filters (head, tail, "
        "sort, cut, sed -n, wc); other commands, `cd`, and any output redirection such as `2>/dev/null` or `> file`, "
        "are refused and end your run with no answer.",
        "Hard limits: never open .env / .env.* / *.pem / key files; never edit files, commit, push, merge, "
        "run migrations or call external services.",
    ]
    return "\n".join(lines)


def section(title: str, body: str) -> str:
    return f"\n\n=== {title} ===\n{body.strip() or '(empty)'}\n"


def role(name: str) -> str:
    return hq.read(hq.ROLES_DIR / name)


ASSIGNMENTS = {
    "intake": """=== YOUR ASSIGNMENT: DRAFT THE TASK BRIEF (00-brief.md) FROM A RAW REQUEST ===
The human gave the RAW REQUEST above (typed in chat or copied from ClickUp). Rewrite the TASK BRIEF template above
into a filled brief. Keep the template's header bullets and every heading, in the same order.
- Problem Statement: 1-3 sentences, faithful to the request.
- Acceptance Criteria: testable checkboxes, only what the request says or clearly implies.
- Non-Goals: what this task will NOT touch.
- Constraints & Risks: answer each Yes/No from the code you read, with `file:line` evidence.
- End with `## Open questions for the requester` (or "None"). Put every guess there, never in the ACs.
Do not invent requirements. Reply with the complete Markdown brief only, no preamble.""",
    "research": """=== YOUR ASSIGNMENT: STAGE 1 - MULTI-REPO RESEARCH & BLAST RADIUS ===
Read the attached repositories and write 01-research.md (Markdown, no preamble):
1. Flow trace per repo: entrypoints, services, queries, queues, consumers, UI calls. Exact `file:line`.
2. Blast radius table (max 15 rows): Target | Callers/Consumers (file:line) | Failure mode if broken | Proof (test/command).
3. Cross-repo contracts: producer -> consumer shapes (API/DTO/enum/queue/webhook/shared table), PG + MSSQL notes.
4. Existing tests that cover this code, and the exact commands to run them.
5. Unknowns you could not resolve from code.""",
    "proposal": """=== YOUR ASSIGNMENT: ROUND 1 - ARCHITECT PROPOSAL ===
First check 01-research.md against the code and list any corrections. Then give:
1. ONE concrete recommendation and why it beats the alternatives (1-2 lines each).
2. Exact changes per repo: files, functions, data/schema/contract shapes, migrations (PG + MSSQL, down()).
3. Multi-tenant (companyId/CompanyID, RBAC) and rolling-deploy safety.
4. Test plan: failing or characterization tests to write first (exact spec/test project paths).
5. Assumptions you could not verify.""",
    "critique": """=== YOUR ASSIGNMENT: ROUND 1 - ADVERSARIAL CRITIQUE ===
Attack the proposal with evidence from the code (cite file:line). Do not agree politely, do not invent nits.
1. CRITICAL risks: tenant leaks, PG vs MSSQL traps, races/idempotency, payroll/UTC math, contract breaks.
2. WARNINGS and edge cases the proposal misses.
3. What can be cut or simplified.
4. Last line exactly: `VERDICT: PROCEED_WITH_FIXES` or `VERDICT: REDESIGN`.""",
    "rebuttal": """=== YOUR ASSIGNMENT: ROUND 2 - ARCHITECT REBUTTAL ===
For every critique point: ACCEPT (with the exact plan change) or REJECT (with code evidence, file:line).
Then give the revised proposal in full. Max length: what is needed, no filler.""",
    "synthesis": """=== YOUR ASSIGNMENT: FINAL PLAN (03-plan.md) FOR HUMAN GATE #1 ===
Merge the debate into ONE dependency-ordered plan. Use exactly these sections:
## Decision (2-4 lines)
## Accepted critiques -> plan changes
## Rejected critiques (evidence)
## Execution order (schema/contract first, backward compatible)
## Per-repo checklist (only affected repos: exact file + change, tests to add, verify commands)
## Rollback plan (migration down() on PG + MSSQL, revert steps)
## Open questions for the human (or "None")""",
}


def build_prompt(task: hq.Task, step: str, role_file: str, extra: dict[str, str]) -> str:
    parts = [role(role_file), section("TASK BRIEF (00-brief.md)", hq.read(task.path("00-brief.md")))]
    for title, body in extra.items():
        parts.append(section(title, body))
    parts.append("\n\n" + access_block(task))
    parts.append("\n\n" + ASSIGNMENTS[step])
    return "".join(parts)


# =========================================================================== helpers

def timeout() -> int:
    return int(hq.load_config().get("model_timeout_sec", 1800))


def need_task(task_id: str) -> hq.Task:
    t = hq.Task(task_id)
    if t.corrupt:
        raise CouncilError(f"{t.meta_file} is not valid JSON. Fix or restore it before continuing.")
    if not t.exists:
        raise CouncilError(f"Task '{task_id}' not found. Run: council init --task-id {task_id} ...")
    return t


def require_brief(task: hq.Task) -> None:
    if task.is_template("00-brief.md"):
        raise CouncilError(f"Fill {task.path('00-brief.md')} first (it is still the empty template).")
    if task.meta.get("brief", {}).get("status") == "draft":
        raise CouncilError(f"00-brief.md was drafted by AI. Read and edit {task.path('00-brief.md')}, then confirm it: "
                           f"`council confirm-brief --task-id {task.id}`.")


def slug(text: str, limit: int = 40) -> str:
    """'Sửa làm tròn OT' -> 'sua-lam-tron-ot' (ASCII, for task ids and file names)."""
    text = text.replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].rstrip("-") or "task"


def fetch_clickup(ref: str) -> dict:
    """Read a ClickUp task with the REST API. Token from CLICKUP_API_TOKEN (never stored, never logged)."""
    m = re.search(r"/t/(?:\d+/)?([A-Za-z0-9_-]+)", ref)
    task_id = m.group(1) if m else re.sub(r"^CU-", "", ref.strip(), flags=re.I)
    token = os.environ.get("CLICKUP_API_TOKEN")
    if not token:
        raise CouncilError("Set CLICKUP_API_TOKEN (ClickUp > Settings > Apps > API token) to read ClickUp from the CLI, "
                           "or ask Claude Code to read the task with its ClickUp connector and pass the text with "
                           "`council init --request-file <file>`.")
    url = f"https://api.clickup.com/api/v2/task/{task_id}?include_markdown_description=true"
    team = os.environ.get("CLICKUP_TEAM_ID")
    if "-" in task_id and team:  # custom task ids like HRF-123
        url += f"&custom_task_ids=true&team_id={team}"
    req = urllib.request.Request(url, headers={"Authorization": token, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise CouncilError(f"ClickUp returned HTTP {e.code} for task '{task_id}'.")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise CouncilError(f"Could not read ClickUp task '{task_id}': {e}")
    return {"id": data.get("id", task_id), "name": data.get("name", ""), "url": data.get("url", ""),
            "status": (data.get("status") or {}).get("status", ""),
            "description": data.get("markdown_description") or data.get("description") or ""}


def parse_branches(spec: str | None, repos: list[str]) -> dict[str, str]:
    """`feat/x` (same in every repo) or `hr-leave-module=feat/a,hrforte-web-app=feat/b`."""
    if not spec:
        return {}
    if "=" not in spec:
        return {r: spec for r in repos}
    out = {}
    for part in spec.split(","):
        repo, _, branch = part.partition("=")
        repo, branch = repo.strip(), branch.strip()
        if repo not in repos or not branch:
            raise CouncilError(f"--branch: '{part}' must be <repo>=<branch> with a repo of this task ({', '.join(repos)}).")
        out[repo] = branch
    return out


def normalize_author(author: str) -> str:
    return "agy" if author in ("antigravity", "agy") else author


def header(task: hq.Task, title: str, extra: str = "") -> str:
    return (f"# {title} ({task.id})\n\n- **Generated:** {hq.now()} by `council`\n"
            f"- **Lane:** {task.meta.get('lane')} - {LANES[task.meta.get('lane', 'M')]['desc']}\n{extra}\n---\n\n")


def task_checkout(t: hq.Task, repo: str) -> Path:
    """The checkout for this task's repo, refusing a wrong branch or a deployment branch."""
    rp = t.repo_dir(repo)
    if not rp.is_dir():
        raise CouncilError(f"{repo}: checkout not found at {rp}")
    cur = hq.current_branch(rp)
    want = t.meta.get("branches", {}).get(repo)
    if cur.startswith(hq.load_config()["deployment_branch_prefix"]):
        raise CouncilError(f"{repo} ({rp}) is on {cur}. Check out the release branch first.")
    if want and cur != want:
        raise CouncilError(f"{repo}: the task's branch is '{want}' but {rp} is on '{cur}' and no worktree is on "
                           f"'{want}'. Check it out (or create it with `council worktree`).")
    if not want and cur:
        t.meta.setdefault("branches", {})[repo] = cur
    return rp


def current_fingerprints(t: hq.Task) -> dict[str, str]:
    return {r: hq.code_fingerprint(task_checkout(t, r), t.base) for r in t.repos}


# =========================================================================== commands

def cmd_init(a) -> None:
    lane = a.lane or ("H" if a.mode == "hotfix" else "M")
    repos = [r.strip() for r in a.repos.split(",") if r.strip()]
    cfg = hq.load_config()
    unknown = [r for r in repos if r not in cfg["repos"]]
    if unknown:
        raise CouncilError(f"Unknown repos {unknown}. Known: {', '.join(cfg['repos'])} (config/repos.json)")

    # Where does the request come from? ClickUp, a file, the command line, or nothing (fill the brief by hand).
    request, source, clickup = "", "", None
    if a.clickup:
        clickup = fetch_clickup(a.clickup)
        request = f"# {clickup['name']}\n\nClickUp: {clickup['url']} (status: {clickup['status']})\n\n{clickup['description']}"
        source = f"ClickUp {clickup['url'] or clickup['id']}"
    elif a.request_file:
        request, source = Path(a.request_file).read_text(encoding="utf-8"), f"file {a.request_file}"
    elif a.request:
        request, source = a.request, "command line / chat"
    title = a.title or (clickup and clickup["name"]) or (request.strip().splitlines()[0].lstrip("# ")[:80] if request else "")
    title = title or "Untitled task"
    task_id = a.task_id or (f"CU-{clickup['id']}" if clickup else None) or \
        f"REQ-{hq.stamp()[:8]}-{slug(title)}"
    if not re.fullmatch(r"[A-Za-z0-9._-]+", task_id):
        raise CouncilError("Task id may only contain letters, digits, '.', '_' and '-'.")

    t = hq.Task(task_id)
    if t.corrupt:
        raise CouncilError(f"{t.meta_file} is not valid JSON.")
    t.dir.mkdir(parents=True, exist_ok=True)
    if not t.exists:
        t.meta = {"taskId": task_id, "title": title, "mode": a.mode, "lane": lane, "repos": repos,
                  "baseBranch": a.base, "createdAt": hq.now(), "branches": {}, "gates": {}, "templates": {}}
        t.meta["branches"] = parse_branches(a.branch, repos)
        if lane == "S" and len(repos) > 1:
            print("WARNING: lane S is for one repo; a multi-repo change should be lane M or higher.")
    subst = {"{{TASK_ID}}": task_id, "{{TITLE}}": title, "{{MODE}}": a.mode, "{{LANE}}": lane,
             "{{REPOS}}": ", ".join(repos), "{{DATE}}": hq.now(), "{{BASE}}": a.base,
             "{{BRANCH}}": a.branch or "<RELEASE_BRANCH>",
             "_(paste link)_": (clickup or {}).get("url") or "_(paste link, or none: direct request)_"}
    for tpl in sorted(hq.TEMPLATES_DIR.glob("*.md")):
        dest = t.path(tpl.name)
        if dest.exists():
            continue
        text = tpl.read_text(encoding="utf-8")
        for k, v in subst.items():
            text = text.replace(k, v)
        hq.write(dest, text)
        t.meta.setdefault("templates", {})[tpl.name] = hq.sha256_file(dest)
        t.remember_generated(tpl.name)
    t.log("init", lane=lane, repos=repos, source=source or "manual")
    t.save()
    print(f"Task ready: {t.dir}\nLane {lane}: {LANES[lane]['desc']}")

    if not request:
        print(f"Next: fill 00-brief.md, then `council next --task-id {task_id}`")
        return
    if not t.is_template("00-brief.md"):
        print("00-brief.md already has content: the request is saved in 00-request.md, the brief is not touched.")
        hq.write(t.path("00-request.md"), f"# Raw request ({source})\n\n{request}\n")
        return
    hq.write(t.path("00-request.md"), f"# Raw request ({source}, {hq.now()})\n\n{request}\n")
    draft_brief(t, request)


def draft_brief(t: hq.Task, request: str) -> None:
    """The lead model turns the raw request into 00-brief.md. The human must confirm it before research."""
    prompt = build_prompt(t, "intake", "lead-antigravity.md", {"RAW REQUEST (00-request.md)": request})
    template = hq.read(t.path("00-brief.md"))
    head = template.split("## Problem Statement")[0]  # Task ID, ClickUp link, repos, branch: our data, not the model's
    try:
        model, body, _notes = models.run_role("lead", prompt, t, "intake", timeout())
    except models.NoModelAvailable as e:  # no model: keep the request verbatim, the human structures it
        print(f"WARNING: {e}", file=sys.stderr)
        model, body = "none", hq.read(t.path("00-brief.md")) + f"\n\n## Raw request (not yet structured)\n\n{request}\n"
    if model != "none":
        m = re.search(r"^## ", body, re.M)
        body = head.rstrip() + "\n\n" + (body[m.start():] if m else "## Problem Statement\n" + body)
    banner = (f"> **DRAFT** written by `{model}` from 00-request.md. Check every line, fix it, then run "
              f"`council confirm-brief --task-id {t.id}`.\n\n")
    t.safe_write("00-brief.md", banner + body.strip() + "\n", force=True)
    t.meta["brief"] = {"status": "draft", "by": model, "at": hq.now(), "simulated": DRY_RUN}
    t.log("intake", model=model, simulated=DRY_RUN)
    t.save()
    print(f"Brief drafted by {model}: {t.path('00-brief.md')}")
    print(f">>> Read it, edit it, then: council confirm-brief --task-id {t.id}")


def cmd_confirm_brief(a) -> None:
    t = need_task(a.task_id)
    if t.is_template("00-brief.md"):
        raise CouncilError("00-brief.md is still the empty template.")
    print(f"Brief of {t.id}: {t.path('00-brief.md')}")
    via = confirm("You confirm this brief is what you want built.", a.yes)
    text = hq.read(t.path("00-brief.md"))
    text = re.sub(r"\A> \*\*DRAFT\*\*[^\n]*\n\n?", "", text)
    hq.write(t.path("00-brief.md"), text)
    t.meta.setdefault("brief", {}).update({"status": "confirmed", "confirmed_at": hq.now(), "via": via,
                                          "sha": hq.sha256_file(t.path("00-brief.md"))})
    t.log("confirm-brief", via=via)
    t.save()
    print(f"Brief confirmed. Next: `council next --task-id {t.id}`")


def cmd_research(a) -> None:
    t = need_task(a.task_id)
    require_brief(t)
    lane = LANES[t.meta["lane"]]
    if not lane["research"] and not a.force:
        print(f"Lane {t.meta['lane']} skips automated research. Use --force to run it anyway.")
        return
    prompt = build_prompt(t, "research", "lead-antigravity.md", {})
    lead, out, _notes = models.run_role("lead", prompt, t, "research", timeout())
    target = t.safe_write("01-research.md", header(t, "01 - Multi-Repo Research & Blast Radius",
                                                   f"- **Author:** {lead} (read-only repo access)\n") + out)
    t.log("research", model=lead, file=target.name, simulated=DRY_RUN)
    t.save()
    print(f"Research written to {target}")
    if target.name != "01-research.md":
        print("01-research.md has your edits, so the new version went to the .new.md file. Merge by hand.")


def cmd_debate(a) -> None:
    t = need_task(a.task_id)
    require_brief(t)
    lane = LANES[t.meta["lane"]]
    if lane["research"] and t.is_template("01-research.md"):
        raise CouncilError("01-research.md is empty. Run `council research` (or fill it) first.")

    docs = {} if t.is_template("01-research.md") else \
        {"MULTI-REPO RESEARCH (01-research.md)": hq.read(t.path("01-research.md"))}
    outputs: dict[str, str] = {}
    who: dict[str, str] = {}
    notes: list[str] = []

    def step(key, role_name, assignment, role_file, tag, **kw):
        name, text, n = models.run_role(role_name, build_prompt(t, assignment, role_file, docs), t, tag, timeout(), **kw)
        outputs[key], who[key] = text, name
        notes.extend(f"{key}: {x}" for x in n)

    step("proposal", "architect", "proposal", "architect-claude.md", "round1-proposal")
    docs["ARCHITECT PROPOSAL (ROUND 1)"] = outputs["proposal"]
    # The critic must be someone else than the architect, preferably another model family.
    step("critique", "critic", "critique", "critic-codex.md", "round1-critique",
         avoid={who["proposal"]}, avoid_families={models.family(who["proposal"])})
    docs["ADVERSARIAL CRITIQUE (ROUND 1)"] = outputs["critique"]

    redesign = "VERDICT: REDESIGN" in outputs["critique"].upper()
    if "rebuttal" in lane["steps"] or redesign:
        step("rebuttal", "architect", "rebuttal", "architect-claude.md", "round2-rebuttal",
             prefer=who["proposal"], avoid={who["critique"]})
        docs["ARCHITECT REBUTTAL & REVISED PROPOSAL (ROUND 2)"] = outputs["rebuttal"]

    synth_role = lane["synthesis"]
    if synth_role:
        role_file = "lead-antigravity.md" if synth_role == "lead" else "architect-claude.md"
        step("synthesis", synth_role, "synthesis", role_file, "plan-synthesis")
        synth_model, plan_body = who["synthesis"], outputs.pop("synthesis")
    else:  # Lane S: the proposal is the plan; the critique is a checklist to address.
        synth_model = who["proposal"]
        plan_body = (f"## Plan (architect proposal)\n\n{outputs.get('rebuttal') or outputs['proposal']}\n\n"
                     f"## Critique to address during implementation\n\n{outputs['critique']}\n")

    debate = header(t, "02 - AI Council Debate")
    if notes:
        debate += "**Model fallbacks:** " + "; ".join(notes) + "\n\n"
    debate += f"## Round 1 - Architect proposal ({who['proposal']})\n\n{outputs['proposal']}\n\n---\n\n"
    debate += f"## Round 1 - Adversarial critique ({who['critique']})\n\n{outputs['critique']}\n\n---\n\n"
    if "rebuttal" in outputs:
        debate += f"## Round 2 - Architect rebuttal ({who['rebuttal']})\n\n{outputs['rebuttal']}\n"
    t.safe_write("02-debate.md", debate, force=True)

    plan = header(t, "03 - Implementation Plan",
                  f"- **Synthesized by:** {synth_model}\n"
                  f"- **Human Gate #1:** check with `council status`; approve with "
                  f"`council approve --task-id {t.id} --gate plan` (human only)\n") + plan_body
    target = t.safe_write("03-plan.md", plan)
    t.meta.pop("redo_debate", None)
    t.log("debate", steps=list(outputs), models=who, fallbacks=notes, redesign=redesign, plan_file=target.name,
          simulated=DRY_RUN)
    t.save()
    print(f"Debate: {t.path('02-debate.md')}\nPlan:   {target}")
    if target.name != "03-plan.md":
        print("03-plan.md is approved or edited by you, so the new plan went to 03-plan.new.md.")
    print(">>> HUMAN GATE #1: read the plan, then approve it yourself.")


# --------------------------------------------------------------------------- review & findings

def latest_impl_log(text: str) -> str:
    """04-impl-log.md without older verification runs (only the newest table is evidence)."""
    marker = "\n### Verification run "
    if marker not in text:
        return text
    head, *runs = text.split(marker)
    real = [r for r in runs if "--dry-run" not in r.split("\n", 1)[0]]
    keep = real[-1] if real else runs[-1]
    return head + marker + keep + f"\n\n({len(runs) - 1} other verification run(s) omitted: older or dry runs)"


def previous_findings(t: hq.Task) -> str:
    rows = [f"- {f.get('id')} [{f.get('severity')}/{f.get('status')}] {f.get('repo', '')}/{f.get('file', '')}:"
            f"{f.get('line', '')} {f.get('title', '')}{' | note: ' + f['note'] if f.get('note') else ''}"
            for f in t.findings()]
    return "\n".join(rows)


def run_detector(t: hq.Task, repo: str, rp: Path, out_dir: Path) -> str:
    """Run the repo's own review detector (config: review_detector), read-only, once per round."""
    cmd = hq.load_config()["repos"].get(repo, {}).get("review_detector")
    if not cmd or DRY_RUN:
        return ""
    argv = expand(cmd.replace("{base}", hq.resolve_base(rp, t.base) or t.base))
    script = next((a for a in argv if a.endswith((".mjs", ".js", ".py"))), None)
    if script and not (rp / script).exists():
        return ""
    rc, out = run_check(argv, rp, 180)
    hq.write(out_dir / f"{repo}-detector.txt", f"$ {' '.join(argv)}\nexit={rc}\n\n{out}")
    return out.strip()[:12000] if rc == 0 else ""


def review_prompt(t: hq.Task, author: str, reviewer: str, patches: dict[str, tuple[Path, str]],
                  detectors: dict[str, str] | None = None) -> str:
    parts = [role("critic-codex.md"),
             section("TASK BRIEF: acceptance criteria and non-goals (00-brief.md)", hq.read(t.path("00-brief.md"))),
             section("APPROVED PLAN (03-plan.md)", hq.read(t.path("03-plan.md"))),
             section("IMPLEMENTATION LOG + LATEST VERIFY (04-impl-log.md)", latest_impl_log(hq.read(t.path("04-impl-log.md"))))]
    prev = previous_findings(t)
    if prev:
        parts.append(section("FINDINGS FROM EARLIER ROUNDS (check each fix; do not re-report a finding that is "
                             "false_positive/wontfix unless the code around it changed; re-report a 'fixed' one only "
                             "if it is NOT really fixed)", prev))
    for repo, out in (detectors or {}).items():
        if out:
            parts.append(section(f"{repo}: REPO REVIEW DETECTOR OUTPUT (criteria and files that apply; read them)", out))
    diff_lines = []
    for repo, (patch, stat) in patches.items():
        diff_lines.append(f"### {repo}\nFull patch file (read ALL of it): {patch}\n```\n{stat}\n```")
    parts.append(section("CHANGES UNDER REVIEW (fork point -> working tree, uncommitted included; "
                         "secret files are withheld)", "\n".join(diff_lines)))
    parts.append("\n\n" + access_block(t))
    acs = acceptance_criteria(t)
    ac_list = f" ({', '.join(acs)})" if acs else ""
    parts.append(f"""

=== YOUR ASSIGNMENT: INDEPENDENT ADVERSARIAL REVIEW ===
Code author: {author}. You are {reviewer}, an independent reviewer. Read every patch file fully, then open the
surrounding code to check callers and consumers. If a repo ships `hrf-review`, apply its checklists.
Check: plan completeness, tenant isolation/RBAC/IDOR, PG + MSSQL, migrations down(), concurrency/idempotency,
UTC/payroll math, cross-repo contracts, error handling, tests that really cover the change, diff hygiene.
Report only real defects with a concrete failure scenario. If something is solid, say what you checked.
For EVERY acceptance criterion in 00-brief.md{ac_list}, say whether the change implements it AND a test or recorded
evidence proves it (ac_coverage, status covered|partial|missing). A review without one entry per AC does not count.
"missing" blocks the release gate, so use it only when it is really not done.

Write a short Markdown review, then END with exactly one fenced JSON block:
```json
{{"verdict": "APPROVED or CHANGES_REQUESTED",
  "checked": ["what you verified, short"],
  "ac_coverage": [{{"ac": "AC1", "status": "covered|partial|missing", "evidence": "file:line / test name"}}],
  "findings": [{{"severity": "CRITICAL|WARNING|INFO", "repo": "<repo>", "file": "<path>", "line": 0,
                "title": "<one line>", "scenario": "<inputs/state -> wrong result>", "fix": "<minimal fix>"}}]}}
```""")
    return "".join(parts)


AC_LINE = re.compile(r"^[ \t]*[-*][ \t]*(?:\[[ xX]\][ \t]*)?\**(AC[- ]?\d+)\**[ \t]*[:.)-][ \t]*(\S.*)$", re.M | re.I)
AC_STATUSES = ("covered", "partial", "missing")


def ac_key(ac) -> str:
    return re.sub(r"[-\s]", "", str(ac)).upper()


def acceptance_criteria(t: hq.Task) -> list[str]:
    """Filled AC ids of 00-brief.md ("- [ ] AC1: ..." with text after the colon), in order."""
    return list(dict.fromkeys(ac_key(m.group(1)) for m in AC_LINE.finditer(hq.read(t.path("00-brief.md")))
                              if m.group(2).strip() not in ("", "_", "...")))


def valid_review(data: dict | None) -> bool:
    return isinstance(data, dict) and data.get("verdict") in ("APPROVED", "CHANGES_REQUESTED") \
        and isinstance(data.get("findings", []), list)


def coverage_gaps(data: dict, acs: list[str]) -> list[str]:
    """ACs of the brief the reviewer did not report with a valid status (empty = complete)."""
    seen = {ac_key(x.get("ac")): str(x.get("status", "")).lower() for x in data.get("ac_coverage") or []
            if isinstance(x, dict)}
    return [ac for ac in acs if seen.get(ac) not in AC_STATUSES]


def same_finding(g: dict, f: dict) -> bool:
    same_place = g.get("repo") == f.get("repo") and g.get("file") == f.get("file") and \
        abs(int(g.get("line") or 0) - int(f.get("line") or 0)) <= 3
    return same_place and difflib.SequenceMatcher(None, str(g.get("title", "")).lower(),
                                                  str(f.get("title", "")).lower()).ratio() > 0.55


def merge_findings(existing: list[dict], new: list[dict], round_no: int,
                   code: dict[str, str] | None = None) -> list[dict]:
    """Add this round's findings, merging duplicates: within the round (several reviewers) and across rounds
    (a finding already triaged false_positive/wontfix is not re-opened; a 'fixed' one that is reported again
    is re-opened: the fix did not work). Each finding remembers the code fingerprint it was found on."""
    existing = list(existing)
    this_round: list[dict] = []
    for f in new:
        sev = str(f.get("severity", "INFO")).upper()
        f["severity"] = sev if sev in SEVERITIES else "INFO"
        try:
            f["line"] = int(f.get("line") or 0)
        except (TypeError, ValueError):
            f["line"] = 0
        old = next((g for g in existing if same_finding(g, f)), None)
        if old is not None:
            old["reporters"] = sorted(set(old.get("reporters", [])) | set(f["reporters"]))
            old["last_round"] = round_no
            was = old.get("severity") if old.get("severity") in SEVERITIES else "INFO"
            if SEVERITIES.index(f["severity"]) < SEVERITIES.index(was):  # keep the highest severity seen
                old["severity"] = f["severity"]
                old["raised_round"] = round_no
                # "fixed" is judged against the code where the higher severity was found, not the first sighting
                old["code"] = (code or {}).get(str(f.get("repo")), old.get("code", ""))
                note = f"severity raised {was} -> {f['severity']} in round {round_no}"
                if old.get("status") in ("false_positive", "wontfix"):  # the earlier decision was about less
                    note += f"; was triaged {old['status']} at {was}, reopened for a new decision"
                    old["status"] = "open"
                old["note"] = (old.get("note", "") + " | " + note).strip(" |")
            if old.get("status") == "fixed":
                old.update({"status": "open", "round": round_no, "code": (code or {}).get(str(f.get("repo")), ""),
                            "note": (old.get("note", "") + f" | re-reported in round {round_no}: fix not effective").strip(" |")})
            continue
        dup = next((g for g in this_round if same_finding(g, f)), None)
        if dup:
            dup["reporters"] = sorted(set(dup["reporters"] + f["reporters"]))
            if SEVERITIES.index(f["severity"]) < SEVERITIES.index(dup["severity"]):
                dup["severity"] = f["severity"]
            continue
        f.update({"id": f"R{round_no}-{len(this_round) + 1}", "round": round_no, "status": "open", "note": "",
                  "code": (code or {}).get(str(f.get("repo")), "")})
        this_round.append(f)
    return existing + this_round


def next_review_round(t: hq.Task) -> int:
    """Round numbers (and so finding ids R<n>-<k>) are never reused, even after a superseded review."""
    used = [int((t.meta.get(k) or {}).get("round", 0) or 0) for k in ("review", "review_superseded")]
    used += [int(f.get(k) or 0) for f in t.findings() for k in ("round", "last_round") if str(f.get(k) or 0).isdigit()]
    used += [int(d.name.split("-")[1]) for d in t.path("review").glob("round-*") if d.name.split("-")[1].isdigit()]
    return max(used + [0]) + 1


def cmd_review(a) -> None:
    t = need_task(a.task_id)
    lane = LANES[t.meta["lane"]]
    keep_real = DRY_RUN and bool(t.meta.get("review")) and not t.meta["review"].get("simulated")
    round_no = next_review_round(t)
    rdir = t.path(f"review/dry-run-{hq.stamp()}" if keep_real else f"review/round-{round_no}")
    patches: dict[str, tuple[Path, str]] = {}
    fingerprints: dict[str, str] = {}
    for repo in t.repos:
        rp = task_checkout(t, repo)
        snap = hq.Snapshot(rp, t.base)  # patch and fingerprint come from the same tree
        if snap.secret_files:
            raise CouncilError(f"{repo}: the change contains secret files {snap.secret_files}. Remove them from the "
                               "change or add them to .gitignore before review (they are never sent to a model).")
        fingerprints[repo] = snap.fingerprint
        if not snap.changes:
            print(f"NOTE: {repo} has no changes vs {t.base}; nothing to review there.")
            continue
        patch = rdir / f"{repo}.patch"
        hq.write(patch, f"# {repo} | branch {hq.current_branch(rp)} | {snap.base_label} | tree {snap.tree}\n{snap.diff()}")
        patches[repo] = (patch, snap.stat() or "(new files only)")
    if not patches:
        raise CouncilError("Nothing to review: no repo of this task has changes.")

    author = normalize_author(a.author)
    override = [r.strip() for r in a.reviewers.split(",") if r.strip()] if a.reviewers else None
    if override and (author in override or any(models.cli_of(r) == models.cli_of(author) for r in override)):
        raise CouncilError("The author cannot review their own code.")
    detectors = {repo: run_detector(t, repo, task_checkout(t, repo), rdir) for repo in patches}
    print(f"Round {round_no}: author={author}, {lane['reviewers']} independent reviewer(s), in parallel")
    results, errors, notes = models.run_reviewers(author, lane["reviewers"], override,
                                                  lambda r: review_prompt(t, author, r, patches, detectors), t,
                                                  f"review-r{round_no}", timeout())
    reviewers = sorted(results) + sorted(e for e in errors if e not in results)
    if not results:
        raise CouncilError("No reviewer could run: " + "; ".join(list(errors.values()) + notes))

    store_findings = t.findings()
    if any(f.get("id") == "findings.json" for f in store_findings):
        raise CouncilError(f"{t.path('findings.json')} is corrupt: fix or restore it before a new review round.")
    new, verdicts, parsed = [], {}, 0
    coverage: dict[str, list] = {}
    acs = acceptance_criteria(t)
    for r, text in results.items():
        data = hq.last_json_block(text)
        if not valid_review(data):
            verdicts[r] = "UNPARSED (read the raw review)" if not DRY_RUN else "DRY_RUN"
            continue
        gaps = coverage_gaps(data, acs)
        if gaps and not DRY_RUN:
            verdicts[r] = f"INCOMPLETE (no valid ac_coverage for {', '.join(gaps)})"
            continue
        parsed += 1
        verdicts[r] = data["verdict"]
        rows = [x for x in data.get("ac_coverage") or [] if isinstance(x, dict)]
        if rows:
            coverage[r] = rows
        for f in data.get("findings", []):
            if isinstance(f, dict):
                f["reporters"] = [r]
                new.append(f)
    for r in errors:
        verdicts[r] = "FAILED"
    if keep_real:  # a dry run never replaces a real review (meta, findings, 05-review.md stay as they are)
        hq.write(rdir / "report.md", "DRY RUN (not evidence)\n\n" + "\n\n".join(f"## {r}\n{x}" for r, x in results.items()))
        t.log("review", round=None, simulated=True)
        t.save()
        print(f"Dry run: the last real review is kept as the evidence ({rdir / 'report.md'}).")
        return
    merged = merge_findings(store_findings, new, round_no, fingerprints)
    hq.write(t.path("findings.json"), json.dumps({"findings": merged}, indent=2, ensure_ascii=False) + "\n")

    t.meta["review"] = {"round": round_no, "at": hq.now(), "author": author, "reviewers": reviewers,
                        "verdicts": verdicts, "errors": errors, "notes": notes, "code": fingerprints,
                        "required": lane["reviewers"], "parsed": parsed, "simulated": DRY_RUN,
                        "ac_coverage": coverage, "plan": plan_hash(t)}
    t.log("review", round=round_no, reviewers=reviewers, verdicts=verdicts, simulated=DRY_RUN)
    t.save()
    report = render_review(t, results)
    hq.write(rdir / "report.md", report)
    hq.write(t.path("05-review.md"), report)
    print(f"Review written to {t.path('05-review.md')}")
    for r, e in errors.items():
        print(f"WARNING: reviewer {r} failed: {e}", file=sys.stderr)
    if parsed < lane["reviewers"]:
        print(f"WARNING: only {parsed}/{lane['reviewers']} reviewers returned a valid JSON verdict; "
              "Gate #2 will treat the review as incomplete.", file=sys.stderr)
    print_findings_summary(merged)


def render_review(t: hq.Task, raw: dict[str, str]) -> str:
    rv = t.meta["review"]
    out = header(t, "05 - Cross-Model Adversarial Review",
                 f"- **Round:** {rv['round']}{' (DRY RUN: not evidence)' if rv.get('simulated') else ''}\n"
                 f"- **Author:** {rv['author']}\n- **Reviewers:** {', '.join(rv['reviewers'])}\n"
                 f"- **Verdicts:** {json.dumps(rv['verdicts'])}\n"
                 f"- **Valid reviews:** {rv['parsed']}/{rv['required']}\n"
                 f"- **Patches:** `review/round-{rv['round']}/*.patch`\n")
    cov = rv.get("ac_coverage") or {}
    if cov:
        out += "## Acceptance criteria coverage (this round)\n\n| AC | " + " | ".join(cov) + " |\n|---|" + "---|" * len(cov) + "\n"
        acs = sorted({str(x.get("ac")) for v in cov.values() for x in v})
        for ac in acs:
            cells = [next((f"{x.get('status')}: {x.get('evidence', '')}"[:80] for x in v if str(x.get("ac")) == ac), "-")
                     for v in cov.values()]
            out += f"| {ac} | " + " | ".join(cells) + " |\n"
        out += "\n"
    out += "## Findings ledger (all rounds)\n\n| ID | Sev | Status | Where | Title | By |\n|---|---|---|---|---|---|\n"
    for f in sorted(t.findings(), key=lambda f: (SEVERITIES.index(f.get("severity", "INFO")), f.get("id", ""))):
        where = f"{f.get('repo', '')}/{f.get('file', '')}:{f.get('line', '')}"
        out += (f"| {f.get('id')} | {f.get('severity')} | {f.get('status')} | `{where}` | {f.get('title', '')} | "
                f"{', '.join(f.get('reporters', []))} |\n")
    out += ("\nTriage each finding: `council triage --task-id ID --id R1-2 --status fixed|confirmed|false_positive|wontfix "
            "--note \"...\"`. Open or confirmed CRITICAL findings block Gate #2.\n\n")
    for r, text in raw.items():
        out += f"---\n\n## Raw review by {r.upper()}\n\n{text}\n\n"
    return out


def print_findings_summary(findings: list[dict]) -> None:
    open_ = [f for f in findings if f.get("status") in ("open", "confirmed")]
    by = {s: sum(1 for f in open_ if f.get("severity") == s) for s in SEVERITIES}
    print(f"Open findings: CRITICAL={by['CRITICAL']} WARNING={by['WARNING']} INFO={by['INFO']}")


def cmd_triage(a) -> None:
    t = need_task(a.task_id)
    findings = t.findings()
    hit = [f for f in findings if f.get("id") == a.id]
    if not hit:
        raise CouncilError(f"Finding {a.id} not found.")
    if hit[0].get("severity") == "CRITICAL" and a.status in ("false_positive", "wontfix") and not (a.note or "").strip():
        raise CouncilError(f"{a.id} is CRITICAL: marking it {a.status} needs --note \"<why, with evidence>\".")
    hit[0]["status"], hit[0]["note"] = a.status, a.note or hit[0].get("note", "")
    hq.write(t.path("findings.json"), json.dumps({"findings": findings}, indent=2, ensure_ascii=False) + "\n")
    t.log("triage", id=a.id, status=a.status)
    t.save()
    print(f"{a.id} -> {a.status}")


# --------------------------------------------------------------------------- verify

def dotnet_test_projects(repo: Path, files: list[str], rcfg: dict) -> list[str]:
    """Map changed files to the xUnit projects that cover them."""
    tops = {f.split("/")[0] for f in files if "/" in f}
    projects: set[str] = set()
    for top in tops:
        if top.endswith("Tests"):
            projects.add(top)
        elif (repo / f"{top}.Tests").is_dir():
            projects.add(f"{top}.Tests")
        if top in rcfg.get("dotnet_shared_projects", []):
            projects.update(rcfg.get("dotnet_shared_tests", []))
    return [f"dotnet test {p}/{p}.csproj" for p in sorted(projects) if (repo / p / f"{p}.csproj").exists()]


ERROR_LINE = re.compile(
    r"^\s*(?P<file>(?:[A-Za-z]:[\\/])?[^\s:(\n][^:(\n]*?\.(?:ts|tsx|js|jsx|mjs|cs))"
    r"(?:\(\d+,\d+\)|:\d+:\d+)\s*[:-]\s*error\b", re.M)


ERROR_SIG = re.compile(ERROR_LINE.pattern + r"\s*(?P<msg>[^\n]*)", re.M)


def error_signatures(output: str, root: Path) -> set[str]:
    """`file|code: message` for every compiler error, without line numbers (they shift when code moves)."""
    rootp = root.resolve().as_posix().rstrip("/")
    sigs = set()
    for m in ERROR_SIG.finditer(output):
        f = m.group("file").replace("\\", "/")
        f = f[len(rootp) + 1:] if f.startswith(rootp + "/") else f
        msg = re.sub(r"\s*\[[^\]]*\]\s*$", "", m.group("msg")).strip()  # dotnet appends " [project.csproj]"
        sigs.add(f"{f}|{msg}")
    return sigs


def link_dir(target: Path, link: Path) -> None:
    """Directory symlink; on Windows without symlink rights a junction (no admin needed)."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        p = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
        if p.returncode != 0:
            raise OSError(p.stderr or p.stdout)


def unlink_dir(link: Path) -> None:
    try:
        if link.is_symlink():
            link.unlink()
        elif os.name == "nt" and link.exists():
            os.rmdir(link)  # removes a junction, never its target's contents (fails on a real non-empty dir)
    except OSError:
        pass


def baseline_errors(repo_name: str, rp: Path, mb: str, cid: str, argv: list[str], timeout_s: int) -> set[str] | None:
    """Errors the same check reports on the fork point itself (a clean export of `mb`, the repo's node_modules
    linked in). Cached per (repo, fork point, check). None if the baseline cannot be computed."""
    d = hq.tasks_root() / "_state" / "baselines"
    key = f"{repo_name}-{mb[:12]}-{re.sub(r'[^A-Za-z0-9._-]', '_', cid)}"
    cache = d / f"{key}.json"
    if cache.exists():
        try:
            return set(json.loads(hq.read(cache))["errors"])
        except (ValueError, KeyError):
            pass
    src = d / f"src-{key}"
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    try:
        proc = subprocess.Popen(["git", "-C", str(rp), "archive", "--format=tar", mb], stdout=subprocess.PIPE)
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tf:
            tf.extractall(src, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        if proc.wait(timeout=600) != 0:
            return None
        if (rp / "node_modules").is_dir():
            link_dir(rp / "node_modules", src / "node_modules")
        rc, out = run_check(argv, src, timeout_s)
        errs = error_signatures(out, src) if rc else set()
        if rc and not errs:
            return None  # the base does not even run this check in a parseable way
        hq.write(cache, json.dumps({"repo": repo_name, "merge_base": mb, "check": cid, "exit": rc,
                                    "errors": sorted(errs)}, indent=1) + "\n")
        return errs
    except (OSError, subprocess.SubprocessError, tarfile.TarError):
        return None
    finally:
        unlink_dir(src / "node_modules")  # remove the link itself first: never walk into the real node_modules
        shutil.rmtree(src, ignore_errors=True)


def judge(rc: int, output: str, repo: Path, changed: set[str], baseline: bool,
          base_errors: set[str] | None = None) -> tuple[str, str]:
    """(status, note). A failing whole-repo check with baseline=True passes as PRE-EXISTING only when every
    error already exists on the fork point (base_errors). Any new error FAILS, also one in a caller file this
    change did not touch. Without base_errors (baseline not computable) it falls back to "no error in a changed
    file", which is weaker and says so."""
    if rc == 0:
        return "PASS", ""
    if not baseline:
        return "FAIL", ""
    if base_errors is not None:
        cur = error_signatures(output, repo)
        if not cur:
            return "FAIL", "could not parse errors"
        new = sorted(cur - base_errors)
        if new:
            files = sorted({n.split("|", 1)[0] for n in new})
            return "FAIL", f"{len(new)} new error(s) vs the fork point, in: {', '.join(files[:5])}"
        return "PRE-EXISTING", f"{len(cur)} error(s), all already on the fork point"
    files = {m.group("file").replace("\\", "/") for m in ERROR_LINE.finditer(output)}
    if not files:
        return "FAIL", "could not parse errors"
    root = repo.resolve().as_posix().rstrip("/")
    norm = set()
    for f in files:
        norm.add(f[len(root) + 1:] if f.startswith(root + "/") else f)
    mine = sorted({f for f in norm for c in changed if f == c or f.endswith("/" + c)})
    if mine:
        return "FAIL", f"errors in changed files: {', '.join(mine[:5])}"
    return "PRE-EXISTING", (f"{len(norm)} file(s) with errors, none in a changed file (WEAK: baseline on the fork "
                            "point unavailable, a broken caller would not be noticed)")


def expand(cmd: str, files: list[str] | None = None) -> list[str]:
    """Command template -> argv. {files} becomes separate arguments: no shell, no quoting problems."""
    argv: list[str] = []
    for tok in shlex.split(cmd):
        if tok == "{files}":
            argv += files or []
        else:
            argv.append(tok)
    return argv


def plan_checks_ex(repo_name: str, repo: Path, files: list[str], full: bool, slow: bool) -> list[tuple[str, list[str], bool]]:
    """[(check_id, argv, judged_against_baseline)] for this repo, scoped to the changed files."""
    rcfg = hq.load_config()["repos"][repo_name]
    planned: list[tuple[str, list[str], bool]] = []
    for c in rcfg.get("checks", []):
        bl = bool(c.get("baseline"))
        if c.get("slow") and not (full or slow):
            continue
        if c.get("when") and not full and not any(re.search(c["when"], f) for f in files):
            continue
        if c.get("dotnet_tests"):
            if full and c.get("full_cmd"):
                planned.append((c["id"], expand(c["full_cmd"]), bl))
            else:
                planned += [(c["id"], expand(cmd), bl) for cmd in dotnet_test_projects(repo, files, rcfg)]
            continue
        if full and c.get("full_cmd"):
            planned.append((c["id"], expand(c["full_cmd"]), bl))
            continue
        if "{files}" in c["cmd"]:
            matched = [f for f in files if re.search(c.get("files", "."), f)]
            groups = hq.chunks(matched, 150)
            for i, part in enumerate(groups):
                planned.append((c["id"] + (f"#{i + 1}" if len(groups) > 1 else ""), expand(c["cmd"], part), bl))
        else:
            planned.append((c["id"], expand(c["cmd"]), bl))
    return planned


def plan_checks(repo_name: str, repo: Path, base: str, full: bool, slow: bool) -> list[tuple[str, str]]:
    """Human-readable version of plan_checks_ex (used by tests and previews)."""
    files = hq.changed_files(repo, base)
    return [(cid, " ".join(shlex.quote(x) for x in argv)) for cid, argv, _ in plan_checks_ex(repo_name, repo, files, full, slow)]


def run_check(argv: list[str], cwd: Path, timeout_s: int) -> tuple[int, str]:
    """Run one check without a shell (Windows-safe file names). Tests replace this function."""
    exe = shutil.which(argv[0]) or argv[0]
    try:
        p = hq.run([exe, *argv[1:]], cwd=cwd, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout_s}s"
    except OSError as e:
        return 127, f"cannot start {argv[0]}: {e}"
    return p.returncode, f"{p.stdout}\n{p.stderr}"


def cmd_verify(a) -> int:
    t = need_task(a.task_id) if a.task_id else None
    repos = [r.strip() for r in a.repos.split(",")] if a.repos else (t.repos if t else [])
    if not repos:
        raise CouncilError("Give --task-id or --repos.")
    base = a.base or (t.base if t else "develop")
    cfg = hq.load_config()
    logdir = (t.dir if t else hq.tasks_root() / "_adhoc") / "verify" / hq.stamp()
    results, fps = [], {}
    sensitive: list[str] = []
    ui: list[str] = []
    for repo_name in repos:
        if t:
            rp = task_checkout(t, repo_name)
        else:
            rp = hq.repo_path(repo_name)
            if not rp.is_dir():
                raise CouncilError(f"Repo missing: {rp}")
            if hq.current_branch(rp).startswith(cfg["deployment_branch_prefix"]):
                raise CouncilError(f"{repo_name} is on a deployment branch. Verify the release branch instead.")
        snap = hq.Snapshot(rp, base)
        fps[repo_name] = snap.fingerprint
        if not snap.changes and not a.full:
            print(f"[{repo_name}] no changes vs {base}: nothing to verify.")
            continue
        changed = set(snap.files)
        if t and t.meta.get("lane") == "S":
            pats = hq.autonomy(cfg)["risk"]["paths"]
            risky = [f for f in snap.files if any(re.search(x, f) for x in pats)]
            if risky:
                print(f"WARNING: lane S task touches sensitive paths ({', '.join(risky[:4])}). Consider "
                      f"`council update --task-id {t.id} --lane M` (more review).")
        planned = plan_checks_ex(repo_name, rp, snap.files, a.full, a.slow)
        rcfg = cfg["repos"][repo_name]
        if any(c.get("dotnet_tests") for c in rcfg.get("checks", [])) and not a.full and \
                any(f.endswith(".cs") for f in snap.files) and \
                not any(cid in {c["id"] for c in rcfg["checks"] if c.get("dotnet_tests")} for cid, _, _ in planned):
            print(f"WARNING: [{repo_name}] no xUnit project covers the changed .cs files: 0 tests ran for them.")
            results.append({"repo": repo_name, "check": "unit-tests", "cmd": "-", "exit": 0, "status": "NO-TESTS",
                            "note": "no test project covers the changed files", "sec": 0, "log": "-"})
        if not planned:
            results.append({"repo": repo_name, "check": "-", "cmd": "-", "exit": 0, "status": "NOT-RUN",
                            "note": "no configured check applies to the changed files", "sec": 0, "log": "-"})
        pats = hq.autonomy(cfg)["risk"]["paths"] + rcfg.get("risk_paths", [])
        sensitive += [f"{repo_name}/{f}" for f in snap.files if any(re.search(x, f) for x in pats)]
        if rcfg.get("browser_qa") and any(re.search(rcfg.get("ui_files", r"^src/.*\.(jsx?|tsx|s?css|less)$"), f)
                                          for f in snap.files):
            ui.append(repo_name)
        for cid, argv, baseline in planned:
            shown = " ".join(shlex.quote(x) for x in argv)
            print(f"[{repo_name}] {cid}: {shown[:140]}{'...' if len(shown) > 140 else ''}", flush=True)
            started = time.time()
            rc, out = (0, "[dry-run: not executed]") if DRY_RUN else run_check(argv, rp, a.timeout)
            dur = int(time.time() - started)
            log = logdir / f"{repo_name}-{cid.replace('#', '_')}.log"
            hq.write(log, f"$ {shown}\n\n{out}\n\nexit={rc}\n")
            base_errs = None
            if baseline and rc != 0 and not DRY_RUN and snap.mb:
                print("    errors found: computing the same check on the fork point (cached afterwards)...", flush=True)
                base_errs = baseline_errors(repo_name, rp, snap.mb, cid, argv, a.timeout)
            status, note = judge(rc, out, rp, changed, baseline, base_errs)
            if status == "PASS" and re.search(NO_TESTS_RAN, out):
                status, note = "NO-TESTS", "the check ran but no test matched the changed files"
            results.append({"repo": repo_name, "check": cid, "cmd": shown, "exit": rc, "status": status,
                            "note": note, "sec": dur, "log": str(log)})
            print(f"    -> {status} exit {rc} ({dur}s){' - ' + note if note else ''}"
                  f"{'  see ' + str(log) if status != 'PASS' else ''}")
        if hq.code_fingerprint(rp, base) != fps[repo_name]:
            results.append({"repo": repo_name, "check": "stable-code", "cmd": "-", "exit": 1, "status": "FAIL",
                            "note": "code changed while checks were running: run verify again", "sec": 0, "log": "-"})
            print(f"[{repo_name}] FAIL: code changed while verifying")
        browser = cfg["repos"][repo_name].get("browser_qa")
        if browser:
            print(f"[{repo_name}] Browser QA still required: {browser}")

    ok = all(r["status"] != "FAIL" for r in results)
    if any(r["status"] in ("NO-TESTS", "NOT-RUN") for r in results):
        print("NOTE: some changed code was not tested (NO-TESTS / NOT-RUN rows): add a test, or record manual evidence "
              "in 04-impl-log.md. Gate #2 requires one of them for sensitive changes.")
    pre = sum(r["status"] == "PRE-EXISTING" for r in results)
    print(f"\nVERIFY {'PASSED' if ok else 'FAILED'}{' (DRY RUN: not evidence)' if DRY_RUN else ''}: "
          f"{sum(r['status'] == 'PASS' for r in results)}/{len(results)} green"
          f"{f', {pre} with pre-existing errors only (not caused by this change)' if pre else ''}")
    if t:
        rows = "\n".join(f"| {r['repo']} | {r['check']} | `{r['cmd'][:120]}` | {r['exit']} | {r['status']}"
                         f"{' (' + r['note'] + ')' if r['note'] else ''} | {r['sec']}s | `{r['log']}` |" for r in results)
        block = (f"\n\n### Verification run {hq.now()} (`council verify`{' --full' if a.full else ''}"
                 f"{' --dry-run' if DRY_RUN else ''}) - {'PASSED' if ok else 'FAILED'}\n\n"
                 f"| Repo | Check | Command | Exit | Result | Time | Log |\n|---|---|---|---|---|---|---|\n{rows}\n")
        p = t.path("04-impl-log.md")
        hq.write(p, hq.read(p) + block)
        real = t.meta.get("verify") or {}
        if DRY_RUN and real and not real.get("simulated"):
            print("(dry run: the last real verify result is kept as the evidence)")
            t.log("verify", ok=ok, simulated=True)
            t.save()
            return 0 if ok else 1
        t.meta["verify"] = {"at": hq.now(), "ok": ok, "full": a.full, "code": fps, "simulated": DRY_RUN,
                            "failed": [f"{r['repo']}:{r['check']}" for r in results if r["status"] == "FAIL"],
                            "no_tests": [f"{r['repo']}:{r['check']}" for r in results if r["status"] == "NO-TESTS"],
                            "no_checks": [r["repo"] for r in results if r["status"] == "NOT-RUN"],
                            "sensitive": sensitive, "ui": ui}
        t.log("verify", ok=ok, simulated=DRY_RUN)
        t.save()
    return 0 if ok else 1


# --------------------------------------------------------------------------- blast radius

def classify(path: str) -> str:
    p = path.lower()
    if re.search(r"(\.spec\.|\.test\.|tests?/|\.tests/)", p):
        return "test"
    if "migration" in p:
        return "migration"
    if re.search(r"(dto|entity|entities|enum|constants|contract|schema)", p):
        return "contract"
    if re.search(r"(consumer|processor|queue|webhook|listener|worker)", p):
        return "async"
    if re.search(r"(controller|route|page|screen)", p):
        return "entrypoint"
    return "code"


def cmd_blast(a) -> None:
    repos = [r.strip() for r in a.repos.split(",")] if a.repos else hq.enabled_repos()
    lines = [f"# Blast radius: `{a.symbol}`", "", f"- **Generated:** {hq.now()} (`council blast`, git grep, tracked files only)", ""]
    total = 0
    for repo_name in repos:
        rp = hq.repo_path(repo_name)
        if not rp.is_dir():
            continue
        p = hq.run(["git", "-C", str(rp), "grep", "-n", "-I", "-F", "--", a.symbol,
                    ":(exclude).agents", ":(exclude).claude", ":(exclude)*.lock", ":(exclude)package-lock.json",
                    *[f":(exclude,glob)**/{g}" for g in hq.SECRET_GLOBS]])
        hits = [h for h in p.stdout.splitlines() if h]
        total += len(hits)
        lines.append(f"## {repo_name}: {len(hits)} hits")
        if not hits:
            lines.append("")
            continue
        per_file: dict[str, list[str]] = {}
        for h in hits:
            f, ln, *_ = h.split(":", 2)
            per_file.setdefault(f, []).append(ln)
        lines += ["", "| Kind | File | Lines |", "|---|---|---|"]
        for f in sorted(per_file, key=lambda x: (classify(x), x))[: a.limit]:
            ls = per_file[f]
            lines.append(f"| {classify(f)} | `{f}` | {', '.join(ls[:8])}{' ...' if len(ls) > 8 else ''} |")
        if len(per_file) > a.limit:
            lines.append(f"| ... | {len(per_file) - a.limit} more files | |")
        lines.append("")
    lines.append(f"**Total:** {total} hits. Next: open each `contract`/`async`/`entrypoint` hit and fill the "
                 "blast-radius table (Target | Callers | Failure mode | Proof).")
    text = "\n".join(lines) + "\n"
    if a.task_id:
        t = need_task(a.task_id)
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", a.symbol)[:60]
        out = t.path(f"blast/{slug}.md")
        hq.write(out, text)
        print(f"Written to {out}")
    print(text)


# --------------------------------------------------------------------------- gates

def confirm(prompt: str, yes: bool) -> str:
    """Returns how the human confirmed (recorded in meta for audit)."""
    if yes:
        return "--yes"
    if not sys.stdin.isatty():
        raise CouncilError("Approval needs a human. Run it in your own terminal, or pass --yes after you have read it "
                           "(in Claude Code the guard hook still asks you to confirm).")
    if input(f"{prompt} Type 'yes' to approve: ").strip().lower() != "yes":
        raise CouncilError("Not approved.")
    return "tty"


# Test runners that ran nothing for the given files (jest --findRelatedTests, dotnet test filters).
NO_TESTS_RAN = re.compile(r"No tests found|No test is available|(?<![\d.,])\b0 tests? (?:ran|passed)\b|Total tests: 0\b")


def release_problems(t: hq.Task, current: dict[str, str]) -> list[str]:
    """Everything that should stop Gate #2. Empty list = ready. The ONLY readiness evaluator:
    `council next`, `council status` and `council approve` all use it."""
    problems = []
    repos = set(t.repos)
    if t.gate_state("plan") != "APPROVED":
        problems.append(f"plan gate is {t.gate_state('plan')}")
    vf, rv = t.meta.get("verify"), t.meta.get("review")
    if not vf:
        problems.append("no `council verify` run yet")
    else:
        if vf.get("simulated"):
            problems.append("last verify was a dry run (not evidence)")
        if set(vf.get("code", {})) == repos and vf["code"] != current:  # partial coverage: evidence_problems
            problems.append("code changed after the last verify (run `council verify` again)")
        if not vf.get("ok"):
            problems.append(f"last verify failed: {', '.join(vf.get('failed', []))}")
    if not rv:
        problems.append("no review yet (`council review`)")
    else:
        if rv.get("simulated"):
            problems.append("last review was a dry run (not evidence)")
        if set(rv.get("code", {})) != repos:
            problems.append("last review did not cover all repos")
        elif rv["code"] != current:
            problems.append("code changed after the last review (run `council review` again)")
        if review_is_stale(t, rv):
            problems.append("00-brief.md or 03-plan.md changed after the last review (run `council review` again)")
        need = required_reviewers(t)
        if rv.get("parsed", 0) < need:
            problems.append(f"review incomplete: {rv.get('parsed', 0)}/{need} valid reviewer verdicts for lane "
                            f"{t.meta.get('lane')} (run `council review` again)")
        missing = sorted({f"{x.get('ac')} ({r})" for r, v in (rv.get("ac_coverage") or {}).items() for x in v
                          if str(x.get("status", "")).lower() == "missing"})
        if missing:
            problems.append(f"acceptance criteria reported as not done: {', '.join(missing)}")
    problems += t.evidence_problems()  # shared with gate_state("release"), i.e. with the guard
    crit = t.open_criticals()
    if crit:
        problems.append(f"{len(crit)} open CRITICAL finding(s): {', '.join(str(f.get('id')) for f in crit)}")
    # A CRITICAL marked fixed must really have been fixed: the code must differ from where it was found.
    for f in t.findings():
        if f.get("severity") == "CRITICAL" and f.get("status") == "fixed" and f.get("code") and \
                f.get("code") == current.get(str(f.get("repo"))):
            problems.append(f"{f.get('id')} is marked fixed but {f.get('repo')} has not changed since it was reported")
    if rv:
        silent = [r for r, v in rv.get("verdicts", {}).items() if v == "CHANGES_REQUESTED"
                  and not any(r in f.get("reporters", []) and rv.get("round") in (f.get("round"), f.get("last_round"))
                              for f in t.findings())]
        if silent:
            problems.append(f"reviewer(s) {', '.join(silent)} asked for changes without a finding: read 05-review.md")
    return problems


def cmd_approve(a) -> None:
    t = need_task(a.task_id)
    gates = t.meta.setdefault("gates", {})
    if a.gate == "plan":
        plan = t.path("03-plan.md")
        if not plan.exists() or not hq.read(plan).strip() or t.is_template("03-plan.md"):
            raise CouncilError("03-plan.md is missing, empty or still the template.")
        print(f"Approving PLAN of {t.id}: {plan}")
        via = confirm("You approve this plan for implementation.", a.yes)
        gates["plan"] = {"at": hq.now(), "files": {"03-plan.md": hq.sha256_file(plan),
                                                   "00-brief.md": hq.sha256_file(t.path("00-brief.md"))},
                         "lane": t.meta.get("lane"), "via": via}
        for r in t.repos:
            try:
                task_checkout(t, r)  # records the branch if not known yet
            except CouncilError as e:
                print(f"NOTE: {e}")
    else:
        try:
            current = current_fingerprints(t)
        except CouncilError as e:
            raise CouncilError(f"Gate #2 blocked: {e}")
        problems = release_problems(t, current)
        if problems and not a.accept_risk:
            raise CouncilError("Gate #2 blocked:\n  - " + "\n  - ".join(problems) +
                               "\nFix them, or pass --accept-risk \"<reason>\" to record a conscious exception.")
        print(f"Approving RELEASE of {t.id} (commit + push + deploy + PR). Code fingerprints: "
              + ", ".join(f"{r}={h[:10]}" for r, h in current.items()))
        if problems:
            print("Accepted risks: " + "; ".join(problems) + f" | reason: {a.accept_risk}")
        via = confirm("You approve commit, push, deploy and PR for this exact code.", a.yes)
        gates["release"] = {"at": hq.now(), "files": {"05-review.md": hq.sha256_file(t.path("05-review.md"))},
                            "code": current, "accepted_risk": a.accept_risk or "", "problems": problems,
                            "lane": t.meta.get("lane"), "verify_at": (t.meta.get("verify") or {}).get("at"),
                            "plan": t.plan_hash(),
                            "accepted_criticals": [str(f.get("id")) for f in t.open_criticals()] if a.accept_risk else [],
                            "via": via}
    t.log("approve", gate=a.gate, via=via)
    t.save()
    print(f"Gate '{a.gate}' APPROVED." + ("" if a.gate == "plan" else
          " Commit, push, deploy to dev/mia/map-stag and PR may now run without further prompts for exactly this code "
          "(the guard still asks for AI-resolved conflicts, force push and PR merge)."))


def cmd_revoke(a) -> None:
    t = need_task(a.task_id)
    t.meta.get("gates", {}).pop(a.gate, None)
    if a.gate == "plan":
        t.meta["gates"].pop("release", None)  # a release cannot outlive its plan
    t.log("revoke", gate=a.gate)
    t.save()
    print(f"Gate '{a.gate}' revoked.")


# --------------------------------------------------------------------------- status / next / stats

def next_step(t: hq.Task) -> tuple[str, str]:
    """(stage, instruction). Derived from files + meta, never stored, so it cannot drift."""
    if t.corrupt:
        return "corrupt", f"{t.meta_file} is not valid JSON: restore it."
    lane = LANES.get(t.meta.get("lane", "M"), LANES["M"])
    if t.meta.get("closed"):
        return "done", "Task closed."
    if t.is_template("00-brief.md"):
        return "1-intake", f"Fill {t.path('00-brief.md')} (ClickUp ACs, non-goals, repos, release branch)."
    if t.meta.get("brief", {}).get("status") == "draft":
        return "1-brief-confirm", f"HUMAN: read 00-brief.md (AI draft), edit it, then `council confirm-brief --task-id {t.id}`"
    if lane["research"] and t.is_template("01-research.md"):
        return "2-research", f"council research --task-id {t.id}"
    if t.meta.get("redo_debate"):
        return "3-plan", f"Lane raised to {t.meta.get('lane')}: redo the plan with `council debate --task-id {t.id}`"
    plan_state = t.gate_state("plan")
    if plan_state != "APPROVED":
        if t.is_template("03-plan.md"):
            return "3-plan", f"council debate --task-id {t.id}"
        why = " (brief or plan edited after approval)" if plan_state == "STALE" else ""
        return "3-plan-gate", f"HUMAN: read 03-plan.md, then `council approve --task-id {t.id} --gate plan`{why}"
    try:
        current = current_fingerprints(t)
    except (CouncilError, hq.GitError) as e:
        return "blocked", str(e)
    vf, rv = t.meta.get("verify"), t.meta.get("review")
    if not vf or vf.get("simulated"):
        return "4-implement", f"Implement 03-plan.md, then `council verify --task-id {t.id}`"
    if vf.get("code") != current:
        return "4-reverify", f"Code changed after verify (or not all repos verified): `council verify --task-id {t.id}`"
    if not vf.get("ok"):
        return "4-verify-failed", f"Fix: {', '.join(vf.get('failed', []))}; then `council verify --task-id {t.id}`"
    if not rv or rv.get("simulated") or rv.get("code") != current or review_is_stale(t, rv):
        return "5-review", f"council review --task-id {t.id} --author <claude|codex|agy|human>"
    if rv.get("parsed", 0) < required_reviewers(t):
        return "5-review", (f"Review incomplete ({rv.get('parsed', 0)}/{required_reviewers(t)} valid verdicts for lane "
                            f"{t.meta.get('lane')}): `council review --task-id {t.id}` again.")
    problems = release_problems(t, current)  # the same evaluator as `council approve --gate release`
    if problems:
        return "5-fix", "Before Gate #2: " + "; ".join(problems)
    rel = t.gate_state("release")
    if rel != "APPROVED":
        why = " (something changed after approval)" if rel == "STALE" else ""
        return "6-release-gate", f"HUMAN: read 05-review.md + 06-release.md, then `council approve --task-id {t.id} --gate release`{why}"
    return "7-release", ("Commit, push, deploy (dev/mia/map-stag) and PR: autonomous for this approved code; report "
                         "what you shipped. Then fill 07-retro.md and `council close`.")


def cmd_next(a) -> None:
    t = need_task(a.task_id)
    stage, todo = next_step(t)
    print(f"[{t.id}] lane {t.meta['lane']} | stage {stage}\nNext: {todo}")


def cmd_status(a) -> None:
    tasks = hq.all_tasks()
    if not tasks:
        print("No tasks yet. Start with: council init --task-id CU-xxx --title \"...\" --repos hr-leave-module")
        return
    print(f"{'TASK':<22} {'LANE':<4} {'STAGE':<18} {'PLAN':<9} {'RELEASE':<9} {'OPEN CRIT':<9} TITLE")
    for t in tasks:
        if t.corrupt:
            print(f"{t.id:<22} {'?':<4} {'corrupt':<18} meta.json is not valid JSON")
            continue
        stage, _ = next_step(t)
        print(f"{t.id:<22} {t.meta.get('lane', '?'):<4} {stage:<18} {t.gate_state('plan'):<9} "
              f"{t.gate_state('release'):<9} {len(t.open_criticals()):<9} {t.meta.get('title', '')}")


def cmd_stats(a) -> None:
    """Which reviewer finds real bugs? Uses triage results across all tasks."""
    agg: dict[str, dict[str, int]] = {}
    for t in hq.all_tasks():
        for f in t.findings():
            for r in f.get("reporters", []):
                s = agg.setdefault(r, {"total": 0, "confirmed": 0, "fixed": 0, "false_positive": 0, "open": 0, "wontfix": 0})
                s["total"] += 1
                s[f.get("status", "open")] = s.get(f.get("status", "open"), 0) + 1
    if not agg:
        print("No findings yet.")
        return
    print(f"{'MODEL':<8} {'TOTAL':>6} {'REAL':>6} {'FALSE+':>7} {'OPEN':>5}  PRECISION")
    for r, s in sorted(agg.items()):
        real = s["confirmed"] + s["fixed"]
        judged = real + s["false_positive"]
        prec = f"{real / judged:.0%}" if judged else "-"
        print(f"{r:<8} {s['total']:>6} {real:>6} {s['false_positive']:>7} {s['open']:>5}  {prec}")


def cmd_models(a) -> None:
    """Show who does what, what is installed and what is cooling down after a quota error."""
    if a.reset:
        models.clear_cooldowns()
        print("Cooldowns cleared.")
    if a.task_id:
        return task_models(a.task_id)
    st = models.settings()
    cds = models.cooldowns()
    print(f"{'PROFILE':<12} {'CLI':<7} {'STATUS':<9} MODEL")
    for name, p in st["profiles"].items():
        installed = hq.has_cli(p["cli"])
        status = "cooldown" if name in cds else ("ready" if installed else "missing")
        print(f"{name:<12} {p['cli']:<7} {status:<9} {models.model_label(name)}")
        if name in cds:
            print(f"{'':<30}cooling down until {cds[name]['until']}: {cds[name]['reason'][:90]}")
    print("\nRole chains (first ready profile wins; quota error -> cooldown "
          f"{st['cooldown_minutes']} min -> next):")
    for role_name, chain in st["roles"].items():
        print(f"  {role_name:<10} {' -> '.join(chain)}")
    print(f"  {'reviewers':<10} {' -> '.join(st['reviewers'])}  (never the author's CLI; other family first)")


def task_models(task_id: str) -> None:
    """Which profile/model did each step of one task (from tasks/_metrics/model-runs.jsonl)."""
    f = hq.tasks_root() / "_metrics" / "model-runs.jsonl"
    rows = []
    for line in hq.read(f).splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("task") == task_id and not d.get("dry_run"):
            rows.append(d)
    if not rows:
        print(f"No real model call logged for {task_id} yet.")
        return
    print(f"{'AT':<20} {'STEP':<18} {'PROFILE':<11} {'RESULT':<12} {'TIME':>6}  MODEL")
    for d in rows:
        print(f"{d.get('at', ''):<20} {d.get('tag', ''):<18} {d.get('profile', ''):<11} {d.get('outcome', ''):<12} "
              f"{str(d.get('secs', '')) + 's':>6}  {d.get('model', '-')}")
    print("\nRESULT ok = this model's answer was used; error / quota / timeout = skipped, the next model in the "
          "chain took over.")


def cmd_doctor(a) -> None:
    print("CLIs:")
    for cli in ("git", "claude", "codex", "agy", "gh"):
        print(f"  {cli:<7} {shutil.which(cli) or 'MISSING'}")
    usage = models.agy_usage()
    if usage:
        print("\nAntigravity quota (agy usage):\n  " + usage.replace("\n", "\n  "))
    if not a.live:
        print("\nAdd --live to send one tiny prompt to every profile (detects quota problems now).")
        return
    print("\nLive ping (one short request each):")
    for name in models.settings()["profiles"]:
        status, detail = models.ping(name)
        print(f"  {name:<12} {status:<9} {detail}")


def cmd_metrics(a) -> None:
    import metrics  # local module
    text = metrics.report(days=a.days)
    print(text)
    if a.write:
        out = hq.tasks_root() / "_metrics" / f"report-{hq.stamp()[:8]}.md"
        hq.write(out, text)
        print(f"\nSaved to {out}")


def cmd_close(a) -> None:
    t = need_task(a.task_id)
    if t.is_template("07-retro.md") and not a.force:
        raise CouncilError("Fill 07-retro.md first (lessons -> skills). Use --force to close anyway.")
    t.meta["closed"] = hq.now()
    t.log("close")
    t.save()
    print(f"{t.id} closed.")


def cmd_update(a) -> None:
    """Change a running task without editing meta.json by hand."""
    t = need_task(a.task_id)
    cfg = hq.load_config()
    changes = []
    if a.add_repo:
        for r in [x.strip() for x in a.add_repo.split(",") if x.strip()]:
            if r not in cfg["repos"]:
                raise CouncilError(f"Unknown repo {r} (config/repos.json).")
            if r not in t.meta["repos"]:
                t.meta["repos"].append(r)
                changes.append(f"+repo {r}")
        if changes and t.meta.get("gates"):
            t.meta["gates"] = {}
            changes.append("gates revoked (the approved plan did not cover the new repo)")
    if a.branch:
        t.meta.setdefault("branches", {}).update(parse_branches(a.branch, t.repos))
        changes.append(f"branches {t.meta['branches']}")
    if a.lane and a.lane != t.meta.get("lane"):
        old = t.meta.get("lane", "M")
        changes.append(f"lane {old} -> {a.lane}")
        t.meta["lane"] = a.lane
        if LANE_RANK.get(a.lane, 1) > LANE_RANK.get(old, 1):
            # More risk than the plan and review were made for: redo them with the bigger lane's ceremony.
            if t.meta.get("gates"):
                t.meta["gates"] = {}
                changes.append("gates revoked")
            t.meta["redo_debate"] = True
            if t.meta.get("review"):  # made for the smaller lane: keep it in history, ask for a new round
                t.log("review-superseded", lane=old, round=t.meta["review"].get("round"))
                t.meta["review_superseded"] = t.meta.pop("review")
            changes.append(f"redo: {'research, ' if LANES[a.lane]['research'] and t.is_template('01-research.md') else ''}"
                           f"debate + plan gate, review with {LANES[a.lane]['reviewers']} reviewer(s)")
    if a.base:
        t.meta["baseBranch"] = a.base
        changes.append(f"base {a.base}")
    if not changes:
        raise CouncilError("Nothing to change: give --add-repo, --branch, --lane or --base.")
    t.log("update", changes=changes)
    t.save()
    print(f"{t.id}: " + "; ".join(changes))
    print(f"Next: {next_step(hq.Task(t.id))[1]}")


def cmd_risk(a) -> int:
    """Would shipping this branch need the user? Same rule the guard uses for deploys (agy/Codex use this)."""
    rp = Path(a.path).resolve() if a.path else hq.repo_path(a.repo)
    name = hq.canonical_repo_name(rp) or a.repo
    reasons = hq.change_risk(rp, a.rev, a.base, name)
    if reasons:
        print(f"ASK THE USER before deploying {a.rev} of {name}:\n  - " + "\n  - ".join(reasons))
        return 3
    print(f"ROUTINE: {a.rev} of {name} is small and mostly additive; deploy to "
          f"{', '.join(hq.autonomy()['auto_deploy_envs'])} without asking (report it afterwards).")
    return 0


def cmd_worktree(a) -> None:
    import sync_skills  # local module
    branch = a.branch or f"feat/{a.task_id}"
    for repo_name in [r.strip() for r in a.repos.split(",") if r.strip()]:
        rp = hq.repo_path(repo_name)
        if not rp.is_dir():
            raise CouncilError(f"Repo missing: {rp}")
        wt = hq.workspace_root() / "_worktrees" / a.task_id / repo_name
        if a.remove:
            if wt.exists():
                p = hq.run(["git", "-C", str(rp), "worktree", "remove", str(wt)])
                if p.returncode != 0:
                    raise CouncilError(f"git worktree remove failed for {wt}: {p.stderr.strip()}")
                print(f"Removed {wt}")
            continue
        if not wt.exists():
            wt.parent.mkdir(parents=True, exist_ok=True)
            if hq.git(rp, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
                p = hq.run(["git", "-C", str(rp), "worktree", "add", str(wt), branch])
            else:
                p = hq.run(["git", "-C", str(rp), "worktree", "add", "-b", branch, str(wt),
                            hq.resolve_base(rp, a.base) or a.base])
            if p.returncode != 0:
                raise CouncilError(f"git worktree add failed for {repo_name}: {p.stderr.strip()}")
            print(p.stdout.strip() or f"Created {wt}")
        if sync_skills.sync_checkout(repo_name, wt, quiet=False):
            print(f"WARNING: skill sync for {wt} reported problems (see above).")
        t = hq.Task(a.task_id)
        if t.exists and not t.corrupt and repo_name in t.repos:
            t.meta.setdefault("branches", {})[repo_name] = branch
            t.log("worktree", repo=repo_name, branch=branch)
            t.save()
            print(f"Task {t.id}: {repo_name} now works on {branch} in {wt}")


# =========================================================================== CLI

READ_ONLY_COMMANDS = {"next", "status", "stats", "risk", "models", "doctor", "metrics", "blast"}


def main(argv: list[str] | None = None) -> int:
    global DRY_RUN
    ap = argparse.ArgumentParser(prog="council", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="do not call models or run checks (never counts as evidence)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def task_arg(p, required=True):
        p.add_argument("--task-id", "-t", required=required)

    p = sub.add_parser("init", help="create the task blackboard (optionally from a request or ClickUp task)")
    task_arg(p, required=False)
    p.add_argument("--title")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--request", help="the requirement in plain words: AI drafts 00-brief.md, you confirm it")
    src.add_argument("--request-file", help="same, from a file (e.g. text Claude copied from ClickUp)")
    src.add_argument("--clickup", help="ClickUp task id or URL (needs CLICKUP_API_TOKEN)")
    p.add_argument("--mode", "-m", default="feature", choices=["feature", "bug", "hotfix", "refactor"])
    p.add_argument("--lane", "-l", choices=list(LANES), help="S|M|L|H (default: H for hotfix, else M)")
    p.add_argument("--repos", "-r", default="hr-leave-module")
    p.add_argument("--base", "-b", default="develop")
    p.add_argument("--branch", help="release branch: one name for every repo, or repo=branch,repo2=branch2")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("update", help="change a task: --add-repo, --branch, --lane, --base")
    task_arg(p)
    p.add_argument("--add-repo")
    p.add_argument("--branch", help="one name for every repo, or repo=branch,repo2=branch2")
    p.add_argument("--lane", choices=list(LANES))
    p.add_argument("--base")
    p.set_defaults(fn=cmd_update)

    p = sub.add_parser("risk", help="would deploying this branch need the user? (exit 3 = ask, 0 = routine)")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--repo", "-r")
    g.add_argument("--path", help="a checkout path (e.g. a worktree)")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("--base", "-b", default="develop")
    p.set_defaults(fn=cmd_risk)

    p = sub.add_parser("confirm-brief", help="HUMAN: confirm an AI-drafted 00-brief.md")
    task_arg(p)
    p.add_argument("--yes", action="store_true", help="skip the typed confirmation (Claude Code still asks you)")
    p.set_defaults(fn=cmd_confirm_brief)

    p = sub.add_parser("research", help="lead model reads the repos and writes 01-research.md")
    task_arg(p)
    p.add_argument("--force", action="store_true", help="run even if the lane skips research")
    p.set_defaults(fn=cmd_research)

    p = sub.add_parser("debate", help="proposal -> critique [-> rebuttal] -> 03-plan.md")
    task_arg(p)
    p.set_defaults(fn=cmd_debate)

    p = sub.add_parser("approve", help="HUMAN ONLY: approve a gate (plan | release)")
    task_arg(p)
    p.add_argument("--gate", required=True, choices=["plan", "release"])
    p.add_argument("--accept-risk", help="approve release despite blockers; the reason is recorded")
    p.add_argument("--yes", action="store_true", help="skip the typed confirmation (Claude Code still asks you)")
    p.set_defaults(fn=cmd_approve)

    p = sub.add_parser("revoke", help="withdraw a gate approval (revoking plan also revokes release)")
    task_arg(p)
    p.add_argument("--gate", required=True, choices=["plan", "release"])
    p.set_defaults(fn=cmd_revoke)

    p = sub.add_parser("verify", help="run the non-mutating checks from config/repos.json")
    task_arg(p, required=False)
    p.add_argument("--repos", "-r")
    p.add_argument("--base", "-b")
    p.add_argument("--full", action="store_true", help="whole-repo lint/tests instead of changed files")
    p.add_argument("--slow", action="store_true", help="include slow checks (e.g. webpack build)")
    p.add_argument("--timeout", type=int, default=3600)
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("review", help="independent cross-model review (parallel)")
    task_arg(p)
    p.add_argument("--author", "-a", default="claude", help="claude|codex|agy|human")
    p.add_argument("--reviewers", help="override, e.g. codex,agy")
    p.set_defaults(fn=cmd_review)

    p = sub.add_parser("triage", help="mark a finding fixed/confirmed/false_positive/wontfix")
    task_arg(p)
    p.add_argument("--id", required=True)
    p.add_argument("--status", required=True, choices=["open", "confirmed", "fixed", "false_positive", "wontfix"])
    p.add_argument("--note")
    p.set_defaults(fn=cmd_triage)

    p = sub.add_parser("blast", help="find every reference to a symbol across all repos")
    p.add_argument("symbol")
    task_arg(p, required=False)
    p.add_argument("--repos", "-r")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(fn=cmd_blast)

    p = sub.add_parser("next", help="what to do next for a task")
    task_arg(p)
    p.set_defaults(fn=cmd_next)

    sub.add_parser("status", help="all tasks, stages and gates").set_defaults(fn=cmd_status)
    sub.add_parser("stats", help="reviewer precision across tasks").set_defaults(fn=cmd_stats)

    p = sub.add_parser("models", help="who does what, fallbacks and quota cooldowns")
    p.add_argument("--reset", action="store_true", help="clear all quota cooldowns")
    p.add_argument("--task-id", "-t", help="show which model did each step of this task")
    p.set_defaults(fn=cmd_models)

    p = sub.add_parser("doctor", help="check CLIs and quota (--live pings every model)")
    p.add_argument("--live", action="store_true")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("metrics", help="effectiveness: tasks, reviewers, models, skills, guard")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--write", action="store_true", help="also save tasks/_metrics/report-<date>.md")
    p.set_defaults(fn=cmd_metrics)

    p = sub.add_parser("close", help="close a released task (needs 07-retro.md)")
    task_arg(p)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_close)

    p = sub.add_parser("worktree", help="create/remove per-task worktrees (skills synced into them)")
    task_arg(p)
    p.add_argument("--repos", "-r", required=True)
    p.add_argument("--branch")
    p.add_argument("--base", "-b", default="develop")
    p.add_argument("--remove", action="store_true")
    p.set_defaults(fn=cmd_worktree)

    argv = list(sys.argv[1:] if argv is None else argv)
    dry_anywhere = "--dry-run" in argv  # accept it before or after the subcommand
    a = ap.parse_args([x for x in argv if x != "--dry-run"])
    DRY_RUN = dry_anywhere or os.environ.get("AI_HQ_DRY_RUN") == "1"
    models.DRY_RUN = DRY_RUN
    try:
        tid = getattr(a, "task_id", None)
        if tid and a.cmd not in READ_ONLY_COMMANDS and hq.Task(tid).dir.is_dir():
            with hq.Task(tid).lock(a.cmd):
                return a.fn(a) or 0
        return a.fn(a) or 0
    except ERRORS as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(f"\nInterrupted (Ctrl-C): `council {a.cmd}` stopped and the running model was killed. Nothing from "
              "the unfinished step was saved; run the same command again to retry.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

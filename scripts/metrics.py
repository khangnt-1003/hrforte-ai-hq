#!/usr/bin/env python3
"""Measure whether the AI setup actually helps. Run: `council metrics [--days 30] [--write]`.

Sources (all local, read-only; nothing is sent anywhere):
- tasks/*/meta.json + findings.json  -> council tasks: lanes, stages, lead time, verify/review rounds, findings
- tasks/_metrics/model-runs.jsonl    -> every model call: ok / quota / error / timeout, duration, fallbacks
- tasks/_metrics/guard.jsonl         -> guard hook decisions (ask / deny) by category; never the command text
- ~/.claude/projects/**/*.jsonl      -> Claude Code sessions: which skills were used (Skill tool, SKILL.md reads)
- ~/.codex/sessions/**/*.jsonl       -> Codex sessions: which SKILL.md files were opened by tool calls
- ~/.gemini/antigravity-cli/conversations/*.db -> agy: SKILL.md files opened with read_file
Sessions that edit _ai-hq itself are not counted (that is maintenance, not usage).

The report ends with concrete suggestions (unused skills, noisy reviewers, quota problems, stuck tasks).
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqlib as hq  # noqa: E402

SKILL_PATH = re.compile(r"(?<![\w-])(?:[^\s\"']*/)?skills/([A-Za-z0-9._-]+)/SKILL\.md")
# A read_file call's JSON arguments, whatever the key order ({"Path":..} or {"StartLine":..,"Path":..}).
AGY_READ = re.compile(r'read_file[^{]{0,8}\{[^{}]{0,300}?"(?:Path|AbsolutePath|path)":\s*"([^"]*?skills/([A-Za-z0-9._-]+)/SKILL\.md)')
MAINTENANCE = "/_ai-hq/"  # editing our own skills in _ai-hq is maintenance, not usage


def skill_hits(text: str):
    """Skill names whose SKILL.md is referenced in text, ignoring files inside _ai-hq itself."""
    for m in SKILL_PATH.finditer(text):
        if MAINTENANCE not in m.group(0) and "shared-skills/" not in m.group(0) and "repo-overlays/" not in m.group(0):
            yield m.group(1)
HOME = Path.home()


def since(days: int) -> str:
    return (_dt.datetime.now() - _dt.timedelta(days=days)).isoformat(timespec="seconds")


def parse_time(s: str) -> str:
    """ISO string comparable with since() (UTC 'Z' times are close enough for day windows)."""
    return (s or "").replace("Z", "").replace(" ", "T")[:19]


def read_jsonl(path: Path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue
    except OSError:
        return


# =========================================================================== which skill is whose

def skill_owners() -> dict[str, str]:
    owners: dict[str, str] = {}
    for d in hq.SHARED_SKILLS_DIR.iterdir():
        if d.is_dir():
            owners[d.name] = "ai-hq shared"
    for d in hq.OVERLAYS_DIR.glob("*/.agents/skills/*"):
        if d.is_dir():
            owners[d.name] = f"ai-hq overlay ({d.parts[-4]})"
    for name in hq.enabled_repos():
        rp = hq.repo_path(name)
        for line in hq.git(rp, "ls-files", ".agents/skills").splitlines():
            parts = line.split("/")
            if len(parts) >= 4:
                owners.setdefault(parts[2], f"company ({name})")
    return owners


# =========================================================================== skill usage per tool

def claude_skill_use(cutoff: str) -> dict[str, set[str]]:
    """skill -> set of session ids (Claude Code)."""
    use: dict[str, set[str]] = defaultdict(set)
    root = HOME / ".claude" / "projects"
    cutoff_ts = _dt.datetime.fromisoformat(cutoff).timestamp()
    for f in root.glob("**/*.jsonl"):
        if f.stat().st_mtime < cutoff_ts or "-ai-hq" in f.parent.name:
            continue
        for d in read_jsonl(f):
            if parse_time(d.get("timestamp", "")) < cutoff:
                continue
            content = (d.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for item in content:
                if not isinstance(item, dict) or item.get("type") != "tool_use":
                    continue
                inp = item.get("input") or {}
                if item.get("name") == "Skill" and inp.get("skill"):
                    use[str(inp["skill"]).split(":")[-1]].add(f.stem)
                text = str(inp.get("file_path", "")) + " " + str(inp.get("command", ""))
                for name in skill_hits(text):
                    use[name].add(f.stem)
    return use


def codex_skill_use(cutoff: str) -> dict[str, set[str]]:
    use: dict[str, set[str]] = defaultdict(set)
    root = HOME / ".codex" / "sessions"
    cutoff_ts = _dt.datetime.fromisoformat(cutoff).timestamp()
    for f in root.glob("**/*.jsonl"):
        if f.stat().st_mtime < cutoff_ts:
            continue
        for d in read_jsonl(f):
            p = d.get("payload") or {}
            if d.get("type") == "session_meta" and MAINTENANCE in str(p.get("cwd", "")) + "/":
                break  # a session working on _ai-hq itself
            if p.get("type") not in ("function_call", "custom_tool_call", "local_shell_call"):
                continue
            if parse_time(d.get("timestamp", "")) < cutoff:
                continue
            text = json.dumps(p.get("arguments") or p.get("input") or p.get("action") or "")
            for name in skill_hits(text):
                use[name].add(f.stem)
    return use


def agy_skill_use(cutoff: str) -> dict[str, set[str]]:
    """SKILL.md files agy actually opened (read_file tool calls) in recent conversations."""
    use: dict[str, set[str]] = defaultdict(set)
    root = HOME / ".gemini" / "antigravity-cli" / "conversations"
    cutoff_ts = _dt.datetime.fromisoformat(cutoff).timestamp()
    for f in root.glob("*.db"):
        if f.stat().st_mtime < cutoff_ts:
            continue
        try:
            data = f.read_bytes().decode("utf-8", "ignore")
        except OSError:
            continue
        for m in AGY_READ.finditer(data):
            if MAINTENANCE not in m.group(1):
                use[m.group(2)].add(f.stem)
    return use


# =========================================================================== report sections

def section_tasks(cutoff: str, lines: list[str], hints: list[str]) -> None:
    import council  # lazy: avoids a cycle when council imports metrics
    tasks = [t for t in hq.all_tasks() if not t.corrupt and parse_time(t.meta.get("createdAt", "")) >= cutoff]
    lines += ["## 1. Council tasks", ""]
    if not tasks:
        lines += ["No council task in this window. Start one with `council init --request \"...\"`.", ""]
        return
    stages = Counter(council.next_step(t)[0] for t in tasks)
    lanes = Counter(t.meta.get("lane", "?") for t in tasks)
    sources = Counter(next((h.get("source", "manual") for h in t.meta.get("history", []) if h.get("event") == "init"),
                           "manual").split(" ")[0] for t in tasks)
    lead_days, rounds, verify_runs, verify_fail = [], [], 0, 0
    gate_wait: dict[str, list[float]] = defaultdict(list)
    first_pass, reviewed = 0, 0
    for t in tasks:
        hist = t.meta.get("history", [])
        # Time from "ready for the human" to the approval: how long gates wait for a person.
        ready = {"plan": next((h["at"] for h in hist if h.get("event") == "debate"), None),
                 "release": next((h["at"] for h in reversed(hist) if h.get("event") == "review"), None)}
        for h in hist:
            if h.get("event") == "approve" and ready.get(h.get("gate")):
                a, b = (_dt.datetime.fromisoformat(parse_time(x)) for x in (ready[h["gate"]], h["at"]))
                gate_wait[h["gate"]].append(max((b - a).total_seconds() / 3600, 0))
        first_review = next((h for h in hist if h.get("event") == "review" and not h.get("simulated")), None)
        if first_review:
            reviewed += 1
            first_pass += all(v == "APPROVED" for v in first_review.get("verdicts", {}).values())
        if t.meta.get("closed"):
            start = _dt.datetime.fromisoformat(parse_time(t.meta["createdAt"]))
            end = _dt.datetime.fromisoformat(parse_time(t.meta["closed"]))
            lead_days.append((end - start).total_seconds() / 86400)
        rounds.append(int(t.meta.get("review", {}).get("round", 0)))
        for h in hist:
            if h.get("event") == "verify" and not h.get("simulated"):
                verify_runs += 1
                verify_fail += 0 if h.get("ok") else 1
        stage = council.next_step(t)[0]
        last = parse_time(hist[-1]["at"]) if hist else parse_time(t.meta.get("createdAt", ""))
        if stage not in ("done",) and last and last < since(7):
            hints.append(f"Task {t.id} has not moved for 7+ days (stage {stage}): finish, close or drop it.")
    lines += [f"- Tasks: **{len(tasks)}** (closed {sum(1 for t in tasks if t.meta.get('closed'))})",
              f"- By lane: {dict(lanes)} | by source: {dict(sources)}",
              f"- By stage now: {dict(stages)}",
              f"- Lead time (created -> closed): median {statistics.median(lead_days):.1f} days" if lead_days
              else "- Lead time: no closed task yet",
              f"- Review rounds per task: avg {statistics.mean(rounds):.1f}",
              f"- Verify runs: {verify_runs}, failed {verify_fail}"
              + (f" (rework rate {verify_fail / verify_runs:.0%})" if verify_runs else ""),
              f"- First-pass review approval: {first_pass}/{reviewed}"
              + (f" ({first_pass / reviewed:.0%})" if reviewed else ""),
              "- Median wait at the human gates: " + (", ".join(
                  f"{g} {statistics.median(v):.1f} h" for g, v in sorted(gate_wait.items())) or "no approval yet"), ""]
    findings = [f for t in tasks for f in t.findings() if f.get("id") != "findings.json"]
    sev = Counter(f.get("severity") for f in findings)
    status = Counter(f.get("status") for f in findings)
    caught = sum(1 for f in findings if f.get("severity") == "CRITICAL" and f.get("status") in ("fixed", "confirmed"))
    lines += ["### Findings", "",
              f"- Total {len(findings)}: {dict(sev)} | triage: {dict(status)}",
              f"- **Real CRITICAL bugs caught before release: {caught}**", ""]
    per: dict[str, Counter] = defaultdict(Counter)
    for f in findings:
        for r in f.get("reporters", []):
            per[r][f.get("status", "open")] += 1
    if per:
        lines += ["| Reviewer | Findings | Real (fixed+confirmed) | False positive | Precision |", "|---|---|---|---|---|"]
        for r, c in sorted(per.items()):
            real, fp = c["fixed"] + c["confirmed"], c["false_positive"]
            prec = f"{real / (real + fp):.0%}" if real + fp else "-"
            lines.append(f"| {r} | {sum(c.values())} | {real} | {fp} | {prec} |")
            if real + fp >= 5 and real / (real + fp) < 0.5:
                hints.append(f"Reviewer {r} is mostly noise ({prec} precision): move it later in `reviewers` "
                             "or tighten roles/critic-codex.md.")
        lines.append("")


def section_models(cutoff: str, lines: list[str], hints: list[str]) -> None:
    runs = [d for d in read_jsonl(hq.tasks_root() / "_metrics" / "model-runs.jsonl")
            if parse_time(d.get("at", "")) >= cutoff and not d.get("dry_run")]
    lines += ["## 2. Models", ""]
    if not runs:
        lines += ["No real model call logged yet (logging starts with this version).", ""]
        return
    by: dict[str, Counter] = defaultdict(Counter)
    secs: dict[str, list[int]] = defaultdict(list)
    for d in runs:
        by[d["profile"]][d["outcome"]] += 1
        if d["outcome"] == "ok":
            secs[d["profile"]].append(int(d.get("secs", 0)))
    lines += ["| Profile | Calls | OK | Quota | Rate-limited | Error | Timeout | Median time |", "|---|---|---|---|---|---|---|---|"]
    for name, c in sorted(by.items()):
        med = f"{statistics.median(secs[name]):.0f}s" if secs[name] else "-"
        lines.append(f"| {name} | {sum(c.values())} | {c['ok']} | {c['quota']} | {c['rate-limited']} | {c['error']} | {c['timeout']} | {med} |")
        if c["quota"] >= 3:
            hints.append(f"{name} hit its quota {c['quota']} times: move it later in the role chains or raise the plan.")
        if c["error"] + c["timeout"] > c["ok"] and sum(c.values()) >= 3:
            hints.append(f"{name} fails more than it succeeds: check `council doctor --live` and its logs.")
    lines.append("")


def section_skills(cutoff: str, lines: list[str], hints: list[str]) -> None:
    owners = skill_owners()
    tools = {"Claude Code": claude_skill_use(cutoff), "Codex": codex_skill_use(cutoff), "agy": agy_skill_use(cutoff)}
    names = sorted(set(owners) | {n for u in tools.values() for n in u if n in owners})
    lines += ["## 3. Skills (sessions that used each skill)", "",
              "| Skill | Owner | " + " | ".join(tools) + " | Total |", "|---|---|" + "---|" * (len(tools) + 1)]
    unused = []
    rows = []
    for n in names:
        counts = [len(tools[t].get(n, ())) for t in tools]
        rows.append((sum(counts), n, counts))
    for total, n, counts in sorted(rows, key=lambda r: (-r[0], r[1])):
        lines.append(f"| {n} | {owners.get(n, '?')} | " + " | ".join(str(c) for c in counts) + f" | {total} |")
        if total == 0 and owners.get(n, "").startswith("ai-hq"):
            unused.append(n)
    lines.append("")
    if unused:
        hints.append("Our skills never used in this window: " + ", ".join(unused) +
                     ". If they have been installed for 2+ weeks, sharpen their `description` (\"Use when ...\") "
                     "or merge/retire them; right after installing, zero is expected.")


def section_guard(cutoff: str, lines: list[str], hints: list[str]) -> None:
    events = [d for d in read_jsonl(hq.tasks_root() / "_metrics" / "guard.jsonl") if parse_time(d.get("at", "")) >= cutoff]
    lines += ["## 4. Guard hook (Claude Code)", ""]
    if not events:
        lines += ["No guard decision logged yet (logging starts with this version).", ""]
        return
    c = Counter((d["decision"], d["category"]) for d in events)
    lines += ["| Decision | Category | Count |", "|---|---|---|"]
    lines += [f"| {dec} | {cat} | {n} |" for (dec, cat), n in sorted(c.items(), key=lambda x: -x[1])]
    lines.append("")
    allowed = sum(n for (dec, _), n in c.items() if dec == "allow")
    asked = sum(n for (dec, _), n in c.items() if dec == "ask")
    if allowed or asked:
        lines += [f"Autonomy: **{allowed}** routine action(s) ran without a prompt, **{asked}** needed the user "
                  f"({asked / (allowed + asked):.0%} of protected operations).", ""]
    denies = sum(n for (dec, _), n in c.items() if dec == "deny")
    if denies:
        hints.append(f"The guard refused {denies} risky command(s): read them in the table above; if one category "
                     "repeats, add the reason to the relevant skill so agents stop trying.")


def report(days: int = 30) -> str:
    cutoff = since(days)
    lines = [f"# AI effectiveness report ({hq.now()[:10]}, last {days} days)", ""]
    hints: list[str] = []
    for fn in (section_tasks, section_models, section_skills, section_guard):
        try:
            fn(cutoff, lines, hints)
        except Exception as e:  # one broken source must not hide the others
            lines += [f"(section {fn.__name__} failed: {e})", ""]
    lines += ["## 5. Suggestions", ""]
    lines += [f"- {h}" for h in hints] or ["- Nothing stands out yet. Measure again after a few tasks."]
    lines += ["", "How to read it: precision = real bugs / (real + false positives) after `council triage`. "
              "Triage every finding, otherwise the numbers stay empty."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=30)
    print(report(ap.parse_args().days))

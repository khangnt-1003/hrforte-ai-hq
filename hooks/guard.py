#!/usr/bin/env python3
"""Claude Code hooks that turn the _ai-hq safety rules into real checks.

  guard.py pretooluse    (PreToolUse, matcher "Bash")  -> allow / ask / deny a shell command
  guard.py sessionstart  (SessionStart)                -> warn about risky repo state at session start

Autonomy policy (the user's decision, 2026-12-16): routine work runs without asking; the user is asked only when
a change can alter existing behaviour or is hard to undo. Settings: config/repos.json "autonomy".

Rules (most severe wins when a command line has several parts):
  DENY  merging/pulling/rebasing a deployment/* branch INTO another branch (one-way deploy)
  DENY  pushing to develop/main/master/production directly (company repos; other repos: ask)
  DENY  push, or deploy, of a branch tracked by a council task whose release gate is not APPROVED for the exact
        commit (checked for the source branch, the destination branch and every branch merged into deployment/*)
  DENY  reading .env / .env.* / *.env / *.pem / key files through the shell (readers, interpreters, copies, `<`)
  ALLOW commit / push of a feature or release branch, `gh pr create`                         (routine)
  ALLOW deploy merge + push to deployment/{dev,mia,map-stag} when the change is small and mostly additive
        (hqlib.change_risk finds no reason), or when Council Gate #2 approved exactly that code
  ASK   deploy whose change is risky: migrations/entities/auth/payroll/dependencies/CI paths, deleted files,
        many existing lines rewritten, very large; merge conflicts resolved by the AI; direct commits on a
        deployment branch; any other deployment env; force push; gh pr merge/close;
        council approve / confirm-brief; destructive git (reset --hard, clean -f, branch -D, push --delete);
        DB migrations / seeds / HRForte.DbTool
  ASK   anything that mentions those operations but cannot be parsed with certainty
        (bash -c, eval, $(...), backticks, git aliases that run shell, broken quoting)
  The same rules apply to the company deploy script (.agents/skills/deploy/deploy.sh commit|merge|push|resolve-done).
  (no output) anything else -> normal Claude Code permission flow

If the guard itself fails while judging a protected operation it ASKS; it never silently allows.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import hqlib as hq  # noqa: E402

RANK = {"allow": 0, "ask": 1, "deny": 2}
# Commands that would print a file's content into the model's context.
READERS = {"cat", "less", "more", "head", "tail", "bat", "grep", "rg", "sed", "awk", "strings",
           "xxd", "hexdump", "base64", "nl", "sort", "uniq", "diff", "jq", "yq", "type", "Get-Content", "od",
           # interpreters and tools that can print, send or copy a file
           "python", "python3", "node", "ruby", "perl", "php", "deno", "bun", "source", ".", "openssl",
           "curl", "wget", "nc", "tar", "zip", "gzip", "dd", "tee", "vi", "vim", "view", "nano", "code"}
COPIERS = {"cp", "mv", "scp", "rsync", "install", "ln"}  # only their sources are checked (`cp .env.example .env` is fine)
GIT_READERS = {"show", "diff", "blame", "cat-file", "grep", "log", "archive"}
SECRET_MENTION = re.compile(r"[\w./~-]*(?:\.env(?:\.[\w-]+)?|\.(?:env|pem|key|p12|pfx|keystore)|"
                            r"id_(?:rsa|ed25519|ecdsa|dsa)(?!\.pub))(?![\w-])")
# Segments that may sit next to a routine (auto-allowed) command without hiding anything dangerous.
BENIGN_PROGS = {"echo", "printf", "true", "pwd", "ls", "sleep", "date", "wc", "which", "test", "[", "basename",
                "dirname", "realpath", "head", "tail", "grep", "rg", "sort", "uniq", "cut", "tr", "jq"}
GIT_BENIGN = {"add", "status", "diff", "log", "show", "fetch", "rev-parse", "rev-list", "ls-files", "merge-base",
              "remote", "describe", "shortlog", "blame", "grep", "for-each-ref", "show-ref", "cat-file", "tag"}
DEPLOY_SH_BENIGN = {"status", "stage", "conflicts", "save-start", "restore-start", "sync-develop", "abort"}
WRAPPERS = {"sudo", "time", "command", "exec", "nohup", "nice", "env", "xargs", "caffeinate", "timeout"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "pwsh", "powershell", "cmd"}
MIGRATION = re.compile(r"(migration:run|migration:revert|schema:sync|schema:drop|db:seed|seed:run|"
                       r"HRForte\.DbTool|dotnet\s+ef\s+database\s+update|typeorm\s+migration:run)")
# Fail-safe: if a line mentions one of these and the parser reached no decision, ask.
SENSITIVE = re.compile(r"\bgit\b[^\n]*\b(commit|push|merge|pull|rebase|cherry-pick|reset|clean|branch|stash)(?![\w-])|"
                       r"\bgh\s+pr\b|\bcouncil\b[^\n]*\b(approve|confirm-brief)\b|deployment/|"
                       r"deploy\.sh\b[^\n]*\b(commit|merge|push|resolve-done)\b")
# git options that take a separate value, per subcommand (so values are not mistaken for branches).
VALUE_OPTS = {
    "merge": {"-m", "-F", "-s", "-X", "--strategy", "--strategy-option", "--message", "--file", "--into-name", "-S", "--gpg-sign"},
    "pull": {"-s", "-X", "--strategy", "--strategy-option", "--depth", "--upload-pack", "-o", "--server-option"},
    "rebase": {"-s", "-X", "--strategy", "--strategy-option", "--onto", "-x", "--exec"},
    "cherry-pick": {"-m", "--mainline", "-s", "-X", "--strategy", "--strategy-option"},
    "checkout": {"-b", "-B", "--orphan", "--conflict", "-t", "--track"},
    "switch": {"-c", "-C", "--orphan", "--conflict", "-t", "--track"},
    "push": {"-o", "--push-option", "--repo", "--receive-pack", "--exec"},
    "commit": {"-m", "-F", "-C", "-c", "--message", "--file", "--author", "--date", "--fixup", "--squash"},
}


def cfg() -> dict:
    try:
        return hq.load_config()
    except Exception:  # broken config: strictest defaults, nothing is routine
        return {"protected_branches": ["develop", "main", "master", "production"],
                "deployment_branch_prefix": "deployment/", "repos": {},
                "autonomy": {"auto_commit": False, "auto_push": False, "auto_pr_create": False, "auto_deploy_envs": []}}


def is_company_repo(cwd: Path, c: dict) -> bool:
    return (hq.canonical_repo_name(cwd) or "") in c.get("repos", {})


def secret_in(arg: str) -> str | None:
    """A secret file named by this argument (also inside `@.env`, `<.env`, `HEAD:.env` or inline code)."""
    for m in SECRET_MENTION.finditer(arg):
        if hq.is_secret_path(m.group(0)):
            return m.group(0)
    return None


class Unparseable(Exception):
    pass


class ShellAlias(Unparseable):
    """A git alias starting with '!' runs arbitrary shell: always ask."""


# --------------------------------------------------------------------------- command splitting

HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")


class HeredocScript(Exception):
    """A here-document fed to an interpreter mentions git/PR/deploy operations: the guard cannot judge it."""


class HeredocSecret(Exception):
    """A here-document script names a secret file."""


def strip_heredocs(command: str) -> str:
    """Drop here-document bodies, which are data for the program, not shell commands (`python3 - <<EOF`,
    `git commit -F - <<EOF`). A body fed to a shell (`bash <<EOF`) stays and is checked line by line.
    A body fed to an interpreter that mentions git/PR/deploy operations raises HeredocScript (-> ask)."""
    lines, out, i = command.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        m = HEREDOC.search(line)
        i += 1
        if not m:
            continue
        head = re.split(r"[;&|(]", line[:m.start()])[-1].split()
        prog = os.path.basename(unwrap(head)[0]) if unwrap(head) else ""
        body = []
        while i < len(lines) and (lines[i].lstrip("\t") if m.group(1) else lines[i]) != m.group(3):
            body.append(lines[i])
            i += 1
        i += 1  # the terminator line
        text = "\n".join(body)
        if prog in SHELLS or prog == "eval":
            out.extend(body)
        elif prog in READERS and any(secret_in(x) for x in re.split(r"[\s'\"(),;]+", text)):
            raise HeredocSecret(f"the here-document script for '{prog}' names a secret file")
        elif prog != "git" and SENSITIVE.search(text):
            raise HeredocScript(f"a here-document script for '{prog or '?'}' mentions git/PR/deploy operations")
    return "\n".join(out)


def split_segments(command: str) -> list[list[str]]:
    """Split a shell command into simple commands (on newlines, ; && || | & and parentheses).

    Each line is lexed on its own and comments are kept, so `#` can never hide a command
    (a git command inside a comment just makes the guard ask).
    Raises Unparseable on broken quoting.
    """
    segs: list[list[str]] = []
    for line in strip_heredocs(command).splitlines():
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|()")
            lexer.whitespace_split = True
            lexer.commenters = ""  # comments are not stripped: a '#' trick must never hide a command
            tokens = list(lexer)
        except ValueError as e:
            raise Unparseable(str(e))
        cur: list[str] = []
        for tok in tokens:
            if tok and set(tok) <= set(";&|()"):
                if cur:
                    segs.append(cur)
                cur = []
            else:
                cur.append(tok)
        if cur:
            segs.append(cur)
    return segs


def unwrap(tokens: list[str]) -> list[str]:
    """Drop env assignments and wrappers (sudo, env, time, xargs, timeout 5, ...)."""
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            i += 1
        elif os.path.basename(t) in WRAPPERS:
            i += 1
            while i < len(tokens) and (tokens[i].startswith("-") or re.match(r"^\d+[smh]?$", tokens[i])):
                i += 1
        else:
            break
    return tokens[i:]


def parse_git(tokens: list[str], cwd: Path) -> tuple[str, list[str], Path]:
    """git [-C dir] [-c k=v] [--no-pager] <sub> args -> (sub, args, effective cwd). Resolves aliases."""
    i = 1
    while i < len(tokens):
        t = tokens[i]
        if t == "-C" and i + 1 < len(tokens):
            cwd = (cwd / os.path.expanduser(tokens[i + 1])).resolve()
            i += 2
        elif t in ("-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(tokens):
            i += 2
        elif t.startswith("-"):
            i += 1
        else:
            sub, args = t, tokens[i + 1:]
            alias = hq.git(cwd, "config", "--get", f"alias.{sub}") if hq.is_git_repo(cwd) else ""
            if alias:
                if alias.startswith("!"):
                    raise ShellAlias(f"git alias '{sub}' runs a shell command: {alias[1:]}")
                expanded = shlex.split(alias)
                sub, args = expanded[0], expanded[1:] + args
            return sub, args, cwd
    return "", [], cwd


def split_args(sub: str, args: list[str]) -> tuple[list[str], list[str], list[str]]:
    """(flags, positional, after_double_dash) with option values removed from positionals."""
    takes_value = VALUE_OPTS.get(sub, set())
    flags, pos, rest = [], [], []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            rest = args[i + 1:]
            break
        if a.startswith("-"):
            flags.append(a)
            if a in takes_value and i + 1 < len(args):
                i += 1  # skip the option's value
        else:
            pos.append(a)
        i += 1
    return flags, pos, rest


# --------------------------------------------------------------------------- rules

def bare(name: str) -> str:
    return re.sub(r"^\+?(refs/heads/|refs/remotes/)?(origin/)?", "", name)


def is_deploy_branch(name: str, c: dict) -> bool:
    return bare(name).startswith(c["deployment_branch_prefix"])


def release_gate_block(cwd: Path, branch: str, rev: str) -> str | None:
    """Reason to refuse push/deploy of `rev` if a council task tracks this branch and Gate #2 does not
    cover exactly that commit. Raises on lookup failure (the caller then asks)."""
    repo_name = hq.canonical_repo_name(cwd)
    if not repo_name or not branch:
        return None
    for t in hq.tasks_tracking(repo_name, branch):
        if t.corrupt:
            raise RuntimeError(f"council task {t.id} has a corrupt meta.json")
        fp = hq.code_fingerprint(cwd, t.base, rev=rev)
        state = t.gate_state("release", code_override={repo_name: fp})
        if state != "APPROVED":
            return (f"Council task {t.id} tracks {repo_name}@{branch}; its release gate is {state} for the commit "
                    f"being pushed ({rev}). Commit exactly the reviewed code, then `council next --task-id {t.id}`.")
    return None


def push_targets(cwd: Path, remote: str | None, refspecs: list[str], branch: str) -> list[tuple[str, str]]:
    """[(source rev, destination branch)] a push would update."""
    if refspecs:
        out = []
        for r in refspecs:
            src, _, dst = r.lstrip("+").partition(":")
            src = src or "HEAD"
            src = branch if src == "HEAD" else src
            out.append((src, bare(dst or src)))
        return out
    # No refspec: honour remote.<name>.push, else the branch's configured push destination.
    rname = remote or hq.git(cwd, "config", "--get", f"branch.{branch}.pushRemote") or \
        hq.git(cwd, "config", "--get", "remote.pushDefault") or hq.git(cwd, "config", "--get", f"branch.{branch}.remote") or "origin"
    configured = hq.git(cwd, "config", "--get-all", f"remote.{rname}.push")
    if configured:
        return push_targets(cwd, rname, configured.splitlines(), branch)
    dest = hq.git(cwd, "rev-parse", "--abbrev-ref", f"{branch}@{{push}}") if branch else ""
    return [(branch or "HEAD", bare(dest.split("/", 1)[1] if "/" in dest else (dest or branch)))]


def gate_approved(cwd: Path, branch: str, rev: str) -> bool:
    """A council task tracks `branch` and its Gate #2 approved exactly the code at `rev` (the user already decided)."""
    repo_name = hq.canonical_repo_name(cwd)
    tasks = hq.tasks_tracking(repo_name, branch) if repo_name and branch else []
    if not tasks or any(t.corrupt for t in tasks):
        return False
    return all(t.gate_state("release", code_override={repo_name: hq.code_fingerprint(cwd, t.base, rev=rev)})
               == "APPROVED" for t in tasks)


class GateBlocked(Exception):
    """A council task owns the code being shipped and its Gate #2 does not cover it."""


def tasks_owning(cwd: Path, rev: str) -> list:
    """Open council tasks of this repo whose release branch (local or origin) contains commit `rev`, where `rev` is
    not already in the task's base branch. Works with commit ids, which is what a deployment branch records."""
    repo_name = hq.canonical_repo_name(cwd)
    sha = hq.git(cwd, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if not repo_name or not sha:
        return []
    is_anc = lambda a, b: hq.run(["git", "-C", str(cwd), "merge-base", "--is-ancestor", a, b]).returncode == 0
    out = []
    for t in hq.all_tasks():
        if t.corrupt:
            raise RuntimeError(f"council task {t.id} has a corrupt meta.json")
        branch = t.meta.get("branches", {}).get(repo_name)
        if t.meta.get("closed") or repo_name not in t.repos or not branch:
            continue
        base = hq.resolve_base(cwd, t.base)
        if base and is_anc(sha, base):
            continue
        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
            tip = hq.git(cwd, "rev-parse", "--verify", "--quiet", ref)
            if tip and (tip == sha or is_anc(sha, tip)):
                out.append(t)
                break
    return out


def ship_reasons(cwd: Path, rev: str, c: dict, judged: set | None = None) -> list[str]:
    """Why shipping commit `rev` needs the user ([] = routine). If a council task owns it, its Gate #2 decides:
    approved for exactly this code = the user's consent ([]); otherwise GateBlocked (refuse).
    `judged` collects task ids already judged on a newer commit of the same push (older states are skipped)."""
    repo_name = hq.canonical_repo_name(cwd)
    tasks = tasks_owning(cwd, rev)
    if judged is not None and tasks and all(t.id in judged for t in tasks):
        return []
    for t in tasks:
        if judged is not None:
            judged.add(t.id)
        state = t.gate_state("release", code_override={repo_name: hq.code_fingerprint(cwd, t.base, rev=rev)})
        if state != "APPROVED":
            raise GateBlocked(f"Council task {t.id} owns {rev[:12]} and its release gate is {state} for that code. "
                              f"`council next --task-id {t.id}`.")
    if tasks:
        return []
    try:
        return hq.change_risk(cwd, rev, c.get("default_base", "develop"), repo_name)
    except Exception as e:  # cannot judge -> not routine
        return [f"cannot assess the change ({e})"]


def merging(cwd: Path) -> bool:
    return bool(hq.git(cwd, "rev-parse", "--verify", "--quiet", "MERGE_HEAD"))


def deploy_env_is_routine(branch: str, c: dict) -> bool:
    envs = hq.autonomy(c).get("auto_deploy_envs", [])
    return bare(branch) in {c["deployment_branch_prefix"] + e for e in envs}


def deploy_merge(cwd: Path, c: dict, dst: str, sources: list[str]) -> tuple[str, str]:
    """Merging release branch(es) into a deployment branch."""
    for s in sources:
        reason = release_gate_block(cwd, bare(s), s)
        if reason:
            return "deny", "Deploy blocked. " + reason
    if not sources:
        return "ask", f"DEPLOY: merge into {dst} without a named source branch: the user confirms."
    if not deploy_env_is_routine(dst, c):
        return "ask", f"DEPLOY into {dst}: not a routine environment (autonomy.auto_deploy_envs). The user confirms."
    try:
        reasons = [f"{s}: {r}" for s in sources for r in ship_reasons(cwd, s, c)]
    except GateBlocked as e:
        return "deny", "Deploy blocked. " + str(e)
    if reasons:
        return "ask", f"DEPLOY {', '.join(sources)} -> {dst} may change existing behaviour: " + "; ".join(reasons)
    return "allow", f"routine DEPLOY {', '.join(sources)} -> {dst}: small, mostly additive change (autonomy policy)."


def deploy_push(cwd: Path, c: dict, remote: str, src: str, dst: str) -> tuple[str, str]:
    """Pushing a deployment branch: routine only if every new commit is a clean merge of a routine branch."""
    if not deploy_env_is_routine(dst, c):
        return "ask", f"DEPLOY push to {dst}: not a routine environment (autonomy.auto_deploy_envs). The user confirms."
    if not hq.git(cwd, "rev-parse", "--verify", "--quiet", src):
        return "ask", f"DEPLOY push to {dst}: cannot resolve '{src}' here. The user confirms."
    remote_ref = f"refs/remotes/{remote}/{dst}"
    if not hq.git(cwd, "rev-parse", "--verify", "--quiet", remote_ref):
        return "ask", f"DEPLOY push to {dst}: {remote}/{dst} is unknown here (first push or not fetched). The user confirms."
    lines = hq.git(cwd, "rev-list", "--first-parent", "--parents", f"{remote_ref}..{src}").splitlines()
    reasons: list[str] = []
    ff_checked = False
    judged: set[str] = set()
    prefix = c["deployment_branch_prefix"]
    try:
        for line in lines:
            sha, *parents = line.split()
            if len(parents) < 2:
                # Fast-forward merge (`git merge <release>` without --no-ff) or a direct commit on the deploy branch?
                owners = [r for r in hq.git(cwd, "for-each-ref", "--contains", sha, "--format=%(refname:short)",
                                            "refs/heads", "refs/remotes").splitlines()
                          if r and not bare(r).startswith(prefix) and not r.endswith("/HEAD")]
                if not owners:
                    reasons.append(f"{sha[:9]} is a direct commit on the deployment branch, not a merge")
                elif tasks_owning(cwd, sha):
                    reasons += [f"{sha[:9]} ({owners[0]}): {r}" for r in ship_reasons(cwd, sha, c, judged)]
                elif not ff_checked:  # newest fast-forwarded commit carries the whole change: judge it once
                    ff_checked = True
                    reasons += [f"{sha[:9]} ({owners[0]}): {r}" for r in ship_reasons(cwd, sha, c)]
                continue
            # What a plain merge would produce (exit 1 = conflicts; its tree then has conflict markers).
            mt = hq.run(["git", "-C", str(cwd), "merge-tree", "--write-tree", parents[0], parents[1]])
            clean = mt.stdout.split("\n", 1)[0].strip() if mt.returncode in (0, 1) else ""
            if mt.returncode == 1 or (clean and clean != hq.git(cwd, "rev-parse", f"{sha}^{{tree}}")):
                reasons.append(f"merge {sha[:9]} contains a hand/AI conflict resolution")
            reasons += [f"{parents[1][:9]}: {r}" for r in ship_reasons(cwd, parents[1], c, judged)]
    except GateBlocked as e:
        return "deny", "Deploy blocked. " + str(e)
    if reasons:
        return "ask", f"DEPLOY push to {dst} needs your confirmation: " + "; ".join(reasons)
    return "allow", f"routine DEPLOY push to {dst} ({len(lines)} new commit(s), clean merges of routine changes)."


def check_git(sub: str, args: list[str], cwd: Path, c: dict, branch: str) -> tuple[str, str] | None:
    """`branch` is the branch the command will run on (tracks an earlier `git checkout` in the same line)."""
    flags, pos, rest = split_args(sub, args)
    pol = hq.autonomy(c)
    protected = set(c["protected_branches"])

    if sub == "commit":
        if is_deploy_branch(branch, c):
            if merging(cwd):
                return "ask", f"DEPLOY: committing a merge-conflict resolution on {branch}. The user confirms."
            return "ask", f"Direct commit on deployment branch {branch}: code belongs on the release branch. The user confirms."
        if merging(cwd):
            return "ask", f"git commit of a merge-conflict resolution on '{branch or '?'}': the user confirms."
        if not branch or branch in protected or not pol.get("auto_commit"):
            return "ask", f"git commit on '{branch or 'detached HEAD'}': the user confirms."
        return "allow", f"routine commit on {branch} (autonomy policy)."

    if sub in ("merge", "pull", "rebase", "cherry-pick"):
        sources = pos[1:] if sub == "pull" else pos
        if any(is_deploy_branch(s, c) for s in sources) and not is_deploy_branch(branch, c):
            return "deny", (f"Refused: {sub} from a deployment branch into '{branch}'. Deploy is one-way: "
                            "release branch -> deployment/*. Bring updates from develop instead.")
        if sub == "rebase" and is_deploy_branch(branch, c):
            return "deny", "Refused: never rebase a deployment branch."
        if not is_deploy_branch(branch, c):
            return None
        if sub == "pull" and all(bare(s) == bare(branch) for s in sources):
            return "allow", f"updating {branch} from its own remote."
        if sub == "cherry-pick":
            return "ask", f"DEPLOY: cherry-pick into {branch}. The user confirms."
        return deploy_merge(cwd, c, branch, sources)

    if sub == "push":
        remote = pos[0] if pos else None
        if "--delete" in flags or "-d" in flags or any(r.startswith(":") for r in pos[1:]):
            return "ask", "git push --delete: deleting a remote branch needs the user's confirmation."
        if "--all" in flags or "--mirror" in flags:
            return "ask", "git push --all/--mirror pushes many branches: the user confirms."
        targets = push_targets(cwd, remote, pos[1:], branch)
        bad = [d for _, d in targets if d in protected]
        if bad:
            if is_company_repo(cwd, c):
                return "deny", f"Refused: direct push to {', '.join(bad)}. Open a PR instead."
            return "ask", f"push to {', '.join(bad)} of a non-company repo: the user confirms."
        for src, dst in targets:
            for b in {bare(src), dst} - {""}:
                if not is_deploy_branch(b, c):
                    reason = release_gate_block(cwd, b, src)
                    if reason:
                        return "deny", reason
        force = any(f in ("-f", "--force", "--force-with-lease", "--force-if-includes") for f in flags) or \
            any(r.startswith("+") for r in pos[1:])
        if force:
            return "ask", f"FORCE push to {', '.join(d for _, d in targets)}: rewrites remote history. The user confirms."
        worst: tuple[str, str] | None = None
        for src, dst in targets:
            if is_deploy_branch(dst, c):
                r = deploy_push(cwd, c, remote or "origin", src, dst)
            elif pol.get("auto_push"):
                r = ("allow", f"routine push of {dst} (autonomy policy).")
            else:
                r = ("ask", f"git push to {dst}: the user confirms.")
            if worst is None or RANK[r[0]] > RANK[worst[0]]:
                worst = r
        return worst

    if sub in ("checkout", "switch"):
        target = new_branch(sub, args)
        if target and is_deploy_branch(target, c):
            reason = release_gate_block(cwd, branch, "HEAD")
            if reason:
                return "deny", "Starting a deploy is blocked. " + reason
        return None

    if sub == "reset" and "--hard" in flags:
        return "ask", "git reset --hard discards work: the user confirms."
    if sub == "clean" and any(f.startswith("-") and "f" in f for f in flags):
        return "ask", "git clean -f deletes untracked files: the user confirms."
    if sub == "branch" and any(f in ("-D", "--delete", "-d") for f in flags):
        return "ask", "Deleting a branch: the user confirms."
    if sub == "stash" and pos[:1] in (["drop"], ["clear"]):
        return "ask", "Dropping stashes: the user confirms."
    if sub == "update-ref" or (sub == "symbolic-ref" and pos):
        return "ask", f"git {sub} rewrites refs: the user confirms."
    return None


def new_branch(sub: str, args: list[str]) -> str | None:
    """Branch a checkout/switch moves to, or None if it only restores files."""
    creators = {"-b", "-B", "--orphan"} if sub == "checkout" else {"-c", "-C", "--orphan"}
    for i, a in enumerate(args):
        if a in creators and i + 1 < len(args):
            return args[i + 1]
    flags, pos, rest = split_args(sub, args)
    if rest or "--" in args and not pos:
        return None  # `git checkout -- file` restores files
    if not pos:
        return None
    if sub == "checkout" and len(pos) > 1:
        return None  # `git checkout <rev> <paths>`
    return pos[0]


def check_deploy_script(args: list[str], cwd: Path, c: dict, branches: dict) -> tuple[str, str] | None:
    """The company deploy skill's script runs git for the agent: judge it like the git commands it runs."""
    key = str(cwd)
    if key not in branches:
        branches[key] = hq.current_branch(cwd) if hq.is_git_repo(cwd) else ""
    sub = args[0] if args else ""
    if sub == "commit":
        return check_git("commit", ["-m", "msg"], cwd, c, branches[key])
    if sub == "resolve-done":
        return "ask", "deploy.sh resolve-done commits a merge-conflict resolution chosen by the AI. The user confirms."
    if sub == "merge" and len(args) >= 3:
        src, dst = args[1], args[2]
        branches[key] = bare(dst)
        return check_git("merge", [src], cwd, c, bare(dst))
    if sub == "push":
        worst = None
        for b in args[1:]:
            r = check_git("push", ["origin", b], cwd, c, b)
            if r and (worst is None or RANK[r[0]] > RANK[worst[0]]):
                worst = r
        return worst
    if sub == "sync-develop":
        branches[key] = "develop"
    return None


def check_segment(tokens: list[str], cwd: Path, c: dict, branches: dict, depth: int) -> tuple[str, str] | None:
    """`branches` maps a checkout dir -> the branch it is on at this point of the command line."""
    tokens = unwrap(tokens)
    if not tokens:
        return None
    prog = os.path.basename(tokens[0])
    if prog in SHELLS:  # `bash [-e -x ...] path/deploy.sh ...`
        i = 1
        while i < len(tokens) and tokens[i].startswith("-") and tokens[i] not in ("-c", "-Command", "/c"):
            i += 1
        if i < len(tokens) and os.path.basename(tokens[i]) == "deploy.sh":
            tokens, prog = tokens[i:], "deploy.sh"
    if prog == "deploy.sh":
        return check_deploy_script(tokens[1:], cwd, c, branches)

    if prog in SHELLS or prog == "eval":
        inner = None
        if prog == "eval":
            inner = " ".join(tokens[1:])
        elif "-c" in tokens:
            idx = tokens.index("-c")
            inner = tokens[idx + 1] if idx + 1 < len(tokens) else ""
        elif "-Command" in tokens or "/c" in tokens:
            idx = tokens.index("-Command") if "-Command" in tokens else tokens.index("/c")
            inner = " ".join(tokens[idx + 1:])
        if inner is not None:
            if depth > 3:
                raise Unparseable("nested shells")
            return decide_line(inner, cwd, c, branches, depth + 1)

    # Secrets: `< .env` with any program; readers/interpreters/senders naming a secret; copies of a secret.
    for i, arg in enumerate(tokens[1:], 1):
        if (arg == "<" and i + 1 < len(tokens) and secret_in(tokens[i + 1])) or (arg.startswith("<") and secret_in(arg)):
            return "deny", "Refused: redirecting a secret file into a command. Ask the user for the specific value instead."
    checked = tokens[1:-1] if prog in COPIERS else tokens[1:] if prog in READERS else []
    if prog == "git" and len(tokens) > 1 and any(t in GIT_READERS for t in tokens[1:3]):
        checked = tokens[2:]
    for arg in checked:
        hit = secret_in(arg)
        if hit:
            return "deny", f"Refused: reading secret file '{hit}'. Ask the user for the specific value instead."

    if prog == "git":
        sub, args, gcwd = parse_git(tokens, cwd)
        key = str(gcwd)
        if key not in branches:
            branches[key] = hq.current_branch(gcwd) if hq.is_git_repo(gcwd) else ""
        result = check_git(sub, args, gcwd, c, branches[key])
        if sub in ("checkout", "switch"):
            target = new_branch(sub, args)
            if target:
                branches[key] = bare(target)
        return result

    if prog == "gh" and len(tokens) >= 3 and tokens[1] == "pr":
        if tokens[2] in ("create", "ready", "edit", "comment"):
            if hq.autonomy(c).get("auto_pr_create"):
                return "allow", f"routine gh pr {tokens[2]} (autonomy policy; merging a PR still asks)."
            return "ask", f"gh pr {tokens[2]}: the user confirms PR actions."
        if tokens[2] in ("merge", "close"):
            return "ask", f"gh pr {tokens[2]}: the user confirms."

    joined = " ".join(tokens)
    if re.search(r"council(\.py|\.sh|\.ps1)?\b", joined) and re.search(r"\b(approve|confirm-brief)\b", joined):
        return "ask", "Gate approval / brief confirmation is the user's decision, not the agent's. The user must confirm."
    if MIGRATION.search(joined):
        return "ask", "DB migration/seed: never against shared/staging/prod DB. The user confirms the target DB."
    return None


REDIRECT = re.compile(r"(\d*|&)>>?(.*)")


def quiet_redirects(tokens: list[str]) -> bool:
    """No output redirection except to /dev/null or between descriptors, and no command substitution.
    `echo x >> ~/.zshrc` or `git commit -m x > file` writes a file: never part of an auto-allowed line."""
    for i, tok in enumerate(tokens):
        if "`" in tok or "$(" in tok or "<(" in tok or ">(" in tok:
            return False
        if ">" in tok:
            m = REDIRECT.fullmatch(tok)
            if not m:
                return False
            target = m.group(2) or (tokens[i + 1] if i + 1 < len(tokens) else "")
            # "" = `2>&1` (split on '&' into "2>" + "1"); "&2" = `>&2`
            if target not in ("", "/dev/null") and not re.fullmatch(r"&\d", target):
                return False
    return True


def benign(tokens: list[str], cwd: Path) -> bool:
    """A segment that changes nothing important, so it may share a line with an auto-allowed command."""
    if not quiet_redirects(tokens):
        return False
    tokens = unwrap(tokens)
    if not tokens or all(t.isdigit() for t in tokens):  # "1" left over from splitting `2>&1` on '&'
        return True
    prog = os.path.basename(tokens[0])
    if prog in BENIGN_PROGS:
        return True
    if prog == "deploy.sh":
        return len(tokens) > 1 and tokens[1] in DEPLOY_SH_BENIGN
    if prog == "gh":
        return len(tokens) > 2 and tokens[1] == "pr" and tokens[2] in ("view", "list", "status", "checks", "diff")
    if prog == "git":
        try:
            sub, args, _ = parse_git(tokens, cwd)
        except Unparseable:
            return False
        if sub in GIT_BENIGN:
            return not (sub in ("tag", "remote") and any(a in ("-d", "--delete", "remove", "rm", "set-url") for a in args))
        if sub in ("checkout", "switch"):  # moving to a branch keeps local changes; restoring files discards them
            return bool(new_branch(sub, args)) and not any(a in ("-f", "--force", "--discard-changes") for a in args)
    return False


def decide_line(command: str, cwd: Path, c: dict, branches: dict, depth: int = 0) -> tuple[str, str] | None:
    """Most severe decision of all segments. An "allow" is only returned when every other segment is known to be
    harmless: `rm -rf x && git commit` must not be auto-approved as a whole (it goes to the normal permission flow)."""
    best: tuple[str, str] | None = None
    unknown = False
    seg_cwd = cwd
    for seg in split_segments(command):
        if not quiet_redirects(seg):  # checked before any special case (cd included)
            unknown = True
        if seg and seg[0] == "cd":
            target = seg[1] if len(seg) > 1 else "~"
            seg_cwd = (seg_cwd / os.path.expanduser(target)).resolve()
            continue
        r = check_segment(seg, seg_cwd, c, branches, depth)
        if r is None and not benign(seg, seg_cwd):
            unknown = True
        if r and (best is None or RANK[r[0]] > RANK[best[0]]):
            best = r
    if best and best[0] == "allow" and unknown:
        return None
    return best


def decide(command: str, cwd: Path) -> tuple[str, str] | None:
    c = cfg()
    try:
        best = decide_line(command, cwd, c, {})
    except ShellAlias as e:
        return "ask", f"{e}. The user confirms."
    except HeredocSecret as e:
        return "deny", f"Refused: {e}. Ask the user for the specific value instead."
    except HeredocScript as e:
        return "ask", f"Could not analyse this command safely ({e}). The user confirms."
    except Unparseable as e:
        if SENSITIVE.search(command):
            return "ask", f"Could not analyse this command safely ({e}); it touches git/PR/gates, so the user confirms."
        return None
    except Exception as e:  # the guard failed while judging: never silently allow a protected operation
        if SENSITIVE.search(command):
            return "ask", f"Guard error ({e}); the user confirms this git/PR/gate command."
        return None
    if best is None and (SENSITIVE.search(command) and re.search(r"\$\(|`|\beval\b|\bsource\b", command)):
        return "ask", "Command substitution around a git/PR/gate command: the user confirms."
    return best


# --------------------------------------------------------------------------- hook entrypoints

CATEGORIES = [  # (keyword in the reason, category) for the decision log: first match wins
    ("one-way", "reverse-deploy"), ("direct push", "protected-push"), ("release gate", "release-gate"),
    ("Starting a deploy", "release-gate"), ("secret", "secret-read"), ("conflict resolution", "conflict"),
    ("FORCE", "force-push"), ("DEPLOY", "deploy"),
    ("push", "push"), ("commit", "commit"), ("gh pr", "pull-request"), ("approval", "gate-approval"),
    ("migration", "migration"), ("analyse", "unparseable"), ("alias", "unparseable"), ("substitution", "unparseable"),
    ("Guard error", "guard-error"), ("internal error", "guard-error"), ("reset --hard", "destructive"),
    ("clean -f", "destructive"), ("Deleting", "destructive"), ("stash", "destructive"), ("rewrites refs", "destructive"),
    ("--all/--mirror", "push"),
]


def log_decision(decision: str, reason: str, cwd: Path) -> None:
    """Append {time, decision, category, repo} to tasks/_metrics/guard.jsonl. Never the command (may hold secrets)."""
    try:
        cat = next((c for k, c in CATEGORIES if k in reason), "other")
        line = json.dumps({"at": hq.now(), "decision": decision, "category": cat,
                           "repo": hq.canonical_repo_name(cwd) or cwd.name})
        f = hq.tasks_root() / "_metrics" / "guard.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass  # metrics must never break the hook


def pretooluse(payload: dict) -> dict | None:
    if payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command", "")
    cwd = Path(payload.get("cwd") or os.getcwd())
    r = decide(command, cwd)
    if not r:
        return None
    decision, reason = r
    if payload.get("_log", True):
        log_decision(decision, reason, cwd)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                   "permissionDecisionReason": f"[_ai-hq guard] {reason}"}}


def sessionstart(payload: dict) -> dict | None:
    cwd = Path(payload.get("cwd") or os.getcwd())
    if not hq.is_git_repo(cwd):
        return None
    c = cfg()
    notes = []
    branch = hq.current_branch(cwd)
    if is_deploy_branch(branch, c):
        notes.append(f"WARNING: this checkout is on '{branch}'. Do not code or commit here; check out the release "
                     "branch first (deploy is one-way and must end back on the release branch).")
    name = hq.canonical_repo_name(cwd)
    for t in hq.all_tasks():
        if t.corrupt:
            notes.append(f"Council task {t.id} has a corrupt meta.json: push/deploy commands will ask.")
            continue
        if t.meta.get("closed") or name not in t.repos:
            continue
        try:
            import council  # lazy: only when a task exists
            stage, todo = council.next_step(t)
        except Exception:
            stage, todo = "?", f"council next --task-id {t.id}"
        notes.append(f"Council task {t.id} ({t.meta.get('title', '')}) covers this repo: stage {stage}. Next: {todo}")
    notes.append("House rule (autonomy policy): routine commit, push of feature/release branches, PR creation and deploys "
                 "to deployment/dev|mia|map-stag run without asking. The guard asks the user when a deploy can change "
                 "existing behaviour (sensitive paths, deleted files, many rewritten lines, AI conflict resolution) and "
                 "for gates, migrations, PR merges, force push and destructive git. Protected branches and reverse "
                 "deploys are refused. Report what you shipped in your summary.")
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(notes)}}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "pretooluse"
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        out = pretooluse(payload) if mode == "pretooluse" else sessionstart(payload)
    except Exception as e:  # last resort: never break the session; ask if it looked sensitive
        command = str((payload.get("tool_input") or {}).get("command", ""))
        if mode == "pretooluse" and SENSITIVE.search(command):
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                          "permissionDecisionReason": f"[_ai-hq guard] internal error ({e}); please confirm."}}
        else:
            print(f"[_ai-hq guard] internal error ignored: {e}", file=sys.stderr)
            return 0
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

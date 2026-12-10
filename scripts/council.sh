#!/usr/bin/env bash
# HRForte Multi-Model AI Council Orchestrator (macOS / Linux)
# Supports: init | debate | review | worktree | status
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HQ_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
WORKSPACE_ROOT="$(cd "$HQ_ROOT/.." && pwd)"
TEMPLATES_DIR="$HQ_ROOT/templates"
ROLES_DIR="$HQ_ROOT/roles"
TASKS_ROOT="$HQ_ROOT/tasks"

ACTION="${1:-}"
shift || true

TASK_ID=""
TITLE="Untitled Task"
MODE="feature"
REPOS_CSV="hr-leave-module"
AUTHOR="claude"
BASE_BRANCH="develop"
BRANCH_NAME=""
REMOVE_WORKTREE=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --task-id|-t)     TASK_ID="$2"; shift 2 ;;
    --title)          TITLE="$2"; shift 2 ;;
    --mode|-m)        MODE="$2"; shift 2 ;;
    --repos|-r)       REPOS_CSV="$2"; shift 2 ;;
    --author|-a)      AUTHOR="$2"; shift 2 ;;
    --base|-b)        BASE_BRANCH="$2"; shift 2 ;;
    --branch)         BRANCH_NAME="$2"; shift 2 ;;
    --workspace|-w)   WORKSPACE_ROOT="$2"; shift 2 ;;
    --remove)         REMOVE_WORKTREE=1; shift ;;
    --dry-run)        DRY_RUN=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

usage() {
  cat <<'EOF'
Usage:
  ./scripts/council.sh init     --task-id CU-123 --title "Fix OT" [--mode feature|bug|hotfix] [--repos hr-leave-module,hrf-back-dnc]
  ./scripts/council.sh debate   --task-id CU-123 [--dry-run]
  ./scripts/council.sh review   --task-id CU-123 [--author claude|codex|antigravity] [--base develop] [--dry-run]
  ./scripts/council.sh worktree --task-id CU-123 --repos hr-leave-module [--branch feat/CU-123] [--remove]
  ./scripts/council.sh status
EOF
}

has_cli() {
  command -v "$1" >/dev/null 2>&1
}

invoke_model() {
  local model="$1"
  local prompt_file="$2"
  local task_dir="$3"
  local tag="$4"
  local out_file="$task_dir/raw-$tag-$model.md"

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[DRY-RUN] Would invoke '$model' using prompt: $prompt_file" >&2
    printf '[DRY-RUN OUTPUT FOR %s (%s)]\n' "$model" "$tag"
    return 0
  fi

  if ! has_cli "$model"; then
    echo "WARNING: CLI '$model' is not installed on PATH. Prompt saved at: $prompt_file" >&2
    printf '<!-- %s CLI not installed. Run manually using prompt file: %s -->\n' "$model" "$prompt_file"
    return 0
  fi

  echo ">>> Running $model ($tag)..." >&2
  if [[ "$model" == "claude" ]]; then
    claude -p --output-format text < "$prompt_file" > "$out_file" 2>&1 || true
  elif [[ "$model" == "codex" ]]; then
    codex exec --skip-git-repo-check -o "$out_file" "$(cat "$prompt_file")" >/dev/null || true
  fi

  if [[ -f "$out_file" ]]; then
    cat "$out_file"
  else
    printf '<!-- %s completed without writing output -->\n' "$model"
  fi
}

action_init() {
  [[ -n "$TASK_ID" ]] || { echo "Error: --task-id is required" >&2; exit 1; }
  local task_dir="$TASKS_ROOT/$TASK_ID"
  mkdir -p "$task_dir"
  local date_str
  date_str="$(date '+%Y-%m-%d %H:%M')"

  for tpl in "$TEMPLATES_DIR"/*.md; do
    local base_name
    base_name="$(basename "$tpl")"
    local dest="$task_dir/$base_name"
    if [[ ! -f "$dest" ]]; then
      python3 - "$tpl" "$dest" "$TASK_ID" "$TITLE" "$MODE" "$REPOS_CSV" "$date_str" <<'PY'
import sys
src, dst, tid, title, mode, repos, dt = sys.argv[1:]
with open(src, 'r', encoding='utf-8') as f:
    text = f.read()
for k, v in [
    ('{{TASK_ID}}', tid), ('{{TITLE}}', title), ('{{MODE}}', mode),
    ('{{REPOS}}', repos.replace(',', ', ')), ('{{DATE}}', dt),
    ('{{AUTHOR}}', 'TBD'), ('{{REVIEWER}}', 'TBD'),
]:
    text = text.replace(k, v)
with open(dst, 'w', encoding='utf-8') as f:
    f.write(text)
PY
    fi
  done

  python3 - "$task_dir/meta.json" "$TASK_ID" "$TITLE" "$MODE" "$REPOS_CSV" "$BASE_BRANCH" "$date_str" <<'PY'
import json, sys
dst, tid, title, mode, repos_csv, base, dt = sys.argv[1:]
repos = [r.strip() for r in repos_csv.split(',') if r.strip()]
with open(dst, 'w', encoding='utf-8') as f:
    json.dump({
        'taskId': tid, 'title': title, 'mode': mode,
        'repos': repos, 'baseBranch': base, 'createdAt': dt
    }, f, indent=2)
PY

  echo "Initialized Blackboard task at: $task_dir"
  echo "Next: Fill 00-brief.md & 01-research.md, then run:"
  echo "  $SCRIPT_DIR/council.sh debate --task-id $TASK_ID"
}

action_debate() {
  [[ -n "$TASK_ID" ]] || { echo "Error: --task-id is required" >&2; exit 1; }
  local task_dir="$TASKS_ROOT/$TASK_ID"
  [[ -d "$task_dir" ]] || { echo "Error: Task folder not found: $task_dir" >&2; exit 1; }

  local p1="$task_dir/prompt-round1-proposal-claude.md"
  {
    cat "$ROLES_DIR/architect-claude.md"
    printf '\n\n=== TASK BRIEF (00-brief.md) ===\n'
    cat "$task_dir/00-brief.md"
    printf '\n\n=== MULTI-REPO RESEARCH & BLAST RADIUS (01-research.md) ===\n'
    cat "$task_dir/01-research.md"
    cat <<'EOF'

=== YOUR ASSIGNMENT (ROUND 1 PROPOSAL) ===
Produce a concise, concrete engineering proposal for this HRForte task.
Include:
1. Single concrete recommendation (and why it beats alternatives).
2. Exact files & data/schema/contract changes per repo.
3. Dual-DB (PostgreSQL + MSSQL) & multi-tenant CompanyID safety checks.
4. Failing / characterization test plan.
5. Explicit assumptions.
EOF
  } > "$p1"

  local claude_out
  claude_out="$(invoke_model "claude" "$p1" "$task_dir" "round1-proposal")"

  local p2="$task_dir/prompt-round1-critique-codex.md"
  {
    cat "$ROLES_DIR/critic-codex.md"
    printf '\n\n=== TASK BRIEF (00-brief.md) ===\n'
    cat "$task_dir/00-brief.md"
    printf '\n\n=== MULTI-REPO RESEARCH & BLAST RADIUS (01-research.md) ===\n'
    cat "$task_dir/01-research.md"
    printf '\n\n=== ARCHITECT PROPOSAL (CLAUDE ROUND 1) ===\n%s\n' "$claude_out"
    cat <<'EOF'

=== YOUR ASSIGNMENT (ROUND 1 ADVERSARIAL CRITIQUE) ===
Critique the Architect's proposal harshly and constructively.
Find hidden flaws BEFORE any code is written:
1. CRITICAL Risks (PG vs MSSQL traps, CompanyID/RBAC leaks, race conditions, payroll/UTC math bugs, breaking cross-repo contracts).
2. WARNINGS & Edge Cases.
3. Simplification / Laziness opportunities.
4. Concrete verdict: PROCEED_WITH_FIXES or REDESIGN.
EOF
  } > "$p2"

  local codex_out
  codex_out="$(invoke_model "codex" "$p2" "$task_dir" "round1-critique")"

  {
    printf '# 02 - AI Council Debate (%s)\n\n' "$TASK_ID"
    printf -- '- **Generated:** %s\n' "$(date '+%Y-%m-%d %H:%M')"
    printf -- '- **Protocol:** Round 1 Architect Proposal (Claude) -> Round 1 Adversarial Critique (Codex) -> Lead Convergence\n\n---\n\n'
    printf '## Round 1 - Architect Proposal (Claude)\n\n%s\n\n---\n\n' "$claude_out"
    printf '## Round 1 - Adversarial Critique (Codex)\n\n%s\n\n---\n\n' "$codex_out"
    printf '## Round 2 - Lead Synthesis & Resolution (Antigravity)\n_(Lead fills accepted/rejected critiques here, updates 03-plan.md, and pauses at Human Gate #1)_\n'
  } > "$task_dir/02-debate.md"

  echo "Council Debate written to: $task_dir/02-debate.md"
}

action_review() {
  [[ -n "$TASK_ID" ]] || { echo "Error: --task-id is required" >&2; exit 1; }
  local task_dir="$TASKS_ROOT/$TASK_ID"
  local meta_file="$task_dir/meta.json"
  [[ -f "$meta_file" ]] || { echo "Error: meta.json not found in $task_dir" >&2; exit 1; }

  local diff_file="$task_dir/review-diff.patch"
  : > "$diff_file"

  local repos_lines
  repos_lines="$(python3 -c "import json; m=json.load(open('$meta_file')); print('\n'.join(m.get('repos', [])))")"

  while IFS= read -r repo; do
    [[ -n "$repo" ]] || continue
    local rpath="$WORKSPACE_ROOT/$repo"
    if [[ ! -d "$rpath" ]]; then
      echo "WARNING: Repo path missing: $rpath" >&2
      continue
    fi
    local branch
    branch="$(git -C "$rpath" branch --show-current 2>/dev/null || true)"
    local resolved_base=""
    for cand in "$BASE_BRANCH" "origin/$BASE_BRANCH" "main" "origin/main" "master" "origin/master"; do
      if git -C "$rpath" rev-parse --verify --quiet "$cand" >/dev/null 2>&1; then
        resolved_base="$cand"
        break
      fi
    done

    local stat="" diff_txt="" base_label="WORKING_TREE"
    if [[ -n "$resolved_base" ]]; then
      base_label="$resolved_base"
      stat="$(git -C "$rpath" diff --stat "$resolved_base...HEAD" 2>/dev/null || true)"
      diff_txt="$(git -C "$rpath" diff "$resolved_base...HEAD" 2>/dev/null || true)"
    fi
    if [[ -z "$diff_txt" ]]; then
      stat="$(git -C "$rpath" status --short 2>/dev/null || true)"
      diff_txt="$(git -C "$rpath" diff 2>/dev/null || true)"
    fi

    {
      printf '================ REPO: %s (branch: %s | base: %s) ================\n' "$repo" "$branch" "$base_label"
      printf -- '--- STAT ---\n%s\n' "$stat"
      printf -- '--- DIFF ---\n%s\n\n' "$diff_txt"
    } >> "$diff_file"
  done <<< "$repos_lines"

  local reviewers=()
  if [[ "$AUTHOR" == "claude" ]]; then
    reviewers=("codex")
  elif [[ "$AUTHOR" == "codex" ]]; then
    reviewers=("claude")
  else
    reviewers=("codex" "claude")
  fi

  local review_doc="$task_dir/05-review.md"
  {
    printf '# 05 - Cross-Model Adversarial Review (%s)\n\n' "$TASK_ID"
    printf -- '- **Generated:** %s\n' "$(date '+%Y-%m-%d %H:%M')"
    printf -- '- **Code Author:** %s\n' "$AUTHOR"
    printf -- '- **Independent Reviewer(s):** %s\n' "${reviewers[*]}"
    printf -- '- **Full Patch:** `%s`\n\n---\n\n' "$diff_file"
  } > "$review_doc"

  for rev in "${reviewers[@]}"; do
    local rp="$task_dir/prompt-review-$rev.md"
    {
      cat "$ROLES_DIR/critic-codex.md"
      printf '\n\n=== APPROVED PLAN (03-plan.md) ===\n'
      cat "$task_dir/03-plan.md"
      printf '\n\n=== IMPLEMENTATION & VERIFY LOG (04-impl-log.md) ===\n'
      cat "$task_dir/04-impl-log.md"
      printf '\n\n=== GIT DIFF (first 24000 chars; full file: %s) ===\n' "$diff_file"
      head -c 24000 "$diff_file"
      cat <<EOF

=== YOUR ASSIGNMENT (INDEPENDENT ADVERSARIAL REVIEW) ===
Code authored by: $AUTHOR. You are an independent reviewer ($rev).
Audit for: Plan completeness, multi-tenant CompanyID/RBAC/IDOR, Dual-DB PG/MSSQL safety, edge cases/concurrency/UTC/payroll math, cross-repo contracts.
Output strictly: Verdict (APPROVED | CHANGES_REQUESTED), CRITICAL (file:line + fix), WARNING, INFO.
EOF
    } > "$rp"

    local rev_out
    rev_out="$(invoke_model "$rev" "$rp" "$task_dir" "review")"
    local rev_upper
    rev_upper="$(printf '%s' "$rev" | tr '[:lower:]' '[:upper:]')"
    printf '## Independent Review by %s\n\n%s\n\n' "$rev_upper" "$rev_out" >> "$review_doc"
  done

  echo "Cross-Model Review written to: $review_doc"
}

action_worktree() {
  [[ -n "$TASK_ID" ]] || { echo "Error: --task-id is required" >&2; exit 1; }
  local branch="${BRANCH_NAME:-feat/$TASK_ID}"
  IFS=',' read -r -a repo_arr <<< "$REPOS_CSV"
  for repo in "${repo_arr[@]}"; do
    repo="$(echo "$repo" | xargs)"
    local rpath="$WORKSPACE_ROOT/$repo"
    [[ -d "$rpath" ]] || { echo "Skipping missing repo: $rpath"; continue; }
    local wt_dir="$WORKSPACE_ROOT/_worktrees/$TASK_ID/$repo"
    if [[ "$REMOVE_WORKTREE" -eq 1 ]]; then
      [[ -d "$wt_dir" ]] && git -C "$rpath" worktree remove "$wt_dir"
    else
      mkdir -p "$(dirname "$wt_dir")"
      if [[ ! -d "$wt_dir" ]]; then
        if git -C "$rpath" rev-parse --verify "$branch" >/dev/null 2>&1; then
          git -C "$rpath" worktree add "$wt_dir" "$branch"
        else
          git -C "$rpath" worktree add -b "$branch" "$wt_dir" "$BASE_BRANCH"
        fi
      fi
    fi
  done
}

action_status() {
  echo "=== HRForte AI Council Tasks ==="
  local found=0
  for d in "$TASKS_ROOT"/*/; do
    [[ -d "$d" ]] || continue
    found=1
    local tid
    tid="$(basename "$d")"
    echo "- [$tid]"
    grep -m1 "Human Gate #1 Status:" "$d/03-plan.md" 2>/dev/null | sed 's/^/    /' || true
    grep -m1 "Human Gate #2 Status:" "$d/06-release.md" 2>/dev/null | sed 's/^/    /' || true
  done
  [[ "$found" -eq 1 ]] || echo "No tasks initialized yet."
}

case "$ACTION" in
  init)     action_init ;;
  debate)   action_debate ;;
  review)   action_review ;;
  worktree) action_worktree ;;
  status)   action_status ;;
  *)        usage; exit 1 ;;
esac

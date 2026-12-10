#!/usr/bin/env bash
# Syncs HRForte Shared Core Skills + repo overlays into local company repos on macOS/Linux
# AND writes all injected paths into .git/info/exclude so company repo git status stays 100% CLEAN.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HQ_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
WORKSPACE_ROOT="$(cd "$HQ_ROOT/.." && pwd)"
SHARED_SKILLS_DIR="$HQ_ROOT/shared-skills"
OVERLAYS_DIR="$HQ_ROOT/repo-overlays"

REPOS_CSV="hr-leave-module,hrf-back-dnc,time-tracker-api,hrforte-web-app"
LOCAL_EXCLUDE=1
SKIP_CLAUDE_LINK=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repos|-r)           REPOS_CSV="$2"; shift 2 ;;
    --workspace|-w)       WORKSPACE_ROOT="$2"; shift 2 ;;
    --no-local-exclude)   LOCAL_EXCLUDE=0; shift ;;
    --skip-claude-link)   SKIP_CLAUDE_LINK=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

add_exclude_line() {
  local exclude_file="$1"
  local entry="$2"
  [[ -f "$exclude_file" ]] || return 0
  if ! grep -Fxq "$entry" "$exclude_file" 2>/dev/null; then
    echo "$entry" >> "$exclude_file"
  fi
}

echo "Syncing HRForte AI HQ skills into workspace: $WORKSPACE_ROOT"
echo "Local-only git exclude (.git/info/exclude): $([[ "$LOCAL_EXCLUDE" -eq 1 ]] && echo ON || echo OFF)"

IFS=',' read -r -a repo_arr <<< "$REPOS_CSV"
for repo in "${repo_arr[@]}"; do
  repo="$(echo "$repo" | xargs)"
  rpath="$WORKSPACE_ROOT/$repo"
  if [[ ! -d "$rpath" ]]; then
    echo "  [SKIP] Missing repo: $rpath"
    continue
  fi

  exclude_file="$rpath/.git/info/exclude"
  if [[ "$LOCAL_EXCLUDE" -eq 1 && -f "$exclude_file" ]]; then
    add_exclude_line "$exclude_file" ""
    add_exclude_line "$exclude_file" "# HRForte _ai-hq local-only skills & overlays (never commit to company repo)"
  fi

  target_skills="$rpath/.agents/skills"
  mkdir -p "$target_skills"

  # 1. Copy 10 shared Core Skills
  for sdir in "$SHARED_SKILLS_DIR"/*/; do
    [[ -d "$sdir" ]] || continue
    sname="$(basename "$sdir")"
    rm -rf "$target_skills/$sname"
    cp -R "${sdir%/}" "$target_skills/$sname"
    if [[ "$LOCAL_EXCLUDE" -eq 1 ]]; then
      add_exclude_line "$exclude_file" ".agents/skills/$sname/"
    fi
  done

  # 2. Apply repo-specific overlays (AGENTS.md, CLAUDE.md, repo-specific skills)
  overlay_dir="$OVERLAYS_DIR/$repo"
  if [[ -d "$overlay_dir" ]]; then
    cp -R "$overlay_dir"/. "$rpath"/
    if [[ "$LOCAL_EXCLUDE" -eq 1 ]]; then
      # Exclude every top-level file (AGENTS.md, CLAUDE.md) if not already tracked by git
      for f in "$overlay_dir"/*; do
        [[ -f "$f" ]] || continue
        fname="$(basename "$f")"
        if ! git -C "$rpath" ls-files --error-unmatch "$fname" >/dev/null 2>&1; then
          add_exclude_line "$exclude_file" "$fname"
        fi
      done
      # Exclude every overlay skill directory
      if [[ -d "$overlay_dir/.agents/skills" ]]; then
        for osdir in "$overlay_dir/.agents/skills"/*/; do
          [[ -d "$osdir" ]] || continue
          osname="$(basename "$osdir")"
          add_exclude_line "$exclude_file" ".agents/skills/$osname/"
        done
      fi
    fi
    echo "  [OK] $repo overlay applied"
  fi

  # If .agents/ itself has no git-tracked files, exclude .agents/ cleanly too
  if [[ "$LOCAL_EXCLUDE" -eq 1 ]] && [[ -z "$(git -C "$rpath" ls-files '.agents' 2>/dev/null)" ]]; then
    add_exclude_line "$exclude_file" ".agents/"
  fi

  # 3. Link or mirror .claude/skills on macOS
  if [[ "$SKIP_CLAUDE_LINK" -eq 0 ]]; then
    claude_dir="$rpath/.claude"
    claude_skills="$claude_dir/skills"
    tracked_claude="$(git -C "$rpath" ls-files '.claude/skills' 2>/dev/null || true)"

    if [[ -n "$tracked_claude" ]]; then
      if [[ -d "$claude_skills" && ! -L "$claude_skills" ]]; then
        for sdir in "$SHARED_SKILLS_DIR"/*/; do
          [[ -d "$sdir" ]] || continue
          sname="$(basename "$sdir")"
          rm -rf "$claude_skills/$sname"
          cp -R "${sdir%/}" "$claude_skills/$sname"
          if [[ "$LOCAL_EXCLUDE" -eq 1 ]]; then
            add_exclude_line "$exclude_file" ".claude/skills/$sname/"
          fi
        done
        echo "  [OK] $repo/.claude/skills mirrored (git-tracked dir)"
      else
        echo "  [OK] $repo/.claude/skills already git-tracked symlink"
      fi
    else
      mkdir -p "$claude_dir"
      ln -sfn "../.agents/skills" "$claude_skills"
      if [[ "$LOCAL_EXCLUDE" -eq 1 ]] && [[ -z "$(git -C "$rpath" ls-files '.claude' 2>/dev/null)" ]]; then
        add_exclude_line "$exclude_file" ".claude/"
      fi
      echo "  [OK] $repo/.claude/skills -> symlink ../.agents/skills"
    fi
  fi

  echo "  [DONE] $repo synced"
done

echo "All repos synced cleanly (company git status untouched)."

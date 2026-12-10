#!/usr/bin/env bash
# One-command setup on macOS (iMac / MacBook) after cloning _ai-hq next to HRForte repos.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HQ_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
WORKSPACE_ROOT="$(cd "$HQ_ROOT/.." && pwd)"

chmod +x "$SCRIPT_DIR"/*.sh

echo "=== HRForte AI HQ - macOS Bootstrap ==="
echo "HQ Root       : $HQ_ROOT"
echo "Workspace Root: $WORKSPACE_ROOT"
echo ""

echo "1. Checking required CLIs..."
check_cli() {
  local name="$1"
  local hint="$2"
  if command -v "$name" >/dev/null 2>&1; then
    printf "  [OK]      %-8s -> %s\n" "$name" "$(command -v "$name")"
  else
    printf "  [MISSING] %-8s -> Install: %s\n" "$name" "$hint"
  fi
}

check_cli "git"     "xcode-select --install"
check_cli "node"    "brew install node@22"
check_cli "python3" "brew install python"
check_cli "agy"     "curl -fsSL https://antigravity.google/cli/install.sh | bash && agy"
check_cli "claude"  "curl -fsSL https://claude.ai/install.sh | bash && claude login"
check_cli "codex"   "npm install -g @openai/codex && codex login"
check_cli "gh"      "brew install gh && gh auth login"

echo ""
echo "2. Syncing Core Skills & overlays (local-only .git/info/exclude ON by default)..."
"$SCRIPT_DIR/sync-skills.sh" --workspace "$WORKSPACE_ROOT"

echo ""
echo "3. Checking git cleanliness across repos..."
for repo in hr-leave-module hrf-back-dnc time-tracker-api hrforte-web-app; do
  if [[ -d "$WORKSPACE_ROOT/$repo/.git" ]]; then
    dirty="$(git -C "$WORKSPACE_ROOT/$repo" status --short | wc -l | xargs)"
    printf "  %-18s -> git status lines: %s\n" "$repo" "$dirty"
  fi
done

echo ""
echo "Bootstrap complete! Test with: $SCRIPT_DIR/council.sh status"

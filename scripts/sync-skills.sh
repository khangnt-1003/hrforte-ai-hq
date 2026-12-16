#!/usr/bin/env bash
# Thin wrapper around sync_skills.py: copies shared skills + overlays into every repo checkout and worktree.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$DIR/_py.sh"
exec "$PY" "$DIR/sync_skills.py" "$@"

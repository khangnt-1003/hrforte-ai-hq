#!/usr/bin/env bash
# Thin wrapper: all logic lives in council.py (same behaviour on macOS, Linux, Windows).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$DIR/_py.sh"
exec "$PY" "$DIR/council.py" "$@"

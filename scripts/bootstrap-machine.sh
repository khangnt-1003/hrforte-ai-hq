#!/usr/bin/env bash
# One-command setup on macOS/Linux after cloning _ai-hq next to the HRForte repos.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$DIR/_py.sh"
chmod +x "$DIR"/*.sh
exec "$PY" "$DIR/bootstrap.py" "$@"

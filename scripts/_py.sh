# Sourced by the .sh wrappers: pick a Python 3.9+ interpreter.
for _cand in python3 python; do
  if command -v "$_cand" >/dev/null 2>&1 && "$_cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$_cand"; break
  fi
done
if [ -z "${PY:-}" ]; then echo "Python 3.9+ is required (brew install python)" >&2; exit 1; fi

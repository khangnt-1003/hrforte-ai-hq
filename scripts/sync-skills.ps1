# Thin wrapper: all logic lives in sync_skills.py (same behaviour on Windows, macOS, Linux).
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\_py.ps1"
& $script:PY @script:PYARGS "$PSScriptRoot\sync_skills.py" @args
exit $LASTEXITCODE

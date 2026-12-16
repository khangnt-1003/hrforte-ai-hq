# Thin wrapper: all logic lives in bootstrap.py (same behaviour on Windows, macOS, Linux).
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\_py.ps1"
& $script:PY @script:PYARGS "$PSScriptRoot\bootstrap.py" @args
exit $LASTEXITCODE

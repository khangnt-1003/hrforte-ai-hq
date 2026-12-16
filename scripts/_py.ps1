# Dot-sourced by the .ps1 wrappers: pick a Python 3.9+ interpreter.
$script:PY = $null
foreach ($cand in @('py', 'python', 'python3')) {
  if (Get-Command $cand -ErrorAction SilentlyContinue) {
    $args3 = if ($cand -eq 'py') { @('-3', '-c') } else { @('-c') }
    & $cand @args3 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>$null
    if ($LASTEXITCODE -eq 0) { $script:PY = $cand; break }
  }
}
if (-not $script:PY) { Write-Error 'Python 3.9+ is required (winget install Python.Python.3.12)'; exit 1 }
$script:PYARGS = if ($script:PY -eq 'py') { @('-3') } else { @() }

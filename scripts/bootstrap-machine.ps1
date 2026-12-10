<#
.SYNOPSIS
  One-command setup for a new machine (e.g., Office PC) after cloning _ai-hq next to your HRForte repos.
.DESCRIPTION
  1. Checks required CLIs (git, node, claude, codex, gh) and prints install/login commands for missing ones.
  2. Runs sync-skills.ps1 dynamically against the parent workspace folder.
  Compatible with Windows PowerShell 5.1.
#>
[CmdletBinding()]
param(
  [string]$WorkspaceRoot,
  [switch]$NoLocalExclude
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$HqRoot = Split-Path -Path $PSScriptRoot -Parent
if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = Split-Path -Path $HqRoot -Parent
}

Write-Host "=== HRForte AI HQ - Machine Bootstrap ===" -ForegroundColor Cyan
Write-Host "HQ Root       : $HqRoot"
Write-Host "Workspace Root: $WorkspaceRoot"
Write-Host ""

Write-Host "1. Checking installed CLIs..." -ForegroundColor Yellow
$clis = @(
  @{ Name = 'git';    Install = 'winget install --id Git.Git' },
  @{ Name = 'node';   Install = 'winget install --id OpenJS.NodeJS.LTS' },
  @{ Name = 'agy';    Install = 'irm https://antigravity.google/cli/install.ps1 | iex ; agy' },
  @{ Name = 'claude'; Install = 'irm https://claude.ai/install.ps1 | iex ; claude login' },
  @{ Name = 'codex';  Install = 'npm install -g @openai/codex ; codex login' },
  @{ Name = 'gh';     Install = 'winget install --id GitHub.cli ; gh auth login' }
)

foreach ($c in $clis) {
  $found = Get-Command $c.Name -ErrorAction SilentlyContinue
  if ($found) {
    Write-Host ("  [OK]      {0,-8} -> {1}" -f $c.Name, $found.Source) -ForegroundColor Green
  } else {
    Write-Host ("  [MISSING] {0,-8} -> Install: {1}" -f $c.Name, $c.Install) -ForegroundColor Red
  }
}

Write-Host ""
Write-Host "2. Syncing shared Core Skills & overlays into workspace repos..." -ForegroundColor Yellow
$syncScript = Join-Path $PSScriptRoot 'sync-skills.ps1'
if ($NoLocalExclude) {
  & $syncScript -WorkspaceRoot $WorkspaceRoot -NoLocalExclude
} else {
  & $syncScript -WorkspaceRoot $WorkspaceRoot
}

Write-Host ""
Write-Host "Bootstrap complete! Run 'council.ps1 status' to verify." -ForegroundColor Green

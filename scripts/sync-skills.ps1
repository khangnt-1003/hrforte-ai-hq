<#
.SYNOPSIS
  Syncs HRForte Shared Core Skills + repo overlays into all HRForte repos on Windows.
  By default, records every injected file/folder into .git\info\exclude so company repo
  `git status` stays 100% CLEAN and personal skills are NEVER committed to company repos.
#>
[CmdletBinding()]
param(
  [string[]]$Repos = @('hr-leave-module', 'hrf-back-dnc', 'time-tracker-api', 'hrforte-web-app'),
  [string]$WorkspaceRoot,
  [switch]$SkipClaudeJunction,
  [switch]$NoLocalExclude
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Repos = @($Repos | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
$HqRoot = Split-Path -Path $PSScriptRoot -Parent
if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = Split-Path -Path $HqRoot -Parent
}
$SharedSkillsDir = Join-Path $HqRoot 'shared-skills'
$OverlaysDir = Join-Path $HqRoot 'repo-overlays'
$UseLocalExclude = -not $NoLocalExclude

if (-not (Test-Path $SharedSkillsDir)) {
  throw "Shared skills directory not found: $SharedSkillsDir"
}

function Add-ExcludeLine([string]$ExcludeFile, [string]$Entry) {
  if (-not (Test-Path $ExcludeFile)) { return }
  $existing = @(Get-Content -Path $ExcludeFile -ErrorAction SilentlyContinue)
  if ($existing -notcontains $Entry) {
    Add-Content -Path $ExcludeFile -Value $Entry -Encoding UTF8
  }
}

function Test-GitTracked([string]$RepoPath, [string]$RelPath) {
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $out = (& git -C $RepoPath ls-files $RelPath 2>$null) -join ''
    return -not [string]::IsNullOrWhiteSpace($out)
  } finally {
    $ErrorActionPreference = $prevEap
  }
}

$skillDirs = @(Get-ChildItem -Path $SharedSkillsDir -Directory | Sort-Object Name)
Write-Host ("Syncing {0} shared Core Skills into workspace: {1}" -f $skillDirs.Count, $WorkspaceRoot) -ForegroundColor Cyan
Write-Host ("Local-only .git/info/exclude: {0}" -f $(if ($UseLocalExclude) { 'ON (never commit to company repo)' } else { 'OFF' })) -ForegroundColor DarkCyan

foreach ($repo in $Repos) {
  $repoPath = Join-Path $WorkspaceRoot $repo
  if (-not (Test-Path $repoPath)) {
    Write-Warning "Skipping missing repo: $repoPath"
    continue
  }

  $excludeFile = Join-Path $repoPath '.git\info\exclude'
  if ($UseLocalExclude -and (Test-Path $excludeFile)) {
    Add-ExcludeLine $excludeFile '# HRForte _ai-hq local-only skills & overlays (never commit to company repo)'
  }

  $targetSkillsRoot = Join-Path $repoPath '.agents\skills'
  if (-not (Test-Path $targetSkillsRoot)) {
    New-Item -ItemType Directory -Path $targetSkillsRoot -Force | Out-Null
  }

  # 1. Copy 10 shared Core Skills
  foreach ($skill in $skillDirs) {
    $dest = Join-Path $targetSkillsRoot $skill.Name
    if (Test-Path $dest) {
      Remove-Item -Path $dest -Recurse -Force
    }
    Copy-Item -Path $skill.FullName -Destination $dest -Recurse -Force
    if ($UseLocalExclude) {
      Add-ExcludeLine $excludeFile ".agents/skills/$($skill.Name)/"
    }
  }

  # 2. Apply repo-specific overlays (AGENTS.md, CLAUDE.md, repo-specific skills)
  $repoOverlay = Join-Path $OverlaysDir $repo
  if (Test-Path $repoOverlay) {
    Copy-Item -Path (Join-Path $repoOverlay '*') -Destination $repoPath -Recurse -Force
    if ($UseLocalExclude) {
      # Exclude top-level overlay files (AGENTS.md, CLAUDE.md) if not tracked by git
      foreach ($f in @(Get-ChildItem -Path $repoOverlay -File)) {
        if (-not (Test-GitTracked $repoPath $f.Name)) {
          Add-ExcludeLine $excludeFile $f.Name
        }
      }
      # Exclude overlay skills
      $ovSkillsDir = Join-Path $repoOverlay '.agents\skills'
      if (Test-Path $ovSkillsDir) {
        foreach ($os in @(Get-ChildItem -Path $ovSkillsDir -Directory)) {
          Add-ExcludeLine $excludeFile ".agents/skills/$($os.Name)/"
        }
      }
    }
    Write-Host ("  [OK] {0} overlay applied from repo-overlays\{0}" -f $repo) -ForegroundColor Cyan
  }

  # If .agents/ has no git-tracked files, exclude .agents/ cleanly
  if ($UseLocalExclude -and (-not (Test-GitTracked $repoPath '.agents'))) {
    Add-ExcludeLine $excludeFile '.agents/'
  }

  # 3. Link or mirror .claude\skills on Windows
  if (-not $SkipClaudeJunction) {
    $claudeDir = Join-Path $repoPath '.claude'
    $claudeSkills = Join-Path $claudeDir 'skills'
    $isTracked = Test-GitTracked $repoPath '.claude/skills'

    if ($isTracked) {
      if ((Test-Path $claudeSkills) -and (Get-Item $claudeSkills -Force).PSIsContainer) {
        foreach ($skill in $skillDirs) {
          $destClaude = Join-Path $claudeSkills $skill.Name
          if (Test-Path $destClaude) { Remove-Item -Path $destClaude -Recurse -Force }
          Copy-Item -Path $skill.FullName -Destination $destClaude -Recurse -Force
          if ($UseLocalExclude) {
            Add-ExcludeLine $excludeFile ".claude/skills/$($skill.Name)/"
          }
        }
        Write-Host ("  [OK] {0}\.claude\skills mirrored (git-tracked dir, local-excluded)" -f $repo) -ForegroundColor Green
      }
    } else {
      if (-not (Test-Path $claudeDir)) {
        New-Item -ItemType Directory -Path $claudeDir -Force | Out-Null
      }
      if (Test-Path $claudeSkills) {
        $item = Get-Item $claudeSkills -Force
        if (-not $item.PSIsContainer) {
          Remove-Item -Path $claudeSkills -Force
          New-Item -ItemType Junction -Path $claudeSkills -Target $targetSkillsRoot | Out-Null
          Write-Host ("  [FIXED] {0}\.claude\skills -> Windows Junction" -f $repo) -ForegroundColor Yellow
        } elseif ($item.LinkType -ne 'Junction') {
          foreach ($skill in $skillDirs) {
            $destClaude = Join-Path $claudeSkills $skill.Name
            if (Test-Path $destClaude) { Remove-Item -Path $destClaude -Recurse -Force }
            Copy-Item -Path $skill.FullName -Destination $destClaude -Recurse -Force
            if ($UseLocalExclude) {
              Add-ExcludeLine $excludeFile ".claude/skills/$($skill.Name)/"
            }
          }
        }
      } else {
        New-Item -ItemType Junction -Path $claudeSkills -Target $targetSkillsRoot | Out-Null
        Write-Host ("  [CREATED] {0}\.claude\skills -> Windows Junction" -f $repo) -ForegroundColor Yellow
      }
      if ($UseLocalExclude -and (-not (Test-GitTracked $repoPath '.claude'))) {
        Add-ExcludeLine $excludeFile '.claude/'
      }
    }
  }

  Write-Host ("  [DONE] {0} synced" -f $repo) -ForegroundColor Green
}

Write-Host 'Done syncing HRForte shared Core Skills (company git status untouched).' -ForegroundColor Cyan

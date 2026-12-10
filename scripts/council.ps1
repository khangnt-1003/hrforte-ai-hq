<#
.SYNOPSIS
  HRForte Multi-Model AI Council Orchestrator (Antigravity + Claude Code + Codex CLI)
.DESCRIPTION
  Manages shared Blackboard task folders, runs structured cross-model Design Debates,
  executes independent Cross-Model Adversarial Diff Reviews, and manages isolated Git Worktrees.
  Compatible with Windows PowerShell 5.1.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [ValidateSet('init', 'debate', 'review', 'status', 'worktree')]
  [string]$Action,

  [string]$TaskId,
  [string]$Title = 'Untitled Task',
  [ValidateSet('feature', 'bug', 'hotfix', 'refactor')]
  [string]$Mode = 'feature',
  [string[]]$Repos = @('hr-leave-module'),
  [ValidateSet('claude', 'codex', 'antigravity')]
  [string]$Author = 'claude',
  [string]$BaseBranch = 'develop',
  [string]$BranchName,
  [string]$WorkspaceRoot,
  [switch]$RemoveWorktree,
  [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Normalize comma-separated -Repos when invoked via powershell -File
$Repos = @($Repos | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })

$HqRoot = Split-Path -Path $PSScriptRoot -Parent
if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = Split-Path -Path $HqRoot -Parent
}
$TemplatesDir = Join-Path $HqRoot 'templates'
$RolesDir = Join-Path $HqRoot 'roles'
$TasksRoot = Join-Path $HqRoot 'tasks'

function Ensure-Dir([string]$Path) {
  if (-not (Test-Path $Path)) {
    New-Item -ItemType Directory -Path $Path -Force | Out-Null
  }
}

function Has-Cli([string]$Name) {
  return $null -ne (Get-Command $Name -ErrorAction SilentlyContinue)
}

function Invoke-ModelCli {
  param(
    [ValidateSet('claude', 'codex')]
    [string]$Model,
    [string]$PromptText,
    [string]$TaskDir,
    [string]$Tag
  )

  $promptFile = Join-Path $TaskDir "prompt-$Tag-$Model.md"
  Set-Content -Path $promptFile -Value $PromptText -Encoding UTF8

  if ($DryRun) {
    Write-Host "[DRY-RUN] Would invoke '$Model' with prompt saved at: $promptFile" -ForegroundColor Yellow
    return "[DRY-RUN OUTPUT FOR $Model ($Tag)]"
  }

  if (-not (Has-Cli $Model)) {
    Write-Warning "CLI '$Model' is NOT installed on PATH."
    Write-Host "Prompt saved at: $promptFile" -ForegroundColor Cyan
    if ($Model -eq 'codex') {
      Write-Host "Install Codex CLI: npm install -g @openai/codex ; codex login" -ForegroundColor Gray
    }
    return "<!-- $Model CLI not installed. Run manually using prompt file: $promptFile -->"
  }

  Write-Host ">>> Running $Model ($Tag)..." -ForegroundColor Cyan
  $output = ''
  if ($Model -eq 'claude') {
    $output = ($PromptText | & claude -p --output-format text 2>&1) -join "`n"
  } elseif ($Model -eq 'codex') {
    $outFile = Join-Path $TaskDir "raw-$Tag-codex.md"
    & codex exec --skip-git-repo-check -o $outFile $PromptText | Out-Host
    if (Test-Path $outFile) {
      $output = Get-Content -Path $outFile -Raw -Encoding UTF8
    } else {
      $output = '<!-- Codex completed without writing output file -->'
    }
  }

  if ($LASTEXITCODE -ne 0) {
    Write-Warning "$Model exited with code $LASTEXITCODE. Check output carefully."
  }
  return $output
}

function Action-Init {
  if ([string]::IsNullOrWhiteSpace($TaskId)) {
    throw "Parameter -TaskId is required for 'init' (e.g. -TaskId CU-86eq12345)."
  }
  $taskDir = Join-Path $TasksRoot $TaskId
  Ensure-Dir $taskDir

  $dateStr = (Get-Date).ToString('yyyy-MM-dd HH:mm')
  $repoList = ($Repos -join ', ')

  $templateFiles = Get-ChildItem -Path $TemplatesDir -Filter '*.md' | Sort-Object Name
  foreach ($tpl in $templateFiles) {
    $dest = Join-Path $taskDir $tpl.Name
    if (-not (Test-Path $dest)) {
      $content = Get-Content -Path $tpl.FullName -Raw -Encoding UTF8
      $content = $content.Replace('{{TASK_ID}}', $TaskId)
      $content = $content.Replace('{{TITLE}}', $Title)
      $content = $content.Replace('{{MODE}}', $Mode)
      $content = $content.Replace('{{REPOS}}', $repoList)
      $content = $content.Replace('{{DATE}}', $dateStr)
      $content = $content.Replace('{{AUTHOR}}', 'TBD')
      $content = $content.Replace('{{REVIEWER}}', 'TBD')
      Set-Content -Path $dest -Value $content -Encoding UTF8
    }
  }

  $meta = @{
    taskId     = $TaskId
    title      = $Title
    mode       = $Mode
    repos      = $Repos
    baseBranch = $BaseBranch
    createdAt  = $dateStr
  }
  $meta | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path $taskDir 'meta.json') -Encoding UTF8

  Write-Host "Initialized Blackboard task at: $taskDir" -ForegroundColor Green
  Write-Host "Next step: Fill 00-brief.md & 01-research.md, then run:" -ForegroundColor Yellow
  Write-Host "  powershell -ExecutionPolicy Bypass -File $HqRoot\scripts\council.ps1 debate -TaskId $TaskId"
}

function Action-Debate {
  if ([string]::IsNullOrWhiteSpace($TaskId)) {
    throw "Parameter -TaskId is required for 'debate'."
  }
  $taskDir = Join-Path $TasksRoot $TaskId
  if (-not (Test-Path $taskDir)) {
    throw "Task folder not found: $taskDir. Run 'init' first."
  }

  $brief = Get-Content -Path (Join-Path $taskDir '00-brief.md') -Raw -Encoding UTF8
  $research = Get-Content -Path (Join-Path $taskDir '01-research.md') -Raw -Encoding UTF8
  $claudeRole = Get-Content -Path (Join-Path $RolesDir 'architect-claude.md') -Raw -Encoding UTF8
  $codexRole = Get-Content -Path (Join-Path $RolesDir 'critic-codex.md') -Raw -Encoding UTF8

  $proposalPrompt = @"
$claudeRole

=== TASK BRIEF (00-brief.md) ===
$brief

=== MULTI-REPO RESEARCH & BLAST RADIUS (01-research.md) ===
$research

=== YOUR ASSIGNMENT (ROUND 1 PROPOSAL) ===
Produce a concise, concrete engineering proposal for this HRForte task.
Include:
1. Single concrete recommendation (and why it beats alternatives).
2. Exact files & data/schema/contract changes per repo.
3. Dual-DB (PostgreSQL + MSSQL) & multi-tenant CompanyID safety checks.
4. Failing / characterization test plan.
5. Explicit assumptions.
Keep it sharp, evidence-backed, and free of filler prose.
"@

  $claudeOut = Invoke-ModelCli -Model 'claude' -PromptText $proposalPrompt -TaskDir $taskDir -Tag 'round1-proposal'

  $critiquePrompt = @"
$codexRole

=== TASK BRIEF (00-brief.md) ===
$brief

=== MULTI-REPO RESEARCH & BLAST RADIUS (01-research.md) ===
$research

=== ARCHITECT PROPOSAL (CLAUDE ROUND 1) ===
$claudeOut

=== YOUR ASSIGNMENT (ROUND 1 ADVERSARIAL CRITIQUE) ===
Critique the Architect's proposal harshly and constructively.
Find hidden flaws BEFORE any code is written:
1. CRITICAL Risks (PG vs MSSQL traps, CompanyID/RBAC leaks, race conditions, payroll/UTC math bugs, breaking cross-repo contracts).
2. WARNINGS & Edge Cases.
3. Simplification / Laziness opportunities (what can be removed or kept smaller?).
4. Concrete verdict: PROCEED_WITH_FIXES or REDESIGN.
Cite exact file paths and concrete failure modes.
"@

  $codexOut = Invoke-ModelCli -Model 'codex' -PromptText $critiquePrompt -TaskDir $taskDir -Tag 'round1-critique'

  $debateDoc = @"
# 02 - AI Council Debate ($TaskId)

- **Generated:** $((Get-Date).ToString('yyyy-MM-dd HH:mm'))
- **Protocol:** Round 1 Architect Proposal (Claude) -> Round 1 Adversarial Critique (Codex) -> Lead Convergence

---

## Round 1 - Architect Proposal (Claude)

$claudeOut

---

## Round 1 - Adversarial Critique (Codex)

$codexOut

---

## Round 2 - Lead Synthesis & Resolution (Antigravity)
_(Lead fills accepted/rejected critiques here, updates 03-plan.md, and pauses at Human Gate #1)_
"@

  Set-Content -Path (Join-Path $taskDir '02-debate.md') -Value $debateDoc -Encoding UTF8
  Write-Host "Council Debate written to: $(Join-Path $taskDir '02-debate.md')" -ForegroundColor Green
  Write-Host "Next step: Lead synthesizes 03-plan.md -> Present to user for Human Gate #1." -ForegroundColor Yellow
}

function Action-Review {
  if ([string]::IsNullOrWhiteSpace($TaskId)) {
    throw "Parameter -TaskId is required for 'review'."
  }
  $taskDir = Join-Path $TasksRoot $TaskId
  $metaPath = Join-Path $taskDir 'meta.json'
  if (-not (Test-Path $metaPath)) {
    throw "Task metadata not found: $metaPath"
  }
  $meta = Get-Content -Path $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
  $targetRepos = @($meta.repos)
  if ($meta.baseBranch) { $BaseBranch = $meta.baseBranch }

  $diffBuilder = New-Object System.Text.StringBuilder
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    foreach ($repo in $targetRepos) {
      $repoPath = Join-Path $WorkspaceRoot $repo
      if (-not (Test-Path $repoPath)) {
        Write-Warning "Repo path missing: $repoPath"
        continue
      }
      $branch = (& git -C $repoPath branch --show-current 2>$null) -join ''

      # Resolve best available base ref for this repo
      $resolvedBase = $null
      foreach ($candidate in @($BaseBranch, "origin/$BaseBranch", 'main', 'origin/main', 'master', 'origin/master')) {
        & git -C $repoPath rev-parse --verify --quiet $candidate 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) {
          $resolvedBase = $candidate
          break
        }
      }

      $stat = ''
      $diff = ''
      if ($resolvedBase) {
        $stat = (& git -C $repoPath diff --stat "$resolvedBase...HEAD" 2>$null) -join "`n"
        $diff = (& git -C $repoPath diff "$resolvedBase...HEAD" 2>$null) -join "`n"
      }
      if ([string]::IsNullOrWhiteSpace($diff)) {
        # Fallback to uncommitted working tree diff
        $stat = (& git -C $repoPath status --short 2>$null) -join "`n"
        $diff = (& git -C $repoPath diff 2>$null) -join "`n"
      }
      $baseLabel = if ($resolvedBase) { $resolvedBase } else { 'WORKING_TREE' }
      [void]$diffBuilder.AppendLine("================ REPO: $repo (branch: $branch | base: $baseLabel) ================")
      [void]$diffBuilder.AppendLine('--- STAT ---')
      [void]$diffBuilder.AppendLine($stat)
      [void]$diffBuilder.AppendLine('--- DIFF ---')
      [void]$diffBuilder.AppendLine($diff)
    }
  } finally {
    $ErrorActionPreference = $prevEap
  }

  $diffFile = Join-Path $taskDir 'review-diff.patch'
  $fullDiff = $diffBuilder.ToString()
  Set-Content -Path $diffFile -Value $fullDiff -Encoding UTF8

  # Cap inline diff size to prevent context overflow; reviewer can read full patch file
  $diffPreview = if ($fullDiff.Length -gt 24000) {
    $fullDiff.Substring(0, 24000) + "`n... [TRUNCATED - Read full diff at $diffFile]"
  } else {
    $fullDiff
  }

  $plan = Get-Content -Path (Join-Path $taskDir '03-plan.md') -Raw -Encoding UTF8
  $impl = Get-Content -Path (Join-Path $taskDir '04-impl-log.md') -Raw -Encoding UTF8
  $criticRole = Get-Content -Path (Join-Path $RolesDir 'critic-codex.md') -Raw -Encoding UTF8

  # Enforce strict Cross-Model Adversarial Review (never mark your own homework!)
  $reviewers = @()
  if ($Author -eq 'claude') { $reviewers = @('codex') }
  elseif ($Author -eq 'codex') { $reviewers = @('claude') }
  else { $reviewers = @('codex', 'claude') }

  $reviewSections = New-Object System.Text.StringBuilder
  foreach ($rev in $reviewers) {
    $reviewPrompt = @"
$criticRole

=== APPROVED PLAN (03-plan.md) ===
$plan

=== IMPLEMENTATION & VERIFY LOG (04-impl-log.md) ===
$impl

=== GIT DIFF ($BaseBranch...HEAD) ===
Full patch file: $diffFile
$diffPreview

=== YOUR ASSIGNMENT (INDEPENDENT ADVERSARIAL REVIEW) ===
The code was authored by: $Author. You are an independent reviewer ($rev).
Audit every change against:
1. Approved plan completeness & regressions.
2. Multi-tenant CompanyID / RBAC / IDOR / secrets security.
3. Dual-DB (PostgreSQL + MSSQL) & migration rollback safety.
4. Edge cases, concurrency, timezone UTC, payroll math, N+1 queries.
5. Cross-repo contract compatibility.
Output strictly:
- Verdict: APPROVED or CHANGES_REQUESTED
- CRITICAL findings (file:line + failure mode + minimal fix)
- WARNING findings
- INFO findings
"@
    $res = Invoke-ModelCli -Model $rev -PromptText $reviewPrompt -TaskDir $taskDir -Tag 'review'
    [void]$reviewSections.AppendLine("## Independent Review by $($rev.ToUpper())")
    [void]$reviewSections.AppendLine($res)
    [void]$reviewSections.AppendLine("")
  }

  $reviewDoc = @"
# 05 - Cross-Model Adversarial Review ($TaskId)

- **Generated:** $((Get-Date).ToString('yyyy-MM-dd HH:mm'))
- **Code Author:** $Author
- **Independent Reviewer(s):** $($reviewers -join ', ')
- **Diff Base:** $BaseBranch
- **Full Patch:** ``$diffFile``

---

$($reviewSections.ToString())
"@

  Set-Content -Path (Join-Path $taskDir '05-review.md') -Value $reviewDoc -Encoding UTF8
  Write-Host "Cross-Model Review written to: $(Join-Path $taskDir '05-review.md')" -ForegroundColor Green
  Write-Host "Next step: Resolve all CRITICAL findings, then request Human Gate #2 before push/deploy/PR." -ForegroundColor Yellow
}

function Action-Worktree {
  if ([string]::IsNullOrWhiteSpace($TaskId)) {
    throw "Parameter -TaskId is required for 'worktree'."
  }
  if ([string]::IsNullOrWhiteSpace($BranchName)) {
    $BranchName = "feat/$TaskId"
  }
  foreach ($repo in $Repos) {
    $repoPath = Join-Path $WorkspaceRoot $repo
    if (-not (Test-Path $repoPath)) {
      Write-Warning "Skipping missing repo: $repoPath"
      continue
    }
    $wtDir = Join-Path $WorkspaceRoot "_worktrees\$TaskId\$repo"
    if ($RemoveWorktree) {
      if (Test-Path $wtDir) {
        Write-Host "Removing worktree $wtDir ..." -ForegroundColor Yellow
        git -C $repoPath worktree remove $wtDir
      }
    } else {
      Ensure-Dir (Split-Path $wtDir -Parent)
      if (-not (Test-Path $wtDir)) {
        Write-Host "Creating worktree $wtDir on branch $BranchName ..." -ForegroundColor Cyan
        $branchExists = git -C $repoPath rev-parse --verify $BranchName 2>$null
        if ($LASTEXITCODE -eq 0) {
          git -C $repoPath worktree add $wtDir $BranchName
        } else {
          git -C $repoPath worktree add -b $BranchName $wtDir $BaseBranch
        }
      } else {
        Write-Host "Worktree already exists: $wtDir" -ForegroundColor Gray
      }
    }
  }
}

function Action-Status {
  if (-not (Test-Path $TasksRoot)) {
    Write-Host 'No tasks initialized yet.' -ForegroundColor Gray
    return
  }
  $dirs = @(Get-ChildItem -Path $TasksRoot -Directory | Sort-Object LastWriteTime -Descending)
  if ($dirs.Count -eq 0) {
    Write-Host 'No tasks initialized yet.' -ForegroundColor Gray
    return
  }
  Write-Host "=== HRForte AI Council Tasks ===" -ForegroundColor Cyan
  foreach ($d in $dirs) {
    $metaPath = Join-Path $d.FullName 'meta.json'
    $titleVal = ''
    $modeVal = ''
    if (Test-Path $metaPath) {
      $m = Get-Content $metaPath -Raw | ConvertFrom-Json
      $titleVal = $m.title
      $modeVal = $m.mode
    }
    $planGate = (Select-String -Path (Join-Path $d.FullName '03-plan.md') -Pattern 'Human Gate #1 Status:' -ErrorAction SilentlyContinue | Select-Object -First 1).Line
    $relGate = (Select-String -Path (Join-Path $d.FullName '06-release.md') -Pattern 'Human Gate #2 Status:' -ErrorAction SilentlyContinue | Select-Object -First 1).Line
    Write-Host ("- [{0}] ({1}) {2}" -f $d.Name, $modeVal, $titleVal) -ForegroundColor White
    if ($planGate) { Write-Host ("    {0}" -f $planGate.Trim()) -ForegroundColor Gray }
    if ($relGate)  { Write-Host ("    {0}" -f $relGate.Trim()) -ForegroundColor Gray }
  }
}

switch ($Action) {
  'init'     { Action-Init }
  'debate'   { Action-Debate }
  'review'   { Action-Review }
  'worktree' { Action-Worktree }
  'status'   { Action-Status }
}

[CmdletBinding()]
param(
    [ValidateSet('start', 'reset', 'clean', 'bind', 'rebind', 'handoff', 'stop', 'resume', 'status', 'finish', 'layout')]
    [string]$Action = 'status',
    [ValidatePattern('^[a-z0-9][a-z0-9-]{0,47}$')]
    [string]$Name = 'desktop-smoke',
    [string]$SessionId = '',
    [string]$Reason = '',
    [int]$LeftProcessId,
    [int]$RightProcessId,
    [switch]$Open
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $OutputEncoding
$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$bridgePath = Join-Path $PSScriptRoot 'bridge.py'
$pythonPath = (Get-Command python.exe -ErrorAction Stop).Source

if ($Action -eq 'start') {
    $requestDir = Join-Path $repoRoot '.ai-loop/requests'
    New-Item -ItemType Directory -Path $requestDir -Force | Out-Null
    $requestPath = Join-Path $requestDir 'create-worktree.json'
    [System.IO.File]::WriteAllText($requestPath, (@{ name = $Name } | ConvertTo-Json), [System.Text.UTF8Encoding]::new($false))
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call worktree-create --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw 'Worktree creation failed' }
    $worktreePath = Join-Path $repoRoot ".ai-loop/worktrees/$Name"
    Write-Output "Both desktop apps must open: $worktreePath"
    if ($Open) {
        $antigravityPath = Join-Path $env:LOCALAPPDATA 'Programs/antigravity/Antigravity.exe'
        if (Test-Path -LiteralPath $antigravityPath) {
            # Visible interactive windows are explicitly requested with -Open.
            Start-Process -FilePath $antigravityPath -ArgumentList @('--new-window', ('"' + $worktreePath + '"'))
        }
        & codex app $worktreePath
    }
} elseif ($Action -eq 'reset' -or $Action -eq 'clean') {
    $requestDir = Join-Path $repoRoot '.ai-loop/requests'
    New-Item -ItemType Directory -Path $requestDir -Force | Out-Null
    $requestPath = Join-Path $requestDir "$Action-worktree.json"
    [System.IO.File]::WriteAllText($requestPath, (@{ name = $Name } | ConvertTo-Json), [System.Text.UTF8Encoding]::new($false))
    $callAction = "worktree-$Action"
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call $callAction --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw "Worktree $Action failed" }
    if ($Action -eq 'reset') {
        $worktreePath = Join-Path $repoRoot ".ai-loop/worktrees/$Name"
        Write-Output "Worktree slot reset to controller HEAD: $worktreePath"
        Write-Output 'Open a new blank chat in Codex desktop (workspace-write) on this directory and run bind.'
    } else {
        Write-Output "Worktree and branch ai-loop/$Name cleaned."
    }
} elseif ($Action -eq 'bind' -or $Action -eq 'rebind') {
    if ($SessionId -notmatch '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$') {
        throw 'Provide a valid Codex thread UUID via -SessionId.'
    }
    $worktreePath = Join-Path $repoRoot ".ai-loop/worktrees/$Name"
    $requestDir = Join-Path $repoRoot '.ai-loop/requests'
    New-Item -ItemType Directory -Path $requestDir -Force | Out-Null
    $requestPath = Join-Path $requestDir 'bind-worktree.json'
    $payload = @{ worktree = $worktreePath; session_id = $SessionId }
    if ($Action -eq 'rebind') { $payload['handoff'] = $true }
    [System.IO.File]::WriteAllText($requestPath, ($payload | ConvertTo-Json), [System.Text.UTF8Encoding]::new($false))
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call bind --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw "Worktree $Action failed" }
} elseif ($Action -eq 'handoff') {
    $requestDir = Join-Path $repoRoot '.ai-loop/requests'
    New-Item -ItemType Directory -Path $requestDir -Force | Out-Null
    $requestPath = Join-Path $requestDir 'handoff.json'
    $payload = if ($Reason) { @{ reason = $Reason } } else { @{} }
    [System.IO.File]::WriteAllText($requestPath, ($payload | ConvertTo-Json), [System.Text.UTF8Encoding]::new($false))
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call handoff --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw 'Handoff failed' }
} elseif ($Action -eq 'layout') {
    if ($LeftProcessId -le 0 -or $RightProcessId -le 0 -or $LeftProcessId -eq $RightProcessId) {
        throw 'Provide two distinct verified desktop PIDs with visible windows.'
    }
    $left = Get-Process -Id $LeftProcessId
    $right = Get-Process -Id $RightProcessId
    if ($left.ProcessName -notmatch 'Antigravity' -or $right.ProcessName -notmatch 'ChatGPT|Codex') {
        throw 'Expected Antigravity on left and Codex/ChatGPT on right.'
    }
    if ($left.MainWindowHandle -eq 0 -or $right.MainWindowHandle -eq 0) { throw 'Selected process has no visible main window.' }
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class AiLoopWindows {
    [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr h, int x, int y, int w, int hgt, bool repaint);
}
'@
    $area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $half = [int]($area.Width / 2)
    [AiLoopWindows]::MoveWindow($left.MainWindowHandle, $area.X, $area.Y, $half, $area.Height, $true) | Out-Null
    [AiLoopWindows]::MoveWindow($right.MainWindowHandle, $area.X + $half, $area.Y, $area.Width - $half, $area.Height, $true) | Out-Null
} elseif ($Action -eq 'finish') {
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call status
    Write-Output 'Inspect the checkpoint, test report and diff. Commit or integrate only after explicit human approval.'
    Write-Output 'No merge, reset, deletion, push or process termination is performed by this helper.'
    Write-Output 'Keep the worktree and .ai-loop evidence until integration is verified; clean removal instructions are in docs/ai-loop-quickstart.md.'
} else {
    $callName = @{ stop = 'pause'; resume = 'resume'; status = 'status' }[$Action]
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call $callName
    if ($LASTEXITCODE -ne 0) { throw "Controller $callName failed" }
}

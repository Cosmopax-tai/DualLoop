[CmdletBinding()]
param(
    [ValidateSet('start', 'reset', 'clean', 'bind', 'rebind', 'handoff', 'swap', 'recover', 'stop', 'resume', 'status', 'finish', 'layout')]
    [string]$Action = 'status',
    [ValidatePattern('^[a-z0-9][a-z0-9-]{0,47}$')]
    [string]$Name = 'work',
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

function Resolve-CodexSessionId {
    param([string]$Raw)
    if ([string]::IsNullOrWhiteSpace($Raw)) {
        throw 'Provide a Codex thread UUID or codex://threads/<UUID> link via -SessionId.'
    }
    $trimmed = $Raw.Trim()
    if ($trimmed -match '^(?i)(?:codex://threads/)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[/?#].*)?$') {
        return $Matches[1].ToLowerInvariant()
    }
    throw 'Provide a valid Codex thread UUID or codex://threads/<UUID> link via -SessionId.'
}

function Write-RequestJson {
    param([string]$FileName, [hashtable]$Payload)
    $requestDir = Join-Path $repoRoot '.ai-loop/requests'
    New-Item -ItemType Directory -Path $requestDir -Force | Out-Null
    $requestPath = Join-Path $requestDir $FileName
    $json = $Payload | ConvertTo-Json -Depth 4
    [System.IO.File]::WriteAllText($requestPath, $json, [System.Text.UTF8Encoding]::new($false))
    return $requestPath
}

if ($Action -eq 'start') {
    $requestPath = Write-RequestJson -FileName 'create-worktree.json' -Payload @{ name = $Name }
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
    $requestPath = Write-RequestJson -FileName "$Action-worktree.json" -Payload @{ name = $Name }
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
    $resolvedSession = Resolve-CodexSessionId -Raw $SessionId
    $worktreePath = Join-Path $repoRoot ".ai-loop/worktrees/$Name"
    $payload = @{ worktree = $worktreePath; session_id = $resolvedSession }
    if ($Action -eq 'rebind') { $payload['handoff'] = $true }
    $requestPath = Write-RequestJson -FileName 'bind-worktree.json' -Payload $payload
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call bind --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw "Worktree $Action failed" }
} elseif ($Action -eq 'handoff') {
    $payload = if ($Reason) { @{ reason = $Reason } } else { @{} }
    $requestPath = Write-RequestJson -FileName 'handoff.json' -Payload $payload
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call handoff --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw 'Handoff failed' }
} elseif ($Action -eq 'swap') {
    $resolvedSession = Resolve-CodexSessionId -Raw $SessionId
    $handoffPayload = if ($Reason) { @{ reason = $Reason } } else { @{ reason = 'Context swap requested via worktree.ps1' } }
    $handoffPath = Write-RequestJson -FileName 'handoff.json' -Payload $handoffPayload
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call handoff --request $handoffPath
    if ($LASTEXITCODE -ne 0) { throw 'Swap step 1 (handoff) failed' }

    $worktreePath = Join-Path $repoRoot ".ai-loop/worktrees/$Name"
    $bindPath = Write-RequestJson -FileName 'bind-worktree.json' -Payload @{
        worktree = $worktreePath
        session_id = $resolvedSession
        handoff = $true
    }
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call bind --request $bindPath
    if ($LASTEXITCODE -ne 0) { throw 'Swap step 2 (rebind) failed' }

    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call resume
    if ($LASTEXITCODE -ne 0) { throw 'Swap step 3 (resume) failed' }
    Write-Output "已切换工位 $Name 至新会话 $resolvedSession 并恢复运行。"
} elseif ($Action -eq 'recover') {
    $requestPath = Write-RequestJson -FileName 'recover.json' -Payload @{
        acknowledgement = 'I stopped the desktop task and inspected the worktree'
    }
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call recover --request $requestPath
    if ($LASTEXITCODE -ne 0) { throw 'Controller recover failed' }
    Write-Output '已完成人工熔断恢复：绑定已清空且控制器保持暂停。请核对干净工位后重新绑定并 resume。'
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
} elseif ($Action -eq 'status') {
    $raw = (& $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call status) -join "`n"
    if ($LASTEXITCODE -ne 0) { throw 'Controller status failed' }
    try {
        $parsed = $raw | ConvertFrom-Json
        if ($parsed.summary_zh) { Write-Output "状态：$($parsed.summary_zh)" }
        if ($parsed.next_action_zh) { Write-Output "下一步：$($parsed.next_action_zh)" }
    } catch {
        # Fallback to raw JSON output only.
    }
    Write-Output $raw
} else {
    $callName = @{ stop = 'pause'; resume = 'resume' }[$Action]
    & $pythonPath -X utf8 -B $bridgePath --repo $repoRoot --call $callName
    if ($LASTEXITCODE -ne 0) { throw "Controller $callName failed" }
}

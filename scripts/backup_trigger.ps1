<#
.SYNOPSIS
    本机兜底触发：确认当天日报已发出，没发出就手动触发一次 GitHub Actions。

.DESCRIPTION
    GitHub 的 schedule 事件会在高峰期被整场丢弃（2026-08-07 就漏发了一天，
    且没有任何 run 记录）。仓库内已经排了 5 个班次 + 一个巡检，但它们全都跑在
    GitHub 自己的调度器上——调度器本身出问题时，这些都指望不上。

    这个脚本跑在本机的任务计划程序里，是唯一不依赖 GitHub 调度器的那条通道。
    它只负责"催一下"，真正的防重复由仓库代码里的幂等守卫负责：
    当天已成功发过时，被触发的运行会在 15 秒内直接跳过。

.PARAMETER Register
    把本脚本注册为每天 07:10 运行的 Windows 计划任务（开机错过会补跑）。

.PARAMETER Unregister
    删除该计划任务。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\backup_trigger.ps1 -Register
    powershell -ExecutionPolicy Bypass -File scripts\backup_trigger.ps1
#>
[CmdletBinding()]
param(
    [switch]$Register,
    [switch]$Unregister
)

$ErrorActionPreference = 'Stop'
$TaskName = 'YYY_AI_MorningBrief_BackupTrigger'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Workflow = 'daily-ai-news.yml'

function Write-Log {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Output $line
    $logDir = Join-Path $RepoRoot 'data'
    if (Test-Path $logDir) {
        Add-Content -Path (Join-Path $logDir 'backup_trigger.log') -Value $line -Encoding utf8
    }
}

if ($Register) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`"" `
        -WorkingDirectory $RepoRoot
    # 07:10 已过主班次预计送达时间；此时仍未收到就说明 GitHub 那边没跑
    $trigger = New-ScheduledTaskTrigger -Daily -At '07:10'
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
        -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Description 'AI盘前情报：GitHub 调度器漏发时的本机兜底触发' -Force | Out-Null
    Write-Log "计划任务已注册：$TaskName（每天 07:10，错过开机后补跑）"
    return
}

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Log "计划任务已删除：$TaskName"
    return
}

$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    Write-Log '未找到 gh CLI，无法触发。请安装 GitHub CLI 并执行 gh auth login。'
    exit 1
}

Set-Location $RepoRoot

# 先看远端 run_logs.json 里今天有没有成功记录，避免无谓地空跑一次 Actions
$today = (Get-Date).ToString('yyyy-MM-dd')
$alreadySent = $false
try {
    $raw = gh api "repos/:owner/:repo/contents/data/run_logs.json?ref=main" --jq '.content'
    if ($LASTEXITCODE -eq 0 -and $raw) {
        $json = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String(($raw -replace '\s', '')))
        foreach ($entry in ($json | ConvertFrom-Json)) {
            if ($entry.run_date -eq $today -and $entry.email_sent -eq $true -and $entry.dry_run -ne $true) {
                $alreadySent = $true
                break
            }
        }
    }
} catch {
    Write-Log "读取远端运行日志失败（$($_.Exception.Message)），按未发送处理。"
}

if ($alreadySent) {
    Write-Log "$today 的日报已成功发出，无需兜底触发。"
    exit 0
}

Write-Log "$today 尚无成功投递记录，触发 $Workflow ..."
gh workflow run $Workflow --ref main
if ($LASTEXITCODE -eq 0) {
    Write-Log '已触发。仓库内的幂等守卫会防止重复发送。'
} else {
    Write-Log '触发失败，请检查 gh 登录状态与仓库权限。'
    exit 1
}

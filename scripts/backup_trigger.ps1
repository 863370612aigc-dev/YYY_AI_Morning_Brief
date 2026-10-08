<#
.SYNOPSIS
    本机兜底触发：确认当天日报已发出，没发出就手动触发一次 GitHub Actions。

.PARAMETER Register
    把本脚本注册为每天 07:10 运行的 Windows 计划任务（开机错过会补跑）。

.PARAMETER Unregister
    删除该计划任务。

.PARAMETER CheckOnly
    只巡检当天投递和相关 workflow 状态，不触发 workflow。
#>
[CmdletBinding()]
param(
    [switch]$Register,
    [switch]$Unregister,
    [switch]$CheckOnly,
    [string]$GhPath,
    [string]$GitPath
)

$ErrorActionPreference = 'Stop'
$TaskName = 'YYY_AI_MorningBrief_BackupTrigger'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Workflow = 'daily-ai-news.yml'
$script:GhExecutable = $null
$script:GitExecutable = $null
$script:InjectedGhToken = $false
$script:OriginalGhToken = [Environment]::GetEnvironmentVariable('GH_TOKEN', 'Process')
$script:NativeExitCode = 0

function Write-Log {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Output $line
    $configuredLog = [Environment]::GetEnvironmentVariable('BACKUP_TRIGGER_LOG_PATH', 'Process')
    if ($configuredLog) {
        $logPath = $configuredLog
    } else {
        $logPath = Join-Path (Join-Path $RepoRoot 'data') 'backup_trigger.log'
    }
    $logDir = Split-Path -Parent $logPath
    if ($logDir -and (Test-Path $logDir)) {
        Add-Content -Path $logPath -Value $line -Encoding utf8
    }
}

function Resolve-ToolPath {
    param(
        [string]$ExplicitPath,
        [string]$CommandName
    )
    if ($ExplicitPath) {
        if (-not (Test-Path -LiteralPath $ExplicitPath -PathType Leaf)) {
            throw "找不到指定的 $CommandName：$ExplicitPath"
        }
        return (Resolve-Path -LiteralPath $ExplicitPath).Path
    }
    $command = Get-Command $CommandName -ErrorAction SilentlyContinue
    if (-not $command) { return $null }
    return $command.Source
}

function Invoke-Gh {
    param([string[]]$Arguments)
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $output = & $script:GhExecutable @Arguments 2>$null
        $script:NativeExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    return $output
}

function Get-GcmCredential {
    if (-not $script:GitExecutable) { return $null }
    $request = "protocol=https`nhost=github.com`n`n"
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $credentialOutput = $request | & $script:GitExecutable -c 'credential.interactive=never' credential fill 2>$null
        $script:NativeExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($script:NativeExitCode -ne 0 -or -not $credentialOutput) { return $null }
    $username = $null
    $password = $null
    foreach ($line in $credentialOutput) {
        if ($line -like 'username=*') { $username = $line.Substring(9) }
        if ($line -like 'password=*') { $password = $line.Substring(9) }
    }
    if (-not $username -or -not $password) { return $null }
    return [pscustomobject]@{ Username = $username; Password = $password }
}

function Ensure-GhAuth {
    $null = Invoke-Gh @('auth', 'status', '--hostname', 'github.com')
    if ($script:NativeExitCode -eq 0) { return }

    $credential = Get-GcmCredential
    if (-not $credential) {
        throw 'gh 登录不可用，且 Git Credential Manager 没有可用的 GitHub 凭据。'
    }
    $env:GH_TOKEN = $credential.Password
    $script:InjectedGhToken = $true

    $userOutput = Invoke-Gh @('api', 'user', '--jq', '.login')
    if ($script:NativeExitCode -ne 0 -or -not $userOutput) {
        throw 'GCM 凭据验证失败，无法读取 GitHub 账户。'
    }
    $actualUser = (($userOutput -join "`n").Trim())
    if ($actualUser -ne $credential.Username) {
        throw "GitHub 账户不匹配：GCM 账户为 $($credential.Username)，API 返回账户为 $actualUser。"
    }
}

function Restore-GhToken {
    if (-not $script:InjectedGhToken) { return }
    if ($null -eq $script:OriginalGhToken) {
        Remove-Item Env:GH_TOKEN -ErrorAction SilentlyContinue
    } else {
        $env:GH_TOKEN = $script:OriginalGhToken
    }
}

function Get-RemoteRunLog {
    $rawOutput = Invoke-Gh @('api', 'repos/:owner/:repo/contents/data/run_logs.json?ref=main', '--jq', '.content')
    if ($script:NativeExitCode -ne 0 -or -not $rawOutput) {
        throw '读取远端运行日志失败。'
    }
    try {
        $encoded = (($rawOutput -join '') -replace '\s', '')
        $decoded = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
        $trimmed = $decoded.Trim()
        if ($trimmed.Length -eq 0 -or $trimmed[0] -ne '[') {
            throw '顶层不是数组。'
        }
        if ($trimmed -match '^\[\s*\]$') { return @() }
        $parsed = $decoded | ConvertFrom-Json
        if ($null -eq $parsed) { throw '顶层不是数组。' }
        $entries = @($parsed)
        foreach ($entry in $entries) {
            if ($null -eq $entry -or [string]::IsNullOrWhiteSpace([string]$entry.run_date) -or
                -not ([string]$entry.run_date -match '^\d{4}-\d{2}-\d{2}$') -or
                $null -eq $entry.email_sent -or $entry.email_sent.GetType().Name -ne 'Boolean') {
                throw '日志记录格式无效。'
            }
        }
        return $entries
    } catch {
        throw '读取远端运行日志失败：数据格式无效。'
    }
}

function Test-TodaySent {
    param([object[]]$Entries, [string]$Today)
    foreach ($entry in $Entries) {
        if ($entry.run_date -eq $Today -and $entry.email_sent -eq $true -and $entry.dry_run -ne $true) {
            return $true
        }
    }
    return $false
}

function Get-ActiveRun {
    param([string]$Today)
    $rawOutput = Invoke-Gh @('run', 'list', '--workflow', $Workflow, '--limit', '20', '--json', 'status,createdAt')
    if ($script:NativeExitCode -ne 0 -or -not $rawOutput) {
        throw '读取 workflow 运行状态失败。'
    }
    $runText = ($rawOutput -join "`n").Trim()
    if ($runText.Length -eq 0 -or $runText[0] -ne '[') {
        throw '读取 workflow 运行状态失败：顶层不是数组。'
    }
    if ($runText -match '^\[\s*\]$') { return $null }
    try { $parsedRuns = $runText | ConvertFrom-Json }
    catch { throw '读取 workflow 运行状态失败：数据格式无效。' }
    if ($null -eq $parsedRuns) { throw '读取 workflow 运行状态失败：顶层不是数组。' }
    $runs = @($parsedRuns)
    $activeStatuses = @('queued', 'in_progress', 'waiting', 'requested', 'pending')
    $knownStatuses = $activeStatuses + @('completed')
    foreach ($run in $runs) {
        if ($null -eq $run) { throw '读取 workflow 运行状态失败：记录为空。' }
        $status = ([string]$run.status).ToLowerInvariant()
        if ($knownStatuses -notcontains $status) { throw '读取 workflow 运行状态失败：状态无效。' }
        try { $runDate = ([DateTimeOffset]::Parse([string]$run.createdAt)).ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd') }
        catch { throw '读取 workflow 运行状态失败：createdAt 无效。' }
        if ($activeStatuses -contains $status -and $runDate -eq $Today) { return $run }
    }
    return $null
}

function Register-BackupTask {
    $resolvedGh = Resolve-ToolPath $GhPath 'gh'
    $resolvedGit = Resolve-ToolPath $GitPath 'git'
    if (-not $resolvedGh -or -not $resolvedGit) {
        throw '注册计划任务前必须找到 gh 和 git。'
    }
    $powershellPath = Join-Path $PSHome 'powershell.exe'
    $arguments = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -GhPath "{1}" -GitPath "{2}"' -f $PSCommandPath, $resolvedGh, $resolvedGit
    $action = New-ScheduledTaskAction -Execute $powershellPath -Argument $arguments -WorkingDirectory $RepoRoot
    $trigger = New-ScheduledTaskTrigger -Daily -At '07:10'
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
        -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Settings $settings -Description 'AI盘前情报：GitHub 调度器漏发时的本机兜底触发' -Force | Out-Null
    Write-Log "计划任务已注册：$TaskName（每天 07:10，错过开机后补跑）"
}

$exitCode = 0
try {
    if ($Register) {
        Register-BackupTask
    } elseif ($Unregister) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Log "计划任务已删除：$TaskName"
    } else {
        $script:GhExecutable = Resolve-ToolPath $GhPath 'gh'
        $script:GitExecutable = Resolve-ToolPath $GitPath 'git'
        if (-not $script:GhExecutable) { throw '未找到 gh CLI，无法触发。' }
        Set-Location $RepoRoot
        Ensure-GhAuth

        $today = (Get-Date).ToString('yyyy-MM-dd')
        $entries = Get-RemoteRunLog
        if (Test-TodaySent $entries $today) {
            Write-Log "$today 的日报已成功发出，无需兜底触发。"
        } else {
            $activeRun = Get-ActiveRun $today
            if ($activeRun) {
                Write-Log "$today 的日报尚无成功记录，但相关 workflow 正在运行（$($activeRun.status)），暂不重复触发。"
            } elseif ($CheckOnly) {
                Write-Log "$today 尚无成功投递记录，当前可触发 $Workflow（CheckOnly，未触发）。"
            } else {
                Write-Log "$today 尚无成功投递记录，触发 $Workflow ..."
                $null = Invoke-Gh @('workflow', 'run', $Workflow, '--ref', 'main')
                if ($script:NativeExitCode -ne 0) { throw 'workflow 触发失败。' }
                Write-Log '已触发。仓库内的幂等守卫会防止重复发送。'
            }
        }
    }
} catch {
    Write-Log "错误：$($_.Exception.Message)"
    $exitCode = 1
} finally {
    Restore-GhToken
}

exit $exitCode

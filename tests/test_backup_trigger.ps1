[CmdletBinding()]
param(
    [ValidateSet('', 'sent', 'dispatch', 'empty-logs', 'check-only', 'api-failure', 'bad-json', 'bad-record', 'active-utc', 'runs-shape-failure', 'gcm-fallback', 'account-mismatch', 'no-credentials')]
    [string]$Case
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$scriptUnderTest = Join-Path $repoRoot 'scripts/backup_trigger.ps1'

if (-not $Case) {
    $cases = @('sent', 'dispatch', 'empty-logs', 'check-only', 'api-failure', 'bad-json', 'bad-record', 'active-utc', 'runs-shape-failure', 'gcm-fallback', 'account-mismatch', 'no-credentials')
    foreach ($name in $cases) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Case $name
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    Write-Output 'PASS: backup_trigger behavior tests'
    exit 0
}

$testRoot = Join-Path ([IO.Path]::GetTempPath()) ('backup-trigger-' + $Case + '-' + [guid]::NewGuid().ToString('N'))
$fakeBin = Join-Path $testRoot 'bin'
New-Item -ItemType Directory -Path $fakeBin -Force | Out-Null
$oldPath = $env:Path
$oldGhToken = $env:GH_TOKEN
$env:Path = "$fakeBin;$oldPath"
$env:FAKE_GH_CALL_LOG = Join-Path $testRoot 'gh-calls.log'
$env:FAKE_GH_TOKEN_LOG = Join-Path $testRoot 'gh-token.log'
$env:FAKE_GH_API_FILE = Join-Path $testRoot 'gh-api-output.txt'
$env:FAKE_GH_USER = '863370612aigc-dev'
$env:FAKE_GH_RUNS = '[]'
$env:FAKE_GH_AUTH = ''
$env:FAKE_GH_API_FAIL = ''
$env:FAKE_GIT_CREDENTIAL_FAIL = ''
$env:FAKE_GIT_USERNAME = '863370612aigc-dev'
$env:FAKE_GIT_PASSWORD = 'gcm-secret-token'
$env:BACKUP_TRIGGER_LOG_PATH = Join-Path $testRoot 'backup-trigger.log'

$fakeGh = @'
@echo off
setlocal
if defined FAKE_GH_CALL_LOG echo %*>>"%FAKE_GH_CALL_LOG%"
if /I "%~1"=="auth" (
  if /I "%FAKE_GH_AUTH%"=="fail" goto authfail
  exit /b 0
)
if /I "%~1"=="api" (
  if /I "%~2"=="user" (
    if defined FAKE_GH_TOKEN_LOG echo %GH_TOKEN%>>"%FAKE_GH_TOKEN_LOG%"
    echo %FAKE_GH_USER%
    exit /b 0
  )
  if /I "%FAKE_GH_API_FAIL%"=="1" exit /b 1
  for /f "usebackq delims=" %%A in ("%FAKE_GH_API_FILE%") do echo %%A
  exit /b 0
)
if /I "%~1"=="run" if /I "%~2"=="list" (
  if defined FAKE_GH_CALL_LOG echo runs=%FAKE_GH_RUNS%>>"%FAKE_GH_CALL_LOG%"
  echo %FAKE_GH_RUNS%
  exit /b 0
)
if /I "%~1"=="workflow" if /I "%~2"=="run" (
  if defined FAKE_GH_CALL_LOG echo workflow-dispatch>>"%FAKE_GH_CALL_LOG%"
  exit /b 0
)
exit /b 0
:authfail
echo fake auth failure 1>&2
exit /b 1
'@
Set-Content -Path (Join-Path $fakeBin 'gh.cmd') -Value $fakeGh -Encoding ascii

$fakeGit = @'
@echo off
setlocal
if /I "%~1"=="-c" goto credential
if /I "%~1"=="credential" goto credential
exit /b 0
:credential
if /I "%FAKE_GIT_CREDENTIAL_FAIL%"=="1" exit /b 1
if /I "%~1"=="-c" goto emit
if /I "%~1"=="credential" if /I "%~2"=="fill" goto emit
exit /b 0
:emit
  if /I "%FAKE_GIT_CREDENTIAL_FAIL%"=="1" exit /b 1
  echo protocol=https
  echo host=github.com
  echo username=%FAKE_GIT_USERNAME%
  echo password=%FAKE_GIT_PASSWORD%
  exit /b 0
'@
Set-Content -Path (Join-Path $fakeBin 'git.cmd') -Value $fakeGit -Encoding ascii

function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw "ASSERT FAILED: $Message" }
}

function Set-ApiText {
    param([string]$Text)
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Text))
    Set-Content -Path $env:FAKE_GH_API_FILE -Value $encoded -Encoding ascii
}

function Set-ApiArray {
    param([object[]]$Entries)
    Set-ApiText (ConvertTo-Json -InputObject @($Entries) -Compress)
}

function Invoke-Target {
    param([switch]$CheckOnly)
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $scriptUnderTest)
    if ($CheckOnly) { $arguments += '-CheckOnly' }
    $output = (& powershell.exe @arguments 2>&1 | Out-String)
    [pscustomobject]@{
        ExitCode = $LASTEXITCODE
        Output = $output
        Log = if (Test-Path $env:BACKUP_TRIGGER_LOG_PATH) { Get-Content -Raw $env:BACKUP_TRIGGER_LOG_PATH } else { '' }
        Calls = if (Test-Path $env:FAKE_GH_CALL_LOG) { Get-Content -Raw $env:FAKE_GH_CALL_LOG } else { '' }
        TokenProbe = if (Test-Path $env:FAKE_GH_TOKEN_LOG) { Get-Content -Raw $env:FAKE_GH_TOKEN_LOG } else { '' }
    }
}

try {
    $today = (Get-Date).ToString('yyyy-MM-dd')
    Set-ApiArray @([pscustomobject]@{ run_date = '2026-10-06'; email_sent = $true; dry_run = $false })

    switch ($Case) {
        'sent' {
            Set-ApiArray @([pscustomobject]@{ run_date = $today; email_sent = $true; dry_run = $false })
            $result = Invoke-Target
            Assert-True ($result.ExitCode -eq 0) '已发场景应成功退出'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '已发场景不得触发 workflow'
        }
        'dispatch' {
            $result = Invoke-Target
            Assert-True ($result.ExitCode -eq 0) '未发场景应成功退出'
            Assert-True ($result.Calls.Contains('workflow-dispatch')) '未发场景应触发一次 workflow'
        }
        'empty-logs' {
            Set-ApiText '[]'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -eq 0) '合法空日志应允许触发'
            Assert-True ($result.Calls.Contains('workflow-dispatch')) '合法空日志应触发一次 workflow'
        }
        'check-only' {
            $result = Invoke-Target -CheckOnly
            Assert-True ($result.ExitCode -eq 0) 'CheckOnly 应成功退出'
            Assert-True ($result.Log.Contains('可触发')) 'CheckOnly 应报告可触发状态'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) 'CheckOnly 不得触发 workflow'
        }
        'api-failure' {
            $env:FAKE_GH_API_FAIL = '1'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -ne 0) '远端日志读取失败应非零退出'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '远端日志读取失败不得触发 workflow'
        }
        'bad-json' {
            Set-ApiText 'not-json'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -ne 0) '坏 JSON 应非零退出'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '坏 JSON 不得触发 workflow'
        }
        'bad-record' {
            Set-ApiText '[{"run_date":"' + $today + '","email_sent":"yes","dry_run":false}]'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -ne 0) '坏记录应非零退出'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '坏记录不得触发 workflow'
        }
        'active-utc' {
            $localRunTime = [DateTimeOffset]::Parse($today + 'T07:05:00+08:00')
            $utcRunTime = $localRunTime.ToUniversalTime()
            $env:FAKE_GH_RUNS = ConvertTo-Json -InputObject @([pscustomobject]@{ status = 'queued'; createdAt = $utcRunTime.ToString('o') }) -Compress
            $result = Invoke-Target
            Assert-True ($result.ExitCode -eq 0) '北京今天 07:05 的 queued run 应安全退出'
            Assert-True ($result.Log.Contains('正在运行')) ('活动 run 应记录正在运行；exit=' + $result.ExitCode + '; output=' + $result.Output + '; calls=' + $result.Calls)
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '活动 run 不得重复触发 workflow'
        }
        'runs-shape-failure' {
            $invalidRuns = @(
                '{"status":"queued","createdAt":"' + $today + 'T00:00:00Z"}',
                'null',
                '[{"status":"queued","createdAt":"not-a-date"}]',
                '[{"status":"unknown","createdAt":"' + $today + 'T00:00:00Z"}]'
            )
            foreach ($runsText in $invalidRuns) {
                $env:FAKE_GH_RUNS = $runsText
                Remove-Item $env:FAKE_GH_CALL_LOG -Force -ErrorAction SilentlyContinue
                $result = Invoke-Target
                Assert-True ($result.ExitCode -ne 0) '异常 run 列表应非零退出'
                Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '异常 run 列表不得触发 workflow'
            }
        }
        'gcm-fallback' {
            $env:FAKE_GH_AUTH = 'fail'
            $env:GH_TOKEN = 'original-token'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -eq 0) ('gh 失效时应复用 GCM 凭据；output=' + $result.Output + '; calls=' + $result.Calls)
            Assert-True ($result.Calls.Contains('workflow-dispatch')) 'GCM 凭据验证后应允许触发'
            Assert-True ($result.TokenProbe.Trim() -eq 'gcm-secret-token') ('gh 应收到 GCM token；probe=' + $result.TokenProbe + '; output=' + $result.Output + '; calls=' + $result.Calls)
            Assert-True ($env:GH_TOKEN -eq 'original-token') '父进程 GH_TOKEN 应保持不变'
            Assert-True (-not $result.Output.Contains('gcm-secret-token')) '输出不得泄漏 token'
            Assert-True (-not $result.Log.Contains('gcm-secret-token')) '日志不得泄漏 token'
        }
        'account-mismatch' {
            $env:FAKE_GH_AUTH = 'fail'
            $env:FAKE_GH_USER = 'different-account'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -ne 0) '账户不匹配应非零退出'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '账户不匹配不得触发 workflow'
        }
        'no-credentials' {
            $env:FAKE_GH_AUTH = 'fail'
            $env:FAKE_GIT_CREDENTIAL_FAIL = '1'
            $result = Invoke-Target
            Assert-True ($result.ExitCode -ne 0) '无 GCM 凭据应非零退出'
            Assert-True (-not $result.Calls.Contains('workflow-dispatch')) '无凭据不得触发 workflow'
        }
        default { throw "未知测试场景：$Case" }
    }
    Write-Output "PASS: $Case"
} finally {
    $env:Path = $oldPath
    if ($null -eq $oldGhToken) { Remove-Item Env:GH_TOKEN -ErrorAction SilentlyContinue }
    else { $env:GH_TOKEN = $oldGhToken }
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    $resolvedTestRoot = [IO.Path]::GetFullPath($testRoot)
    $tempPrefix = $tempRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    $leaf = ([IO.DirectoryInfo]$resolvedTestRoot).Name
    if (-not $resolvedTestRoot.StartsWith($tempPrefix, [StringComparison]::OrdinalIgnoreCase) -or
        $leaf -notmatch '^backup-trigger-.+-[0-9a-f]{32}$') {
        throw "拒绝删除非预期测试目录：$resolvedTestRoot"
    }
    Remove-Item -LiteralPath $resolvedTestRoot -Recurse -Force -ErrorAction SilentlyContinue
}

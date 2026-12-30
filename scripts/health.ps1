#Requires -Version 5.1
<#
.SYNOPSIS
  本地私服健康检查（只读，不修改任何状态）。

.DESCRIPTION
  检查：
  - 443 (HTTPS 游戏服) / 8899 (Admin API) / 9900 (TCP/UDP 联机网关) 是否监听；
  - 通过本机证书访问 https://localhost/ServerNowTime 是否返回 200；
  - http://127.0.0.1:8899/auth/api/me 是否返回 200；
  - 环境自检结果（证书、隔离目录、Python、游戏目录、原版备份）；
  - 游戏进程是否在运行。
  任何一项失败都会返回非零退出码，适合作为自动化测试后的校验。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\health.ps1
#>
param([switch]$Json)
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
$report = [ordered]@{
  ok              = $true
  root            = $Root
  ports           = [ordered]@{}
  https           = [ordered]@{ ok = $false; detail = '' }
  admin           = [ordered]@{ ok = $false; detail = '' }
  environment     = $null
  game_running    = $false
  game_pids       = @()
  checked_at      = (Get-Date).ToString('o')
}

$expectedPorts = @(443, 8899, 9900)
foreach ($port in $expectedPorts) {
  $listening = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
  $report.ports["$port"] = ($listening.Count -gt 0)
  if ($listening.Count -eq 0) { $report.ok = $false }
}

# curl.exe 使用 Windows Schannel，会读取当前用户受信任根证书（我们的证书装在这里）。
$curl = Join-Path $env:SystemRoot 'System32\curl.exe'
if (-not (Test-Path -LiteralPath $curl)) { $curl = 'curl.exe' }
try {
  $nowRaw = & $curl -sS --max-time 8 -w "`n%{http_code}" https://localhost/ServerNowTime 2>$null
  $nowText = ($nowRaw | Out-String).Trim()
  $lines = @($nowText -split '\r?\n')
  $code = ([string]$lines[-1]).Trim()
  if ($code -eq '200' -and $nowText -match 'serverNowTime') {
    $report.https.ok = $true
    $report.https.detail = 'ServerNowTime 200'
  } else {
    $report.https.detail = "HTTP $code"
    $report.ok = $false
  }
} catch {
  $report.https.detail = $_.Exception.Message
  $report.ok = $false
}

try {
  $me = Invoke-WebRequest -Uri 'http://127.0.0.1:8899/auth/api/me' -UseBasicParsing -TimeoutSec 8
  if ($me.StatusCode -eq 200) {
    $report.admin.ok = $true
    $report.admin.detail = 'Admin API 200'
  } else {
    $report.admin.detail = "HTTP $($me.StatusCode)"
    $report.ok = $false
  }
} catch {
  $report.admin.detail = $_.Exception.Message
  $report.ok = $false
}

try {
  $checkOut = & (Get-BD2PsExe) -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'launcher\setup_env.ps1') -Action check 2>$null
  $jsonText = ($checkOut | Out-String)
  $idx = $jsonText.IndexOf('{')
  if ($idx -ge 0) {
    $report.environment = ($jsonText.Substring($idx) | ConvertFrom-Json)
    if (-not $report.environment.all_ready) { $report.ok = $false }
  }
} catch { }

$gameProcs = @(Get-Process -Name 'BrownDust*' -ErrorAction SilentlyContinue)
$report.game_running = ($gameProcs.Count -gt 0)
$report.game_pids = @($gameProcs | ForEach-Object { [int]$_.Id })

if ($Json) {
  $report | ConvertTo-Json -Depth 8
} else {
  Write-Host ("[health] overall: {0}" -f $(if ($report.ok) { 'OK' } else { 'FAILED' }))
  Write-Host ("  443={0}  8899={1}  9900={2}" -f $report.ports['443'], $report.ports['8899'], $report.ports['9900'])
  Write-Host ("  https: {0} ({1})" -f $(if ($report.https.ok) { 'OK' } else { 'FAIL' }), $report.https.detail)
  Write-Host ("  admin: {0} ({1})" -f $(if ($report.admin.ok) { 'OK' } else { 'FAIL' }), $report.admin.detail)
  if ($report.environment) {
    Write-Host ("  env: all_ready={0} cert={1} junction={2} integrity={3} ({4})" -f $report.environment.all_ready, $report.environment.cert.ok, $report.environment.state_junction.ok, $report.environment.integrity.ok, $report.environment.integrity.level)
  }
  Write-Host ("  game: running={0} pids={1}" -f $report.game_running, ($report.game_pids -join ','))
}
if (-not $report.ok) { exit 1 }
exit 0

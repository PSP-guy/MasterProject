#Requires -Version 5.1
<#
.SYNOPSIS
  运行本地私服回归测试，并把日志写入 artifacts/test-<timestamp>.log。

.DESCRIPTION
  默认调用 server/tools/run_regression.py --suite all（上游 199 项 + 本项目新增测试）。
  测试使用隔离临时 SQLite / 临时端口 / mock HTTP，不会触碰真实存档、真实游戏目录或运行中的服务。
  -Suite 可选：all / quick / tx / saves / economy / multiaccount / multiplayer / launcher / arch
  如果运行中的服务挡住了测试端口，请先用 scripts\stop.ps1 -ServerOnly 停止服务。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -Suite quick
#>
param(
  [string]$Suite = 'all',
  [switch]$NoLog
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
$py = Get-BD2PythonExe
if (-not $py -or -not (Test-Path -LiteralPath $py)) { throw '未找到 Python 运行时。' }
$runner = Join-Path $Root 'server\tools\run_regression.py'
if (-not (Test-Path -LiteralPath $runner)) { throw "缺少测试入口: $runner" }
$artifactDir = Join-Path $Root 'artifacts'
if (-not (Test-Path -LiteralPath $artifactDir)) { New-Item -ItemType Directory -Force -Path $artifactDir | Out-Null }
$logPath = Join-Path $artifactDir ("test-{0}-{1}.log" -f ($Suite -replace '[^A-Za-z0-9_.-]', '_'), (Get-Date -Format 'yyyyMMdd-HHmmss'))
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$prevEA = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
  if ($NoLog) {
    & $py -X utf8 $runner --suite $Suite -v
  } else {
    & $py -X utf8 $runner --suite $Suite -v 2>&1 | Tee-Object -FilePath $logPath
  }
  $code = $LASTEXITCODE
} finally {
  $ErrorActionPreference = $prevEA
}
if (-not $NoLog) { Write-Host ("[test] log: {0}" -f $logPath) }
if ($code -ne 0) {
  Write-Host ("[test] FAILED (exit={0})" -f $code)
  exit $code
}
Write-Host '[test] PASS'
exit 0

#Requires -Version 5.1
<#
.SYNOPSIS
  构建可分发绿色包（BD2LocalSuite-*.zip），不包含本机存档、官方 DLL、日志与本机配置。

.DESCRIPTION
  调用 scripts/package.py：只收集源码、静态表、离线运行时与工具；明确排除
  backups/、client/state/、client/profiles/、server/state 数据、server/logs/、
  server/cdn/、server/gamedata 生成物、work/、artifacts/、launcher/config.json 与官方客户端二进制。
  输出默认到 dist/；打印文件数、未压缩大小、zip 大小与 SHA-256，并生成 .files.txt / .sha256.txt 清单。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\package.ps1
#>
param([string]$Out)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
$py = Get-BD2PythonExe
if (-not $py -or -not (Test-Path -LiteralPath $py)) { throw '未找到 Python 运行时。' }
$tool = Join-Path $Root 'scripts\package.py'
if (-not (Test-Path -LiteralPath $tool)) { throw "缺少打包脚本: $tool" }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$rest = @()
if ($Out) { $rest = @('--out', $Out) }
& $py -X utf8 $tool @rest
exit $LASTEXITCODE

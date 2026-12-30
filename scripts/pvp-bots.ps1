#Requires -Version 5.1
<#
.SYNOPSIS
  PvP / 黄金竞技场本地脚本对手配置工具入口（只读：validate / list / match）。

.DESCRIPTION
  透传参数给 server/tools/pvp_bots_cli.py。
  示例：
    scripts\pvp-bots.ps1 validate
    scripts\pvp-bots.ps1 list
    scripts\pvp-bots.ps1 match --mode pvp --rng-seed 12345
  自定义对手：编辑 server/config/pvp_bots.json，或设置 BD2_PVP_BOTS_CONFIG 指向你的 JSON。
  详见 docs/PVP_BOTS.md。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\pvp-bots.ps1 list
#>
param(
  [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
$py = Get-BD2PythonExe
if (-not $py -or -not (Test-Path -LiteralPath $py)) { throw '未找到 Python 运行时。' }
$tool = Join-Path $Root 'server\tools\pvp_bots_cli.py'
if (-not (Test-Path -LiteralPath $tool)) { throw "缺少 PvP 对手工具: $tool" }
if (-not $Rest -or $Rest.Count -eq 0) { $Rest = @('list') }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
& $py -X utf8 $tool @Rest
exit $LASTEXITCODE

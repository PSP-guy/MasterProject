#Requires -Version 5.1
<#
.SYNOPSIS
  调用“原版游戏更新跟随管线”（server/tools/update_from_official.py）。

.DESCRIPTION
  不传参数时等价于 status（只读、不联网）。
  常用：
    scripts\update.ps1 check             # 只读探测官服版本；有热更退出码 2，离线退出码 4
    scripts\update.ps1 apply --dry-run   # 演练（零写入）
    scripts\update.ps1 apply             # 自动备份→热更同步→校验；DLL 变化时拒绝并退出码 3
    scripts\update.ps1 rollback          # 回滚最近备份（仅配置/清单，不动存档）
    scripts\update.ps1 doctor --online   # 环境体检
  详见 docs/AUTO_UPDATE.md。所有参数原样透传。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\update.ps1 check --json
#>
param(
  [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
$py = Get-BD2PythonExe
if (-not $py -or -not (Test-Path -LiteralPath $py)) { throw '未找到 Python 运行时。' }
$tool = Join-Path $Root 'server\tools\update_from_official.py'
if (-not (Test-Path -LiteralPath $tool)) { throw "缺少更新工具: $tool" }
if (-not $Rest -or $Rest.Count -eq 0) { $Rest = @('status') }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
& $py -X utf8 $tool @Rest
exit $LASTEXITCODE

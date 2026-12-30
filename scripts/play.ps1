#Requires -Version 5.1
<#
.SYNOPSIS
  一键启动本地私服客户端（等价于启动器上的「打开自建服客户端」）。

.DESCRIPTION
  步骤：bootstrap（幂等）→ client/launch.ps1 -Mode private。
  launch.ps1 会：关闭正在运行的游戏 → 校验/应用客户端补丁与插件 → 切换隔离存档 →
  增量同步官服热更（可在 launcher/config.json 设置 skip_hotfix_sync=true 跳过）→
  启动本地服务端 443/8899/9900 → 通过 explorer.exe 拉起游戏。

  如果游戏目录本身带 Low 完整性标签（少见的受限安装），首次初始化可能需要一次 UAC；
  普通安装（无显式标签且当前用户可写）不会请求管理员权限。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\play.ps1
#>
param(
  [string]$GameDir = '',
  [string]$CacheDir = '',
  [switch]$SkipBootstrap,
  [switch]$NoPause
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $Root 'client\env_config.ps1'))) {
  throw "未找到项目文件：$Root\client\env_config.ps1。请在解压后的完整项目根目录运行。"
}
. (Join-Path $Root 'client\env_config.ps1')
$PsExe = Get-BD2PsExe
if (-not $SkipBootstrap) {
  $bootArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'scripts\bootstrap.ps1'))
  if ($GameDir) { $bootArgs += @('-GameDir', $GameDir) }
  if ($CacheDir) { $bootArgs += @('-CacheDir', $CacheDir) }
  & $PsExe @bootArgs
  if ($LASTEXITCODE -ne 0) {
    throw "bootstrap 失败（exit=$LASTEXITCODE），已中止启动。"
  }
}
$GameDir = Get-BD2GameDir -Explicit $GameDir
$launchArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'client\launch.ps1'),
  '-Mode', 'private', '-GameDir', $GameDir)
if ($NoPause) { $launchArgs += '-NoPause' }
& $PsExe @launchArgs
exit $LASTEXITCODE

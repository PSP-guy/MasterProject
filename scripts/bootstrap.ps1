#Requires -Version 5.1
<#
.SYNOPSIS
  一键准备本地私服运行环境（无需管理员；仅在游戏目录被标记为受限时才需要 UAC）。

.DESCRIPTION
  本脚本是 launcher/setup_env.ps1 的稳定入口，面向用户和自动化：
  1. 解析游戏目录、官方资源缓存、内置 Python；
  2. 保存 launcher/config.json，避免每次手填路径；
  3. 调用 setup_env.ps1 -Action init：备份原版 DLL、信任当前用户本地 HTTPS 证书、
     建立双模式存档隔离、修正必要的完整性限制；
  4. 幂等：重复运行不会覆盖已有存档。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1 -GameDir "C:\Games\Browndust2\BrownDust2_10000002" -CacheDir "$env:USERPROFILE\AppData\LocalLow\Unity\Gamfs_BrownDust II"
#>
param(
  [string]$GameDir = '',
  [string]$CacheDir = '',
  [string]$PythonExe = '',
  [switch]$SkipInit
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $Root 'client\env_config.ps1'))) {
  throw "未找到项目文件：$Root\client\env_config.ps1。请在解压后的完整项目根目录运行。"
}
. (Join-Path $Root 'client\env_config.ps1')
$PsExe = Get-BD2PsExe
$GameDir = Get-BD2GameDir -Explicit $GameDir
if (-not $GameDir -or -not (Test-Path -LiteralPath (Join-Path $GameDir 'BrownDust II.exe'))) {
  throw "未找到 BrownDust II.exe。请用 -GameDir 指向官方 PC 客户端目录（含 BrownDust II.exe 的目录）。"
}
$CacheDir = Get-BD2CacheDir -Explicit $CacheDir -GameDir $GameDir
$PythonExe = Get-BD2PythonExe -Explicit $PythonExe
if (-not $PythonExe -or -not (Test-Path -LiteralPath $PythonExe)) {
  throw "未找到可用 Python（需要 3.10+ 与 pycryptodome）。请使用完整项目包，或用 -PythonExe 指定。"
}
# 把用户选择固化到 launcher/config.json；游戏路径若含空格/中文，后续脚本统一走环境变量/参数。
Save-BD2LauncherConfig -Patch @{
  game_dir   = $GameDir
  cache_dir  = $CacheDir
  python_exe = $PythonExe
} | Out-Null

if ($SkipInit) {
  Write-Host "[bootstrap] 路径已保存（-SkipInit，不执行环境初始化）。"
  exit 0
}

$initArgs = @(
  '-NoProfile', '-ExecutionPolicy', 'Bypass',
  '-File', (Join-Path $Root 'launcher\setup_env.ps1'),
  '-Action', 'init',
  '-GameDir', $GameDir,
  '-CacheDir', $CacheDir,
  '-PythonExe', $PythonExe
)
Write-Host '[bootstrap] 正在检查并初始化本地环境（证书 / 存档隔离 / 原版备份）...'
& $PsExe @initArgs
if ($LASTEXITCODE -ne 0) {
  throw "环境初始化失败（exit=$LASTEXITCODE）。请查看上方日志。"
}
Write-Host "[bootstrap] 完成。下一步：运行 scripts\play.ps1，或双击 BD2Launcher.exe 后点击「打开自建服客户端」。"

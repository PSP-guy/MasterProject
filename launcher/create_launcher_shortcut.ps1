# 在桌面创建统一的 GUI 启动器快捷方式「棕色尘埃2 启动器.lnk」
#
# 兼容性说明（AI 维护者请先读）：
#   WScript.Shell.CreateShortcut 通过 ANSI 兼容层处理路径；在非中文系统代码页下，
#   直接把中文 .lnk 文件名传给它会被替换成 "?"，导致 FileNotFoundException。
#   因此这里先用 ASCII 临时文件名创建 .lnk，再用 .NET（Unicode 安全）重命名为中文名。
#   目标路径与参数仍由 WScript.Shell 写入；目标描述使用 ASCII 以避免额外代码页依赖。
param(
  [string]$DesktopDir = [Environment]::GetFolderPath('Desktop')
)
$ErrorActionPreference = 'Stop'
$RootDir = Split-Path -Parent $PSScriptRoot
$exePath = Join-Path $RootDir 'BD2Launcher.exe'
$icoPath = Join-Path $RootDir 'client\assets\private.ico'

if (-not (Test-Path -LiteralPath $exePath)) {
  throw "找不到 $exePath，请先运行 launcher\build.ps1"
}
if (-not (Test-Path -LiteralPath $DesktopDir)) {
  New-Item -ItemType Directory -Force -Path $DesktopDir | Out-Null
}

function New-BD2Shortcut {
  param(
    [Parameter(Mandatory = $true)][string]$FinalPath,
    [Parameter(Mandatory = $true)][string]$TargetPath,
    [string]$Arguments = '',
    [string]$WorkingDirectory = '',
    [string]$IconLocation = '',
    [string]$Description = 'BD2 local server launcher',
    [int]$WindowStyle = 1
  )
  $tmp = Join-Path $DesktopDir ("bd2_shortcut_" + [Guid]::NewGuid().ToString('N') + ".lnk")
  $sh = New-Object -ComObject WScript.Shell
  $s = $sh.CreateShortcut($tmp)
  $s.TargetPath = $TargetPath
  $s.Arguments = $Arguments
  $s.WorkingDirectory = $WorkingDirectory
  if ($IconLocation) { $s.IconLocation = $IconLocation }
  $s.Description = $Description
  $s.WindowStyle = $WindowStyle
  $s.Save()
  if (Test-Path -LiteralPath $FinalPath) {
    Remove-Item -LiteralPath $FinalPath -Force
  }
  [System.IO.File]::Move($tmp, $FinalPath)
  Write-Host ("Created shortcut: {0}" -f $FinalPath)
}

# 主启动器快捷方式
New-BD2Shortcut -FinalPath (Join-Path $DesktopDir '棕色尘埃2 启动器.lnk') `
  -TargetPath $exePath -WorkingDirectory $RootDir `
  -IconLocation $(if (Test-Path -LiteralPath $icoPath) { "$icoPath,0" } else { '' }) `
  -Description 'BrownDust2 local server launcher'

# 改图工作台（可选功能，仅当脚本存在时创建）
$studioPy = Join-Path $RootDir 'tools\mod_studio.py'
$studioCtrl = Join-Path $RootDir 'tools\mod_studio_ctrl.ps1'
if ((Test-Path -LiteralPath $studioPy) -and (Test-Path -LiteralPath $studioCtrl)) {
  New-BD2Shortcut -FinalPath (Join-Path $DesktopDir '启动 BD2 改图工作台.lnk') `
    -TargetPath $exePath -Arguments '--mod-studio-start' -WorkingDirectory $RootDir `
    -IconLocation $(if (Test-Path -LiteralPath $icoPath) { "$icoPath,0" } else { '' }) `
    -Description 'Start BD2 Mod Studio (127.0.0.1:8199)'

  New-BD2Shortcut -FinalPath (Join-Path $DesktopDir '停止 BD2 改图工作台.lnk') `
    -TargetPath $exePath -Arguments '--mod-studio-stop' -WorkingDirectory $RootDir `
    -IconLocation "$env:SystemRoot\System32\shell32.dll,27" `
    -Description 'Stop BD2 Mod Studio (8199) and ComfyUI (8188)'
}

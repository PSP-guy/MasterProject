# 编译零依赖原生 WPF 存档修改器：<仓库根目录>\BD2SaveEditor.exe
# 仅使用 Windows 自带 .NET Framework 4.x csc.exe（C# 5），无需安装 Visual Studio / .NET SDK。
# 参考 launcher\build.ps1；本脚本不修改主启动器源码与产物。
param(
  [string]$OutExe = ''
)
$ErrorActionPreference = 'Stop'

$RootDir = Split-Path -Parent $PSScriptRoot
if (-not $OutExe) { $OutExe = Join-Path $RootDir 'BD2SaveEditor.exe' }

$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) {
  $csc = 'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path $csc)) {
  throw '找不到 .NET Framework csc.exe 编译器（需要 Windows 自带的 .NET Framework 4.x）'
}

$fxRoot = Split-Path -Parent $csc
$wpfDir = Join-Path $fxRoot 'WPF'
$srcDir = Join-Path $PSScriptRoot 'save_editor\src'
$srcs   = @(Get-ChildItem $srcDir -File -Filter '*.cs' | Sort-Object Name | ForEach-Object { $_.FullName })
if ($srcs.Count -eq 0) { throw "缺少存档修改器 C# 源码目录: $srcDir" }
$manifest = Join-Path $PSScriptRoot 'save_editor\app.manifest'
if (-not (Test-Path $manifest)) { throw "缺少应用清单: $manifest" }
$ico = Join-Path $RootDir 'client\assets\private.ico'

# 注意：System.Security.dll 用于 DPAPI（ProtectedData）加密保存会话 Cookie；不保存明文密码。
$refs = @(
  "/r:$fxRoot\System.dll",
  "/r:$fxRoot\System.Core.dll",
  "/r:$fxRoot\System.Drawing.dll",
  "/r:$fxRoot\System.Security.dll",
  "/r:$fxRoot\System.Web.Extensions.dll",
  "/r:$fxRoot\System.Xaml.dll",
  "/r:$wpfDir\WindowsBase.dll",
  "/r:$wpfDir\PresentationCore.dll",
  "/r:$wpfDir\PresentationFramework.dll",
  "/r:$wpfDir\UIAutomationTypes.dll",
  "/r:$wpfDir\UIAutomationProvider.dll"
)

$cscArgs = @(
  '/nologo',
  '/codepage:65001',
  '/target:winexe',
  '/optimize+',
  '/utf8output',
  "/win32manifest:$manifest",
  "/out:$OutExe"
)
if (Test-Path $ico) { $cscArgs += "/win32icon:$ico" }
$cscArgs += $refs
$cscArgs += $srcs

Write-Host "编译 BD2SaveEditor.exe..."
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) {
  throw "csc.exe 编译失败 (exit=$LASTEXITCODE)"
}
$info = Get-Item $OutExe
Write-Host ("编译成功: {0} ({1:N1} KB)" -f $info.FullName, ($info.Length / 1KB))
Write-Host "冒烟测试: & '$($info.FullName)' --version ; & '$($info.FullName)' --help"

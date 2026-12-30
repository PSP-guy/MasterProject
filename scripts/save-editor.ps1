<#
.SYNOPSIS
  存档修改器入口：图形界面（-Gui）或命令行（其余参数透传给 save_editor.py）。

.DESCRIPTION
  GUI：启动根目录 BD2SaveEditor.exe（需先构建；会自动连接/提示启动本地服务端）。
  CLI 示例：
    scripts\save-editor.ps1 list
    scripts\save-editor.ps1 show --user alice
    scripts\save-editor.ps1 set-currency --gold 999999 --free-jewelry 99999 --user alice --yes
    scripts\save-editor.ps1 set-level --level 60 --user alice --yes
    scripts\save-editor.ps1 grant-item --item-type 1 --item-id 1001 --count 10 --user alice --yes
    scripts\save-editor.ps1 unlock-all --user alice --yes
    scripts\save-editor.ps1 backup --user alice
    scripts\save-editor.ps1 backups
    scripts\save-editor.ps1 restore --backup <id> --user alice --yes
    scripts\save-editor.ps1 list --offline     # 仅服务端停止时，直接读 SQLite（写前自动备份）

  安全约定：所有写操作写前自动备份、写后读回验证；--dry-run 零写入；--yes 仅用于自动化。
  管理员密码默认从环境变量 BD2_SAVE_EDITOR_PASSWORD 或交互输入读取，不在命令行历史中暴露。
  管理员登录后目标用户：--user <用户名> 或 --target-user-id <id>；多玩家时必须明确指定。
  详见 docs/SAVE_EDITOR.md。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\save-editor.ps1 -Gui
#>
param(
  [switch]$Gui,
  [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
if ($Gui) {
  $exe = Join-Path $Root 'BD2SaveEditor.exe'
  if (-not (Test-Path -LiteralPath $exe)) {
    throw "未找到 $exe。请先运行 launcher\build_save_editor.ps1 编译（需要 Windows 自带 .NET Framework 4.x csc.exe）。也可先用 CLI：scripts\save-editor.ps1 list"
  }
  Start-Process -FilePath $exe -WorkingDirectory $Root
  exit 0
}
$py = Get-BD2PythonExe
if (-not $py -or -not (Test-Path -LiteralPath $py)) { throw '未找到 Python 运行时。' }
$tool = Join-Path $Root 'server\tools\save_editor.py'
if (-not (Test-Path -LiteralPath $tool)) { throw "缺少存档修改器: $tool" }
if (-not $Rest -or $Rest.Count -eq 0) { $Rest = @('--help') }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
& $py -X utf8 $tool @Rest
exit $LASTEXITCODE

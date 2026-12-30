#Requires -Version 5.1
<#
.SYNOPSIS
  停止正在运行的棕色尘埃2客户端与本地私服服务端。

.DESCRIPTION
  优先正常关闭游戏窗口（让 PlayerPrefs 落盘），等待超时后再强制结束；随后调用
  server/server_ctrl.ps1 -Action stop，仅停止当前工作区的服务端进程（按命令行匹配，
  不会误杀其它 Python 服务）。存档已写入 SQLite WAL，正常关闭服务端会 checkpoint。
#>
param([switch]$GameOnly, [switch]$ServerOnly)
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $Root 'client\env_config.ps1')
$PsExe = Get-BD2PsExe

if (-not $ServerOnly) {
  $procs = @(Get-Process -Name 'BrownDust*' -ErrorAction SilentlyContinue)
  if ($procs.Count -eq 0) {
    Write-Host '[stop] 当前没有运行中的游戏进程。'
  } else {
    Write-Host ("[stop] 正在关闭游戏 PID={0}（优先正常退出，让设置/缓存落盘）..." -f ($procs.Id -join ','))
    $procs | ForEach-Object { try { [void]$_.CloseMainWindow() } catch { } }
    foreach ($p in $procs) { try { [void]$p.WaitForExit(8000) } catch { } }
    $left = @(Get-Process -Name 'BrownDust*' -ErrorAction SilentlyContinue)
    if ($left.Count -gt 0) {
      Write-Host '[stop] 正常退出超时，强制结束剩余游戏进程。'
      $left | ForEach-Object { try { $_.Kill() } catch { } }
      foreach ($p in $left) { try { [void]$p.WaitForExit(10000) } catch { } }
    }
    Write-Host '[stop] 游戏已退出。'
  }
}

if (-not $GameOnly) {
  $ctrl = Join-Path $Root 'server\server_ctrl.ps1'
  if (Test-Path -LiteralPath $ctrl) {
    & $PsExe -NoProfile -ExecutionPolicy Bypass -File $ctrl -Action stop
    if ($LASTEXITCODE -ne 0) {
      Write-Host ("[stop] 服务端停止脚本返回 exit={0}，请检查 server\logs。" -f $LASTEXITCODE)
    }
  } else {
    Write-Host "[stop] 未找到服务端控制脚本：$ctrl"
  }
}

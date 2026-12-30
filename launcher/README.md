# 启动器工程说明（BD2Launcher）

根目录的 `BD2Launcher.exe` 是零第三方依赖的原生 WPF 启动器，负责环境自检、客户端补丁与插件部署、官服/私服切换、服务端管理和游戏启动。完整使用说明见根目录 [README.md](../README.md)。

## 源码结构

| 文件 | 作用 |
|---|---|
| `src/Program.cs` | 入口、单实例与全局异常处理 |
| `src/MainWindow.cs` | 主窗口：私服/官服启动、服务端管理、更新检查、快捷方式、工具按钮 |
| `src/Backend.cs` | 后端流程：切换模式、调用客户端脚本、同步、启动服务端与游戏、版本检查 |
| `src/SettingsWindow.cs` | 路径与环境设置、7 项环境自检 |
| `src/OfficialUpdate.cs` | 官服版本/热更信息只读探测 |
| `src/HotUpdate.cs` | 启动器热更新检查与校验 |
| `src/Models.cs` | 配置、环境状态与数据模型 |
| `src/I18n.cs` | 中英文界面文本 |
| `app.manifest` | PerMonitorV2 High-DPI 清单 |
| `save_editor/` | 独立 WPF 存档修改器（见 [save_editor/README.md](save_editor/README.md)） |

## 构建

```powershell
# 在仓库根目录执行；仅依赖 Windows 自带 .NET Framework 4.x csc.exe
powershell -NoProfile -ExecutionPolicy Bypass -File launcher\build.ps1
# 输出: BD2Launcher.exe（仓库根目录）

powershell -NoProfile -ExecutionPolicy Bypass -File launcher\build_save_editor.ps1
# 输出: BD2SaveEditor.exe（仓库根目录）
```

## 首次运行与脚本

启动器会自动调用：

- `launcher\setup_env.ps1`：环境检查与初始化（证书、存档隔离、完整性检查、hosts 清理）；
- `client\apply_private.ps1` / `client\switch_official.ps1` / `client\switch_private.ps1`：补丁与模式切换；
- `client\deploy_plugins.ps1`：部署 7 个生产插件；
- `server\server_ctrl.ps1`：启动/停止本地服务端。

首次初始化会备份原版 `Assembly-CSharp.dll`，生成或安装本地 HTTPS 证书，并建立官服/私服双模式存档隔离。普通安装不需要管理员权限；只有目录完整性或 hosts 需要修复时才会请求一次 UAC。

## 相关打包脚本

- `scripts\package.ps1` / `scripts\package.py`：当前推荐的绿色包构建器（完整源码 + 离线运行时 + 静态表 + 已编译程序，排除存档、日志、官方客户端二进制）；
- `launcher\build_release.ps1` 与 `launcher\BD2SelfHostPackStub.cs`：保留的旧版单文件/绿色打包器，仍可用于构建自解压发行壳；它不会把 `server.key` 打入发行包。

## 许可

与项目整体一致，遵循 [LICENSE](../LICENSE) 与 [ATTRIBUTION.md](../ATTRIBUTION.md)。

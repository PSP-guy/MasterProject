# BD2SaveEditor（独立 WPF 存档修改器）

《棕色尘埃2》本地私服的独立图形化存档修改器，位于 `launcher/save_editor/`，不引用主启动器源码，也不改动 `launcher/src/`。它与 `BD2Launcher.exe` 使用相同的深色界面风格，但作为独立进程运行（根目录 `BD2SaveEditor.exe`）。

> 完整使用说明、安全边界、CLI 参数与接口字段见 **[docs/SAVE_EDITOR.md](../../docs/SAVE_EDITOR.md)**。本文件只提供工程导航与构建说明。

## 文件清单

| 文件 | 作用 |
|---|---|
| `src/Program.cs` | 入口；支持 `--help` / `--version` / `--url`；未处理异常写入 `%APPDATA%\BD2SaveEditor\crash.log` |
| `src/Models.cs` | 配色、`AdminApi`（Cookie 会话 + `X-Target-User-Id` + JSON）、`AppSettings`（DPAPI 会话）、`UserView` / `SlotView` / `GameSnapshot` 与快照归一化 |
| `src/MainWindow.cs` | WPF 界面：连接登录、目标玩家选择、槽位列表/切换/重命名/保护、货币/等级/发放/全解锁、自动备份、二次确认、读回校验、日志 |
| `app.manifest` | PerMonitorV2 High-DPI 清单（`asInvoker`，无需管理员权限） |
| `../build_save_editor.ps1` | 使用 Windows 自带 .NET Framework 4.x `csc.exe` 编译到根目录 `BD2SaveEditor.exe` |

## 构建

```powershell
# 在仓库根目录执行；无需安装 Visual Studio / .NET SDK，不引用第三方库
powershell -NoProfile -ExecutionPolicy Bypass -File launcher\build_save_editor.ps1
# 输出: BD2SaveEditor.exe（根目录）

# 冒烟（不打开窗口）
.\BD2SaveEditor.exe --version
.\BD2SaveEditor.exe --help
```

依赖仅 Windows 自带 `.NET Framework 4.x`（`System.dll`、`System.Core.dll`、`System.Web.Extensions.dll`、`System.Security.dll`、WPF 程序集）。构建脚本采用 UTF-8 BOM 编码，兼容 Windows PowerShell 5.1。

## 使用要点

1. 先通过 `BD2Launcher.exe` 或 `server\server_ctrl.ps1 -Action start` 启动本地服务端，不要用本工具启动/停止服务端。
2. 打开 `BD2SaveEditor.exe`，确认服务端地址（默认 `http://127.0.0.1:8899`）、管理员账号和密码，点击「连接并登录」。
   - 默认管理员密码见 `server/config/server.json` 的 `auth.default_admin_password`，首次使用后请尽快在管理后台修改。
   - GUI 不保存明文密码；勾选「记住会话」时仅使用 Windows DPAPI 加密保存会话 Cookie 到 `%APPDATA%\BD2SaveEditor\settings.json`。
3. 多用户场景下，顶部「目标玩家」下拉框列出 `/admin/users` 的全部账号。唯一有效玩家会自动选中；存在多个玩家时必须手动选择，不会默认修改管理员自己的存档。
4. 数据编辑只作用于目标玩家的当前激活槽位；选中非激活槽位时相关表单会禁用并提示先切换。
5. 每次写入前都会要求确认，并创建服务端 baseline 快照、写后读回校验；备份失败会中止写入。

## 安全边界

- 在线模式只通过本机既有 Admin HTTP API 操作，不直接写 SQLite；离线直改请使用 CLI `--offline`。
- 不修改服务端业务代码，不绕过登录与权限校验；目标用户必须绑定有效存档。
- 不启动/停止服务端或游戏，不保存管理员密码，日志不记录密码或 Cookie。
- baseline 快照是服务端级（全部用户与槽位），可通过管理后台或 CLI 恢复。

## 与发行包的关系

`BD2SaveEditor.exe` 由仓库根目录的 `scripts\package.ps1` 一并打入绿色发行包；源码默认不提交编译产物，需在本地执行上述构建命令生成。

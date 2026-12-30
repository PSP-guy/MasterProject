# 导航（INDEX）

> 面向人类与 AI 维护者。第一次接触项目请先读 [README.md](README.md)；修改前请读 [ATTRIBUTION.md](ATTRIBUTION.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 1. 我要做什么

| 目标 | 先读 | 主要文件 | 验证方式 |
|---|---|---|---|
| 直接游玩 / 部署 Release | [README §1](README.md#1-直接运行release) | `BD2Launcher.exe`、`scripts\bootstrap.ps1`、`scripts\play.ps1` | `scripts\health.ps1` |
| 排查启动/登录/资源 404 | [README §6](README.md#6-常见问题) | `client\launch.ps1`、`client\env_config.ps1`、`server\logs\`、`server\logs\cdn.log`、`BepInEx\LogOutput.log` | UI Bridge `127.0.0.1:18923/health`、`/texts`、`/errors` |
| 自定义 PvP / 竞技场对手 | [docs/PVP_BOTS.md](docs/PVP_BOTS.md) | `server/config/pvp_bots.json`、`server/domain/pvp_bots.py`、`server/domain/pvp_arena.py` | `scripts\pvp-bots.ps1 validate/list/match`；`tests.unit.test_pvp_bots`、`tests.integration.test_pvp_bots` |
| 使用/扩展存档修改器 | [docs/SAVE_EDITOR.md](docs/SAVE_EDITOR.md) | CLI：`server/tools/save_editor.py`；GUI：`launcher/save_editor/src/*.cs` | `scripts\save-editor.ps1 --help`；`tests.unit.test_save_editor`；重编译 `launcher\build_save_editor.ps1` |
| 原版热更/版本跟随/回滚 | [docs/AUTO_UPDATE.md](docs/AUTO_UPDATE.md) | `server/tools/update_from_official.py`；上游同步 `server/tools/sync_official_hotfix.py` | `scripts\update.ps1 status/check/doctor`；`tests.unit.test_update_from_official` |
| 修改服务端玩法/协议 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)、[docs/TESTING.md](docs/TESTING.md) | `server/routes/`、`server/domain/`、`server/projectors/`、`server/store/`、`server/gamedata/` | `scripts\test.ps1 -Suite quick` 或对应 unittest；不要触碰真实存档 |
| 修改客户端补丁/启动器 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | `client/patches/`、`client/plugins/*.cs`、`launcher/src/`、`client/env_config.ps1`、`client/fix_integrity.ps1` | 重编译启动器/插件；`scripts\health.ps1`；`scripts\play.ps1` |
| 打包发布 | [README §4](README.md#4-从源码运行与构建) | `scripts/package.py`、`scripts/package.ps1` | 打包后校验 zip 禁止项、文件清单与 SHA-256 |

## 2. 关键路径

| 路径 | 作用 |
|---|---|
| `server/app.py` | 游戏 HTTPS 服务入口（443）；同时启动 Admin 8899 与 TCP/UDP 9900 |
| `server/admin.py` | Admin API（`/auth/*`、`/admin/*`）；多用户时通过 `target_user_id` 指定目标用户/存档 |
| `server/tcp_gateway.py` | 实时联机 TCP/UDP 网关 |
| `server/protocol.py` | 协议信封（AES-256-CBC / PKCS7 / protobuf）与 schema 编解码 |
| `server/domain/` | 业务领域：账号、角色/服装、经济/商店、任务/战斗、PvP、公会、社交、生活玩法、存档槽位、进度等 |
| `server/routes/` | 协议路由薄适配层（解析 → 调用领域 → 投影响应） |
| `server/projectors/` | 从持久状态生成客户端响应 DTO |
| `server/store/` | SQLite WAL、UnitOfWork、schema、repos |
| `server/gamedata/` | 只读静态表访问（读 `analysis/export/common/*.jsonl`） |
| `server/data/` | 协议 schema、模板、客户端契约、包/资源清单 |
| `server/tests/` | 单元 / 集成 / 契约 / 回归测试 |
| `client/patches/*.ps1` | 3 处 IL 补丁（Neon 短路 / IAP / 登录 AES）与本地证书生成 |
| `client/plugins/*.c` | BepInEx 插件：HostRewrite、CacheRedirect、AuthBridge、UiBridge、Trace、CefFix、ModLoader |
| `client/launch.ps1` | 启动前端：完整性/补丁/插件/存档隔离/服务端/拉起游戏 |
| `launcher/src/` | 主启动器 WPF 源码（Program/MainWindow/Backend/SettingsWindow/HotUpdate/OfficialUpdate/I18n/Models） |
| `launcher/save_editor/src/` | 独立存档修改器 WPF 源码（Program/MainWindow/Models） |
| `docs/` | 架构、测试、PvP、存档修改器、更新、归属文档 |

## 3. 常用命令

```powershell
scripts\bootstrap.ps1                    # 初始化/自检（幂等）
scripts\play.ps1 -NoPause                # 启动客户端 + 服务端
scripts\health.ps1                       # 只读健康检查
scripts\stop.ps1                         # 停游戏 + 停服务端
scripts\test.ps1                         # 全量隔离回归（先停止服务端）
scripts\test.ps1 -Suite quick            # 快速子集
scripts\update.ps1 status|check|apply|rollback|doctor
scripts\save-editor.ps1 list|show|backup|restore|set-currency|set-level|grant-item|unlock-all ...
scripts\save-editor.ps1 -Gui             # 打开 BD2SaveEditor.exe
scripts\pvp-bots.ps1 validate|list|match
scripts\package.ps1                      # 打包为 dist\*.zip
```

## 4. 运行时端口与数据

- 端口：`443`（HTTPS 游戏服）、`8899`（Admin/认证/Web 控制台）、`9900`（TCP/UDP 联机网关）、`18923`（仅私服模式启用的本地 UI 自动化桥，供测试/辅助工具使用）、`8199`（可选的 Mod Studio，非核心）。
- 运行时数据：`backups/`（原版 DLL、存档与更新备份）、`client/state/{official,private}`（双模式存档/缓存/日志）、`client/profiles/`（PlayerPrefs 快照）、`server/state/`（SQLite 数据库/用户/覆盖率）、`server/logs/`、`server/cdn/`（资源硬链镜像）、`server/gamedata/<version>/`（生成的配置表包）。
- 这些运行时路径均被 `.gitignore` 排除，**不要提交或公开上传**；Issue 中也不要附带令牌、完整日志或存档。
- 隔离测试：使用 `BD2_STATE_DB`、`BD2_USERS_JSON`、`BD2_COVERAGE_PATH`、`BD2_LIVE_OPS_PATH`、`BD2_SERVER_CONFIG`、`BD2_BACKUPS_DIR`、`BD2_LOGS_DIR` 指向临时目录；测试不应启停真实服务或触碰真实游戏目录。

## 5. 修改守则

1. **先读再改**：协议/数据字段以 `server/domain`、`server/routes`、`server/data`、`gamedata` 和测试为准；不要凭字段名猜结构，不捏造未知游戏数据。
2. **领域与事务**：写操作走领域服务/UnitOfWork，不在路由里直接写 SQL；Batch 子请求保持 SAVEPOINT 隔离。
3. **写前备份、可回滚**：DLL 补丁、存档修改、更新 apply、配置写入都必须先备份并在失败时回滚。
4. **测试隔离**：自动化测试只使用临时库/随机端口/mock，不修改真实存档；测试前后核对真实运行文件指纹。
5. **许可证与归属**：保留 `LICENSE`、`THIRD_PARTY_NOTICES.md`、`ATTRIBUTION.md`；新增修改继续按同一非商业许可证发布并标注。
6. **不附带官方二进制**：仓库/公开包不得包含官方 `Assembly-CSharp.dll`、`BrownDust II.exe`、音画资源、账号令牌或私人存档。
7. **文档同步**：新增模块写模块级 docstring/头注释说明职责、输入输出、副作用与测试入口；目录调整同步更新本索引与 README。
8. **路径可移植**：不要在代码/配置中写入维护者机器绝对路径；本机路径放 gitignored 的 `launcher/config.json` 或环境变量。

## 6. 排障速查

- 首次启动无窗口：Unity + BepInEx 冷启动 30–60 秒；查看 `BepInEx\LogOutput.log` 是否出现 `Chainloader startup complete`。
- 登录弹窗/自动登录：BepInEx `BD2AuthBridge` 负责本地账号；`BD2UiBridge`（127.0.0.1:18923）可用于自动化测试（`/health`、`/texts`、`/ui`、`/input`、`/click`、`/back`、`/drag`、`/errors`）。
- `sync_official_hotfix.py` 的 `cdn.root_dir` 必须是相对 `server/` 的 `cdn` 或有效绝对路径；不要写死某个盘符。
- 快捷方式：WScript.Shell 在非中文代码页下不能直接读写中文 `.lnk` 路径；脚本使用 ASCII 临时文件 + .NET Unicode 重命名。
- 全量回归前必须停止真实服务端，否则 `coverage.json` 变化触发隔离告警（非测试失败）。

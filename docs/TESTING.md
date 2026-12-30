# 测试指南（TESTING）

> 原则：**可重复、隔离、不破坏真实存档**。自动化测试必须使用临时 SQLite、随机临时端口、mock 或独立沙盒；连接真实 443/8899 的验证仅在显式的人工/集成阶段执行。

## 1. 测试分层

| 层级 | 对象 | 入口 | 是否写真实数据 |
|---|---|---|---|
| L0 构建 | 启动器、存档修改器 WPF、PowerShell 语法/BOM | `launcher\build.ps1`、`launcher\build_save_editor.ps1`、`client\plugins\build.ps1` | 否 |
| L1 单元 | 协议编解码、UoW、时钟、PvP 对手选择、存档编辑参数、更新状态机/回滚 | `scripts\test.ps1` / `server/tests/unit` | 否 |
| L2 集成 | 登录/Batch、PvP/竞技场匹配与结算、存档 API、更新 dry-run、TCP 身份、经济/商店/任务等 | `server/tests/integration` | 否（临时 DB/端口） |
| L3 契约 | 路由覆盖、协议 schema/模板一致性 | `server/tests/contracts`、`server/tools/audit_contracts.py` | 否 |
| L4 回归 | 启动器脚本、快捷方式、热更新回滚、v1→v3 迁移、架构分层 | `server/tests/regression`、`server/tools/verify_*.py` | 否（沙盒） |
| L5 实机 | 初始化、启动、登录、首屏同步、场景、PvP、存档修改、重启自动登录 | `scripts\play.ps1` + BepInEx `BD2UiBridge`（127.0.0.1:18923） | 是（仅测试账号） |

## 2. 命令

```powershell
# 全量回归（单元 + 集成 + 契约 + 回归；隔离）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1

# 快速子集
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1 -Suite quick

# 直接运行测试入口（Release 内置 Python；含 Pillow/numpy/pycryptodome）
runtime\python\python.exe -X utf8 server\tools\run_regression.py --suite all -v

# 指定模块（示例）
Push-Location server
..\runtime\python\python.exe -X utf8 -m unittest tests.unit.test_pvp_bots tests.integration.test_pvp_bots -v
Pop-Location
```

`run_regression.py` 在运行前后校验真实运行文件（真实存档/配置）指纹，并报告 `REAL_FILES_UNCHANGED`；`SKIP` / `NOT RUN` 不计为 `PASS`。

**重要**：运行全量测试前请停止真实服务端与游戏（`scripts\stop.ps1`）。服务端运行时仍会写 `server\state\coverage.json`，导致隔离指纹告警 `ISOLATION_BREACH`（不是测试写入了真实文件）。测试本身只使用临时环境。

## 3. 隔离规则

1. 使用环境变量把所有状态重定向到临时目录：`BD2_STATE_DB`、`BD2_USERS_JSON`、`BD2_COVERAGE_PATH`、`BD2_LIVE_OPS_PATH`、`BD2_SERVER_CONFIG`、`BD2_BACKUPS_DIR`、`BD2_LOGS_DIR`；
2. 不启动/停止真实 443/8899/9900 服务；不启动真实游戏；不覆盖 `client/state/**`、`launcher/config.json`、`server/config/server.json`；
3. HTTP 测试使用 `127.0.0.1:0` 随机端口或 mock；WPF GUI 只编译与参数/HTTP 层测试，不长期占用桌面；
4. 不打印真实管理员密码、令牌、账号私有信息；
5. 涉及文件改动时先备份、后校验、失败回滚；不修改真实存档。

## 4. 参考结果

在基线 PC 2.41.13 的参考环境（Windows 11 x64，官方客户端 + 完整资源缓存）中，最终全量回归：

```text
Ran 281 tests in 281.643s
OK (skipped=1)
PASS=280  FAIL=0  SKIP=1  NOT RUN=0
真实存档与配置隔离校验: PASS (零变化)
```

- 281 项 = 上游原有 199 项 + 本项目新增：PvP 对手 21 项、存档修改器 29 项、更新跟随 32 项；
- 跳过项为本机未导出的可选立绘素材；
- 运行时依赖内置 Python 的 Pillow 13.0.0 与 numpy 2.6.0（Release 已包含；源码环境请使用 `runtime\python` 或自行安装）。

## 5. 新增功能测试矩阵

### 5.1 PvP / 竞技场脚本对手

| 编号 | 场景 | 断言 |
|---|---|---|
| PVP-U01 | 默认配置加载 | schema 合法、至少 3 个可用对手、无重复 owner index |
| PVP-U02 | 非法 JSON / 缺失字段 / 未知角色 | 清晰错误并回退安全默认，不抛到路由层 |
| PVP-U03 | 权重 / 分数段 / 轮换选择 | 注入固定 RNG，选择可重复预测 |
| PVP-U04 | 自定义配置路径 | `BD2_PVP_BOTS_CONFIG` 指向用户文件后生效 |
| PVP-I01 | `PvpBattleMatching` 响应 | 完整 `EnemyDeckInfo`/`EnemyCharInfo`/`EnemyCostumeInfo`/`EnemyEquipInfo`/种子/VP/段位 |
| PVP-I02 | `PvpBattleStart` → `PvpBattleEnd` → `PvpBattleHistory` | 种子一致；VP/连胜变化；历史写入；重复结算被拒绝 |
| PVP-I03 | Colosseum 匹配/开战/结算/历史 | 快照完整、结算与历史正常 |
| PVP-I04 | 存在其他真实玩家账号 | 默认 `bots_first` 仍选脚本对手；切换 `auto` 可回真实玩家；`players_only` 关闭脚本 |

### 5.2 存档修改器

| 编号 | 场景 | 断言 |
|---|---|---|
| SAVE-U01 | 在线认证/读取 | 成功返回当前槽位与摘要；未认证 401 不崩溃 |
| SAVE-U02 | 写货币/等级 | 参数校验；`--dry-run` 不写；写后读回一致 |
| SAVE-U03 | 备份/恢复 | 写前自动备份；恢复后摘要一致；不触碰其他用户 |
| SAVE-U04 | 离线模式与锁检测 | 服务端运行时拒绝离线写；停服后编辑临时库并自动备份 |
| SAVE-U05 | CLI `--json`/退出码 | 失败非零；输出可解析 |
| SAVE-G01 | WPF `BD2SaveEditor.exe` | 编译成功、`--help/--version` 正常、启动存活 |
| SAVE-G02 | 服务端未运行 | 给出明确提示，不静默失败 |
| SAVE-U06 | 多用户目标 | 不使用 `--user` 时不会误改管理员存档；多玩家必须显式指定 |

### 5.3 原版更新跟随

| 编号 | 场景 | 断言 |
|---|---|---|
| UPD-U01 | 本地=远端、DLL 匹配 | no-op；不写文件、不启停服务 |
| UPD-U02 | 热更版本更新、DLL 未变 | 生成同步计划（dry-run/mock）；不拷贝大文件 |
| UPD-U03 | DLL 变化/未知哈希 | `apply` 返回兼容守卫退出码 3；不修改状态；报告区分可自动/需人工 |
| UPD-U04 | 离线/网络失败 | 优雅降级（退出码 4） |
| UPD-U05 | rollback | 只恢复本工具备份的配置/清单，不覆盖存档；校验哈希/JSON |
| UPD-U06 | doctor | 只读体检，失败项非零 |

### 5.4 启动器与免 UAC

| 编号 | 场景 | 断言 |
|---|---|---|
| ENV-01 | 无显式完整性标签且可写 | `setup_env -Action check`：`all_ready=true`、`integrity.ok=true` |
| ENV-02 | 非管理员 `setup_env -Action init` | 退出 0；证书进 CurrentUser\Root；无需 UAC |
| ENV-03 | `fix_integrity -Check` | 退出 0；普通安装不因 Unknown 抛管理员错误 |
| ENV-04 | 中文快捷方式（非中文代码页） | 三个 `.lnk` 文件名、目标、参数、工作目录正确 |
| ENV-05 | 构建启动器 | csc 退出 0，生成 `BD2Launcher.exe`，含「存档修改器」入口 |
| ENV-06 | 脚本编码/语法 | PowerShell 5.1 语法与 UTF-8 BOM 检查通过 |

## 6. 实机验收清单（人工 / 半自动）

使用 BepInEx `BD2UiBridge`（`127.0.0.1:18923`，仅私服模式启用，本机接口；测试时避免使用全局键鼠注入）：

1. `GET /health` 确认场景与错误计数；`GET /texts` 读取 UI 文案；`GET /errors` 查看错误；
2. `POST /input` 填写账号/密码；`POST /click` 按路径/文本/坐标触发注册/登录/确认；
3. 标题界面点击 `TOUCH TO START`；核对首屏 Batch 返回与场景进入；
4. 通过主菜单进入游戏卡 / PvP 地图或检查任务、角色、背包界面；
5. 重启客户端验证记住密码与自动登录；
6. 存档修改器：`users` → `show --user <玩家>` → 写入测试值 → 读回 → `backups` → `restore` 验证恢复；
7. 更新器：`status` → `check --offline` → `apply --dry-run` → 在备份/测试账号前提下按需 `apply`；
8. 证据保存：服务端 `server/logs/requests-*.jsonl`、`cdn.log`，游戏 `BepInEx\LogOutput.log`，以及必要的界面截图；不要上传个人令牌或完整日志。

## 7. 参考手工验证摘要

在参考环境的 2.41.13 客户端上已验证：

- 本地服务端 443/8899/9900 正常监听；HTTPS 与 Admin API 返回 200；
- 注册/登录本地账号成功；首屏 Batch 58 项 0 错误；进入可操作餐厅场景 `Map0021_002` 及镜中之战地图 `Map3001_001`；重启后自动登录到标题界面；
- 真实服务端上以与客户端一致的 AES/Protobuf 协议验证 PvP 与 Colosseum：匹配到脚本对手、开战、结算、历史/回放数据落库，重复结算被拒绝；
- 存档修改器真实写/读回/恢复：备份快照、修改金币/钻石、恢复后恢复原值；
- 真实更新 `apply`：备份关键文件并同步 1 个 SoundData 文件，退出码 0；
- 无管理员环境初始化与健康检查通过。

**未完全验证的边界**：客户端内完整 PvP 逐帧战斗与全部 UI 点击流程、多个真实客户端的实时聊天/公会联机、真实新版客户端（DLL 变化）的更新守卫路径（仅 mock 覆盖）、WPF 窗口逐控件点击验收；详见 README 的限制说明。

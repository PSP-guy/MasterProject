# 架构说明（ARCHITECTURE）

> 面向维护者与 AI 协作者。先读根目录 [README.md](../README.md) 与 [INDEX.md](../INDEX.md)。

## 1. 总体结构

```text
官方客户端（仅本机，不随项目分发）
  │  BepInEx 注入（winhttp / Doorstop）+ Assembly-CSharp.dll 3 处 IL 补丁
  ▼
Unity 游戏进程
  ├─ BD2HostRewrite      将官方域名请求改写到 https://localhost
  ├─ BD2CacheRedirect    隔离资源缓存到私服目录
  ├─ BD2AuthBridge       游戏内本地账号注册/登录/自动登录
  ├─ BD2UiBridge         仅私服启用的本地自动化/诊断接口
  ├─ BD2Trace / CefFix / ModLoader（诊断/兼容/可选）
  ▼
本地私服（Python）
  ├─ 443  HTTPS 游戏协议（AES-256-CBC 信封 + protobuf）
  ├─ 8899 Admin API / 认证 / Web 控制台
  └─ 9900 TCP/UDP 联机网关
  ▼
SQLite WAL 状态（server/state/bd2.sqlite3）
  + analysis/export 静态表（只读）
  + 官方资源缓存（硬链镜像到 server/cdn）
```

## 2. 服务端分层

| 层 | 位置 | 职责 |
|---|---|---|
| 入口/传输 | `server/app.py`、`protocol.py` | HTTPS、请求解密、Batch、响应信封、CDN/GameData 静态托管、错误处理 |
| 路由适配 | `server/routes/*.py` | 协议端点 → 解析请求 → 调用领域服务 → 投影响应；不做业务写入 |
| 领域 | `server/domain/*.py` | 账号、槽位、经济、角色/装备、卡带/任务、战斗、抽卡、商店、邮件、PvP/竞技场、公会/社交、生活小游戏、进度、PvP 脚本对手等 |
| 投影 | `server/projectors/*.py` | 从持久状态生成客户端响应 DTO（单一真相源视图） |
| 存储 | `server/store/` | SQLite WAL、schema、UnitOfWork、事务/SAVEPOINT、repos、迁移 |
| 静态数据 | `server/gamedata/` | 只读表查询与约束校验（`analysis/export/common/*.jsonl`） |
| 联机 | `server/tcp_gateway.py` | 聊天、房间、公会、匹配/Relay 等实时 TCP/UDP 协议；`server/data/tcp_schema.json` |
| 管理 | `server/admin.py`、`admin_assets/`、`admin_ui.html`、`auth_ui.html` | 管理员/玩家认证、Web 控制台、存档/槽位/邮件/资产/进度/运营配置/基线快照 API |
| 更新/工具 | `server/tools/sync_official_hotfix.py`、`check_official_update.py`、`update_from_official.py`、`save_editor.py`、`pvp_bots_cli.py` 等 | 热更同步、版本探测、兼容守卫、存档编辑、对手配置、诊断/开发工具 |

**依赖规则**：传输/路由 → 领域/投影 → 存储/静态数据；领域层不反向依赖路由。写操作通过 UnitOfWork/领域服务完成；路由与 Admin 不直接写 SQL。

## 3. 客户端层

| 文件/目录 | 职责 |
|---|---|
| `client/env_config.ps1`、`profile_lib.ps1` | 路径探测、环境报告、模式状态机、PlayerPrefs 与存档隔离辅助 |
| `client/patches/` | 从原版 DLL 重建补丁链：Neon 短路、IAP 短路、登录 AES 回退；本地证书生成 |
| `client/apply_private.ps1`、`switch_private.ps1` | 应用补丁、部署插件、切换隔离存档/模式、启动服务端、同步热更 |
| `client/switch_official.ps1`、`restore_original.ps1`、`fix_integrity.ps1` | 还原官服原版 DLL、清理私服插件、切换官服存档、处理完整性限制 |
| `client/plugins/*.cs` | BepInEx 插件源码；`build.ps1` 使用 Windows 自带 csc 与官方客户端的 BepInEx/Unity 引用编译 |
| `client/manifest.json` | 原版 DLL 哈希基准、补丁成品哈希、文件校验清单 |
| `client/bepinex-base/` | Release 提供的 BepInEx/UnityDoorstop 运行时（源码仓库不包含） |

### 3.1 补丁与版本守卫

- 补丁链以官方 2.41.13 `Assembly-CSharp.dll` 哈希为基准；只改 3 处行为（Neon 平台登录短路、IAP 商品/订单短路、AES 在空 key 时回退固定密钥）。
- 启动器/脚本在切换前校验 DLL 哈希；未知哈希或新版客户端不会被强行覆盖，提示版本不匹配或需要重新适配。
- 原版备份位于 `backups/original-managed/`（含 manifest）；补丁成品缓存于 `backups/patched-managed/`，便于快速切换。

## 4. 数据与状态

- **多账号/多存档**：`account` 表按 `auth_user_id` 绑定；`auth_user` 保存本地账号；`meta.current_account` 为默认槽位；注册新账号/创建 peer 槽位得到独立存档、独立 OwnerIndex。
- **首次登录**：批量返回账号信息、角色/服装/道具/装备/编队/卡带/任务/邮件/活动/系统开关等；后续操作返回增量结果。
- **一致性**：核心实体拆分正规表（角色/服装/装备/道具/编队/卡带/任务/邮件等），边缘数据保留 `section`；通过 Projector 统一投影，避免同一字段多处不同步。
- **备份**：`backups/state/` 在启动/切档/部分写操作前创建；Admin 提供 baseline 快照保存/还原；存档修改器在线操作每次写前创建 baseline。
- **隔离**：`LocalLow\Gamfs\BrownDust II` 通过 Junction 指向 `client/state/official|private`；`profile_lib.ps1` 在模式切换时保存/恢复 PlayerPrefs 并清理跨模式令牌/缓存路径。

## 5. 原版热更跟随

`sync_official_hotfix.py`（上游同步器）负责：

- 校验本机官方缓存/官方目录与配置版本；
- 将官方资源缓存以 NTFS 硬链镜像到 `server/cdn/StandaloneWindows64/HD/<version>/`（不复制大文件）；
- 把 `Addressables` 增量硬链去重到私服缓存；
- 解密/导出 `GameData` 配置表（`analysis/export`、`server/data`）并打包 `common-dbdata.bin`；
- 同步 SoundData 与运营模板。

`update_from_official.py`（本项目统一入口）在其上提供：

- 本地/远端版本探测与只读预检；
- 白名单状态备份与失败自动回滚；
- 客户端 DLL/基线兼容性守卫与兼容报告（退出码 3）；
- 离线降级与状态/指纹报告。

**边界**：不下载官方新客户端/新资源；不自动生成新版代码/协议补丁。

## 6. PvP 脚本对手

- `server/domain/pvp_bots.py`：加载/校验/归一化配置、按 VP 段/模式/权重/轮换/首选选择对手、构建 PvP 与 Colosseum 对手快照；
- `server/domain/pvp_arena.py`：匹配来源选择（`bots_first` / `auto` / `bots_only` / `players_only`）、与真实玩家及旧 AI 镜像回退、开战种子、结算、历史与回放；
- 对手使用保留的合成 OwnerIndex 区间（`99000000–99999999`）和合成 InvenIndex，不写入真实账号/排行榜表；
- 配置校验失败时回退内置安全默认对手，不影响接口可用性。

## 7. 启动器与存档修改器

- `launcher/src/`：WPF 主启动器；`MainWindow` 负责 UI/交互，`Backend` 负责环境查询、脚本编排、HTTP 查询、热更新/官方更新逻辑；`SettingsWindow` 配置路径与自检；
- `launcher/save_editor/src/`：独立 WPF 存档修改器；通过本机 Admin API 登录（DPAPI 仅保存会话 Cookie），按目标玩家解析 `X-Target-User-Id`，写操作前创建 baseline、写后读回；
- 两者均只使用 Windows 自带 .NET Framework 4.x 与 WPF 引用，无 NuGet 依赖；使用 `csc.exe /codepage:65001` 保证中文字符串编译一致。

## 8. 设计边界

- 单机/本地环境优先，非公网高并发服务器；
- PvP 结果由客户端上报，服务端不实现防作弊或战斗重演；
- 官方支付、平台账号绑定、官方联机/排行榜生态不在范围内；
- 任何未知游戏字段/枚举不得凭猜测填充；扩展时以 `server/data` schema、gamedata 与协议编解码测试为准。

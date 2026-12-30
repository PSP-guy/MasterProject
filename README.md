# BD2 Local Suite — 棕色尘埃2 本地私服

面向 Windows PC **2.41.13** 的本地离线服务端套件，包含：

- 本地游戏服务端（HTTPS 443、管理后台 8899、TCP/UDP 联机网关 9900）
- 原生 WPF 启动器 `BD2Launcher.exe`（官服 / 私服模式无损切换、环境自检、服务管理）
- 独立 WPF 存档修改器 `BD2SaveEditor.exe` 与命令行存档工具
- 可自定义的本地脚本化 PvP / 黄金竞技场对手
- 原版热更跟随与兼容性守卫工具
- 完整测试脚本、构建脚本与文档

> **非商业项目**：与 Neowiz / Gamfs / Brown Dust 2 官方无关联。
> 本项目不包含官方客户端、官方 DLL 或官方音画资源，使用前需自备已安装的官方 PC 客户端并完整下载过游戏资源。
> 仅限个人学习、研究与非商业使用；禁止转售、付费分发或公开上传官方二进制/资源/存档。

---

## 1. 直接运行（Release）

从本仓库的 **Releases** 页面下载：

```text
BD2LocalSuite-2.41.13-v1.3.21-win64.zip
```

（同目录附带 `.sha256.txt` 校验文件。）

解压后得到 `BD2LocalSuite/` 目录。建议解压到路径较短、不含中文的位置，例如 `C:\BD2LocalSuite`。

### 前置条件

- Windows 10 / 11 x64；
- 已安装官方《棕色尘埃2》PC 客户端 **2.41.13**（`BrownDust II.exe` 与原版 `Assembly-CSharp.dll` 未被第三方修改；补丁后哈希见 `client/manifest.json`）；
- 已用官方客户端完整下载过一次资源（官方资源缓存约 16 GB）。首次运行需要这份缓存来生成本地资源镜像与配置表。

> Release 里已经包含便携 Python（含 cryptography / Pillow / numpy / pycryptodome 依赖）、静态配置表、BepInEx 运行时、已编译插件与两个可执行文件，**无需另装 Python/VS/.NET SDK**；Windows 自带的 .NET Framework 4.x 即可运行 WPF 程序。
>
> 本地 HTTPS 自签证书的**私钥不随源码或发行包提供**：首次初始化时在本机生成（优先 Git for Windows 的 openssl，缺失时使用包内 Python + cryptography 兜底），再安装到当前用户受信任根。

### 三步启动

1. 双击 `BD2Launcher.exe`。
2. 首次启动按提示确认游戏目录与资源缓存路径；启动器会自动完成环境初始化、应用客户端补丁、同步热更、启动本地服务端并拉起游戏。
   - 普通安装**不需要管理员权限**：本地 HTTPS 证书安装到当前用户受信任根；只有游戏目录被系统标记为受限完整性时才会请求一次 UAC。
   - 证书与私钥只在本机生成并保留，不随发行包分发；`server\cert\` 已被 `.gitignore` 排除。
   - 初始化前会备份原版 DLL、存档与配置；`LocalLow` 存档会被迁移为双模式隔离目录（官服档 / 私服档互不影响）。
3. 游戏进入自建服登录弹窗后，点击「注册新账号」创建本地账号；勾选「记住密码」后下次自动登录。之后点击 `TOUCH TO START` 即可游玩。

首次冷启动（Unity + BepInEx）通常需要 30–60 秒，之后会进入登录/标题界面。

### 命令行方式（可选）

```powershell
# 初始化环境（幂等；普通安装无需管理员）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1

# 启动私服客户端（自动打补丁、同步热更、启动服务端、拉起游戏）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\play.ps1 -NoPause

# 只读健康检查
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\health.ps1

# 停止游戏与本地服务端
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\stop.ps1

# 运行完整隔离回归测试（请先停止服务端）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1
```

如果启动器没有自动找到路径，可在「路径与环境设置」中手动指定游戏目录与缓存目录，或执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1 `
  -GameDir "<你的官方客户端目录>" `
  -CacheDir "<你的官方资源缓存目录，例如 ...\LocalLow\Unity\Gamfs_BrownDust II>"
```

---

## 2. 功能说明

### 2.1 启动器（BD2Launcher.exe）

- 「打开自建服客户端」：自动切换到私服模式（仅修改 3 处客户端 IL）、部署 BepInEx 插件、切换到隔离存档、增量同步热更、启动服务端并拉起游戏；
- 「打开官服客户端」：自动还原官方原版 DLL、停用私服插件并切回官方存档；
- 「服务端管理后台」：自动启动服务端并打开浏览器管理控制台（默认 `http://127.0.0.1:8899/admin`）；
- 「路径与环境设置」：游戏目录、资源缓存目录、Python 路径与 7 项环境自检；
- 「存档修改器」：按需拉起本地服务端后打开 `BD2SaveEditor.exe`；
- 「检查更新 / 查官服更新」：查看套件与官方游戏版本信息；
- 「重启 / 停止服务端」「桌面快捷方式」等工具按钮。

**双模式隔离**：`LocalLow\Gamfs\BrownDust II` 通过 NTFS Junction 指向当前模式的独立目录，并隔离了资源配置缓存；切回官服不会带入私服数据。切换脚本会备份原版 DLL 并做哈希校验，失败时回滚，不会留下半补丁状态。

### 2.2 存档修改器

**命令行**：`server/tools/save_editor.py`

```powershell
# 推荐通过环境变量提供管理员密码，或交互输入
$env:BD2_SAVE_EDITOR_PASSWORD = "<你的管理员密码>"

python server\tools\save_editor.py users
python server\tools\save_editor.py show --user <玩家账号> --json
python server\tools\save_editor.py set-currency --user <玩家账号> --gold 999999 --free-jewelry 99999 --yes
python server\tools\save_editor.py set-level --user <玩家账号> --level 60 --yes
python server\tools\save_editor.py grant-item --user <玩家账号> --type 1 --id <道具ID> --count 10 --yes
python server\tools\save_editor.py unlock-all --user <玩家账号> --yes
python server\tools\save_editor.py backup --name "before-change"
python server\tools\save_editor.py backups
python server\tools\save_editor.py restore <snapshot-id> --yes
```

- 默认通过本地 Admin API **在线**操作；服务端停止时可用 `--offline` 直接编辑 SQLite（写前自动备份并检查锁与完整性）；
- 所有写操作：先读目标摘要 → 二次确认（自动化用 `--yes`）→ 自动创建服务端 baseline 快照 → 写入 → 读回校验；
- **多用户场景**：管理员默认只拥有自己的存档；必须用 `--user <玩家名>` 或 `--target-user-id <id>` 指定目标玩家，否则会拒绝或按唯一玩家规则处理，不会误改管理员存档；
- 支持列出用户/槽位/摘要、备份/恢复、设置金币/钻石/等级、在线发放道具（离线仅安全类型）、解锁卡带、发邮件、切换/重命名/保护槽位；`--dry-run` 零写入，`--json` 便于自动化；
- 详细字段、退出码与边界见 [docs/SAVE_EDITOR.md](docs/SAVE_EDITOR.md)。

**图形界面**：`BD2SaveEditor.exe`（由启动器「存档修改器」按钮或 `scripts\save-editor.ps1 -Gui` 打开）：

- 中文深色 WPF 界面：服务端地址、管理员账号密码（不保存明文密码；记住会话时仅用 Windows DPAPI 加密保存 Cookie）、目标玩家选择、槽位摘要与编辑表单、二次确认、自动备份与读回校验；
- 服务端未运行时会提示先通过启动器/脚本启动，不会静默失败；
- 建议先在测试账号上验证，再修改主力存档；任何修改前可额外使用 `backup` 做一份显式快照。

### 2.3 本地 PvP / 黄金竞技场脚本对手

- 默认配置：`server/config/pvp_bots.json`，自带 4 名示例对手（新手训练生、青铜挑战者、白银战术家、黄金守门人）；
- 每个对手可配置：名称、头像、VP/展示段位、经验、公会信息、出现权重与 VP 分数段、适用模式（`pvp` / `colosseum`）、首选玩家、固定或加权随机阵容、角色/服装/等级、装备与词条、觉醒、祝福、全局增益（继承玩家或显式列表）、战斗随机种子策略；
- 默认匹配来源为 **`bots_first`**：优先使用本地脚本对手，脚本不可用时才回退真实玩家/旧 AI 镜像；也可切换为 `auto`、`bots_only`、`players_only`；
- 配置修改后无需重启（按文件 mtime/大小热加载）；配置无效时会输出清晰错误并回退内置安全默认，不会让匹配接口崩溃；
- 只读工具：

  ```powershell
  powershell -File scripts\pvp-bots.ps1 validate
  powershell -File scripts\pvp-bots.ps1 list
  powershell -File scripts\pvp-bots.ps1 match --mode pvp --rng-seed 12345
  ```

- 也可编辑 `server/config/pvp_bots.json` 或设置环境变量 `BD2_PVP_BOTS_CONFIG` 指向独立 JSON；配置格式与完整示例见 [docs/PVP_BOTS.md](docs/PVP_BOTS.md)。

> **边界**：PvP 战斗由客户端执行，服务端负责匹配数据、随机种子、结算与历史/回放快照；因此“脚本对手”是可配置的对手档案与匹配脚本，而不是服务端接管战斗 AI。默认对手不进入真实排行榜，也不写入真实玩家账号。

### 2.4 原版更新跟随

统一入口：`server/tools/update_from_official.py`，建议用包装脚本：

```powershell
powershell -File scripts\update.ps1 status       # 只读本地状态
powershell -File scripts\update.ps1 check        # 探测官方版本（只读）；发现热更退出码 2，离线退出码 4
powershell -File scripts\update.ps1 apply --dry-run  # 只读演练
powershell -File scripts\update.ps1 apply        # 备份 → 热更同步 → 校验；失败自动回滚
powershell -File scripts\update.ps1 rollback     # 回滚最近备份（关键配置/清单）
powershell -File scripts\update.ps1 doctor --online
```

- 自动跟随**官方热更**：复用本机官方资源缓存，把新的 `Addressables` 资源、`GameData` 配置表、音效增量镜像到私服目录；备份关键配置与清单，失败自动回滚；
- **兼容性守卫**：若 `Assembly-CSharp.dll` 哈希/大版本与当前基线（2.41.13）不一致，会拒绝盲用旧补丁并生成兼容性报告，退出码 `3`；
- 离线自动降级（退出码 `4`），报告与备份位置、状态机、退出码、自动/人工边界见 [docs/AUTO_UPDATE.md](docs/AUTO_UPDATE.md)；
- **诚实边界**：工具不会自动下载官方新客户端/新资源（需先用官方客户端拉取一次），也**不会自动为未来新版客户端生成新的 DLL 补丁、协议/契约与领域逻辑**。客户端大版本发布后需要人工重新适配；当前基线为 PC 2.41.13。

### 2.5 服务端与联机

- 协议/路由/数据层基于经过实机验证的 2.41.13 研究实现，覆盖登录/账号、首屏同步、角色/服装/装备/道具、卡带/任务/战斗、抽卡/商店/邮件、PvP/竞技场、公会/好友/助战、生活/钓鱼/小游戏等；
- 本地存档使用 SQLite WAL、多存档槽位、请求级 Unit of Work 与自动备份；
- TCP/UDP 9900 提供聊天/房间/公会等实时联机协议网关；本地 PvP 默认使用脚本对手；
- 服务端是单机本地服务器，不是面向公网的高并发服务；请勿直接暴露到公网。

### 2.6 健康检查与测试

```powershell
# 只读检查端口、HTTPS、Admin API、环境与进程
powershell -File scripts\health.ps1

# 完整回归（单元 + 集成 + 契约 + 回归；隔离临时数据库/端口）
powershell -File scripts\test.ps1

# 快速子集
powershell -File scripts\test.ps1 -Suite quick
```

- 测试使用隔离临时目录与 mock/随机端口，不触碰真实存档；全量运行约 5 分钟，结束时报告 `PASS / FAIL / SKIP / NOT RUN` 并校验真实文件零变化；
- **运行全量测试前请先停止真实服务端**（`scripts\stop.ps1`），否则运行中的服务会写 `coverage.json`，导致测试的隔离指纹告警；
- 测试需要内置 Python 中的 Pillow/numpy（Release 已包含；源码环境请使用 `runtime\python` 或自行安装）；
- 测试范围、案例矩阵与手工验收步骤见 [docs/TESTING.md](docs/TESTING.md)。

---

## 3. 目录结构

```text
BD2LocalSuite/
├─ BD2Launcher.exe              # WPF 启动器
├─ BD2SaveEditor.exe            # WPF 存档修改器
├─ LICENSE                      # PolyForm Noncommercial 1.0.0
├─ THIRD_PARTY_NOTICES.md       # 第三方组件声明
├─ ATTRIBUTION.md               # 归属与修改声明
├─ VERSION
├─ README.md
├─ INDEX.md                     # 文档 / 源码导航
├─ docs/                        # 使用、架构、测试、PvP、存档、更新文档
├─ scripts/                     # 一键初始化/启动/停止/健康检查/测试/更新/存档/PvP/打包
├─ server/                      # 本地服务端（Python）
│  ├─ app.py / admin.py / tcp_gateway.py
│  ├─ routes/ domain/ projectors/ store/ gamedata/
│  ├─ config/                   # server.json、live_ops.json、pvp_bots.json
│  ├─ data/                     # 协议 schema/模板/客户端契约/包清单
│  └─ tests/                    # 隔离回归测试
├─ client/                      # 客户端补丁、BepInEx 插件源码、模式切换脚本
│  ├─ patches/ plugins/ assets/
│  ├─ manifest.json
│  └─ bepinex-base/             # Release 内含；源码仓库不包含
├─ launcher/                    # 启动器与存档修改器 WPF 源码
├─ mods/                        # 可选贴图 MOD 使用说明（不含成品图/权重）
├─ tools/                       # 可选辅助工具与 dnlib 依赖
├─ data/                        # 协议/资源清单
├─ analysis/                    # Release 内含：解包静态表与导出数据
├─ runtime/                     # Release 内含：便携 Python 3.12 + Pillow/numpy/pycryptodome
├─ backups/                     # 运行时生成：原版 DLL/存档/更新备份（勿提交）
└─ client/state/、client/profiles/、server/state/、server/logs/  # 本机运行时数据（勿提交）
```

---

## 4. 从源码运行与构建

源码仓库不包含 `analysis/`、`runtime/`、`client/bepinex-base/`、已编译插件与两个 `.exe`；这些在 Release 包中提供。若要从源码自行组装：

1. 下载/解压 Release 包，作为完整运行基线；
2. 将源码仓库覆盖进 Release 目录（先备份 `server/config/server.json`、`server/config/live_ops.json`、`client/state/`、`server/state/`）；
3. 使用 Windows 自带 `.NET Framework 4.x csc.exe` 构建：

   ```powershell
   powershell -File launcher\build.ps1                 # 生成 BD2Launcher.exe
   powershell -File launcher\build_save_editor.ps1     # 生成 BD2SaveEditor.exe
   powershell -File client\plugins\build.ps1 -GameDir "<官方客户端目录>"   # 重新编译 BepInEx 插件
   powershell -File client\apply_private.ps1 -GameDir "<官方客户端目录>"  # 应用补丁与部署插件
   ```

4. 启动器/插件仅依赖 Windows 自带 .NET Framework，无需 Visual Studio；插件编译需要官方客户端目录中的 `BepInEx\core` 与 Unity/游戏托管 DLL（先通过启动器或 `apply_private.ps1` 初始化一次 BepInEx）；
5. 服务端是纯 Python（标准库 + pycryptodome），内置 `runtime\python` 已含 Pillow、numpy 与 cryptography（用于无 openssl 时生成首次运行证书）。

> 不要将 `backups/`、`client/state/`、`client/profiles/`、`server/state/` 数据、`server/logs/`、`server/cdn/` 或官方 DLL/EXE 提交到仓库。仓库自带的 `.gitignore` 已排除这些路径。

---

## 5. 数据、备份与恢复

- 原始官方 `Assembly-CSharp.dll` 首次初始化时自动备份到 `backups/original-managed/`，补丁成品可缓存到 `backups/patched-managed/`；
- 服务端启动/切档/写存档前自动备份到 `backups/state/`；存档修改器写操作前自动创建 baseline 快照；
- 切回官服：启动器「打开官服客户端」，或 `client\restore_original.ps1`（先关闭游戏）；切回私服：`client\switch_private.ps1`；
- 若需要完全恢复初始化前的 `LocalLow`：停止游戏后删除 `LocalLow\Gamfs\BrownDust II` Junction，并把 `client/state/official`（或你自己的备份）移回；
- 修改真实存档前请自行额外备份 `backups/` 与 `client/state/`；修改器的读回校验不等于语义验证，重要操作请先制作快照。

---

## 6. 常见问题

**Q：首次启动黑屏/没有窗口？**
A：Unity + BepInEx 冷启动可达 30–60 秒；观察 `BepInEx\LogOutput.log` 是否出现 `Chainloader startup complete`。若长时间无窗口，确认插件未被杀毒软件拦截（`winhttp.dll`、`BepInEx\plugins\BD2*.dll`）。

**Q：卡在「服务器信息请求超时」或提示与服务器断开？**
A：确认本地服务端 443/8899/9900 在监听（`scripts\health.ps1`）；关闭系统代理或确保 `localhost/127.0.0.1` 不走代理；确认本地证书已受信任（首次初始化会安装到当前用户受信任根）。

**Q：提示缺少资源包/一直 0%？**
A：本私服不下载官方缺失资源。请先用官方客户端完整下载一次全部资源，然后在启动器设置中确认真实缓存路径，再重新启动私服；`server/logs/cdn.log` 可看到 404 的包。

**Q：官方更新后无法启动 / 提示版本不匹配？**
A：先运行 `scripts\update.ps1 check`。热更资源/配置表可自动同步；若客户端 DLL/大版本变化，兼容性守卫会阻止启动并给出报告，需要等待/进行人工适配。不要直接覆盖旧私服目录，先备份。

**Q：启动器要求管理员权限？**
A：普通安装不会。仅当游戏目录带有受限完整性标签（Low/High）或 `hosts` 有残留时才需要一次 UAC；可通过 Windows 设置/管理员终端修复目录完整性后重试。

**Q：存档修改器改错了怎么办？**
A：每次写操作前都会生成 baseline 快照；使用 `scripts\save-editor.ps1 backups` 查看，`restore <id> --yes` 回滚（服务端级还原，覆盖全部用户与槽位）。也可在 `backups/state/` 中恢复服务端自动备份。

**Q：如何自定义 PvP 对手？**
A：编辑 `server/config/pvp_bots.json`（或设置 `BD2_PVP_BOTS_CONFIG`），运行 `scripts\pvp-bots.ps1 validate` 校验；保存后服务端按文件变化热加载。完整字段与示例见 [docs/PVP_BOTS.md](docs/PVP_BOTS.md)。

---

## 7. 已知边界与限制

1. **不承诺“无 Bug”**：本项目基于 2.41.13 的社区研究与协议实现；已对登录、首屏、场景、PvP/竞技场匹配与结算、存档读取/写入/恢复、更新流程做自动化与实机验证，但不可能穷举所有玩法、活动、长时稳定性与真人在线多人场景。
2. **未来客户端版本**：不会自动逆向适配新版客户端；资源/配置表热更可自动跟随本机官方缓存，代码级（DLL 补丁、协议、业务逻辑）变更需人工处理，且会被守卫阻断而非静默误用。
3. **PvP / 联机**：PvP 战斗由客户端执行，服务端不防作弊、不控制战斗 AI；脚本对手是匹配/阵容脚本；真实玩家联机、聊天/公会实时全流程未在所有网络环境中穷举验证。
4. **存档修改器**：在线只支持目标用户的激活槽位；部分离线操作（复杂类型发放、邮件等）仅在线可用；图形界面已编译并通过基础启动检查，建议首次在测试账号使用。
5. **官方服务**：不实现真实支付、官方账号绑定、官方服务器联机或官方排行榜生态；相关入口可能为空或禁用。
6. **平台**：仅面向 Windows x64 / 官方 PC 2.41.13；其他平台或版本不在支持范围。
7. **数据发布**：`backups/`、`client/state/`、`client/profiles/`、`server/state/` 数据、`server/logs/`、`analysis/`、`runtime/` 等只在本机/Release 中使用，不进入源码仓库；请勿在 Issue 中上传令牌、存档或完整日志。

---

## 8. 许可与致谢

- 原创部分与上游修改均遵循 **PolyForm Noncommercial License 1.0.0**（见 [LICENSE](LICENSE)）；仅限个人非商业使用，禁止转售、付费打包、商业分发或公开上传官方客户端/资源/DLL。
- 本项目基于 **BD2SelfHost v1.3.21**（Copyright (c) 2026 duanyunlun）的协议研究与实现修改而来；修改内容与归属声明见 [ATTRIBUTION.md](ATTRIBUTION.md)。
- 第三方组件：便携 Python、pycryptodome、Pillow、numpy、cryptography / cffi / pycparser、BepInEx / UnityDoorstop、dnlib 等，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 本项目与 Neowiz / Gamfs 无关联；《棕色尘埃2》名称、素材与相关知识产权归其权利人所有。

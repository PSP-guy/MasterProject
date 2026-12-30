# 归属与修改声明（ATTRIBUTION）

## 上游

本项目基于 **BD2SelfHost v1.3.21** 的协议研究、服务端实现、客户端补丁/插件与测试框架修改而来。

- 上游项目：BD2SelfHost v1.3.21
- 上游版权：Copyright (c) 2026 duanyunlun
- 许可证：PolyForm Noncommercial License 1.0.0（完整条款见 [LICENSE](LICENSE)）

上游作者与贡献者保留了其原创部分的全部权利；本项目按同一许可证发布修改后的作品，并按许可证要求保留版权声明与许可证文本、标注修改内容。

## 本项目的修改

相对上游 v1.3.21，本项目包含以下主要修改：

1. **启动器与安装体验**
   - 新增「存档修改器」入口；普通安装无需管理员权限：本地 HTTPS 证书安装到当前用户受信任根；仅在目录完整性/hosts 真正受限时才请求提权；
   - 修复非中文 Windows 代码页下中文快捷方式 `.lnk` 路径创建/读取失败的问题；
   - 延长 BepInEx 冷启动日志等待窗口，消除正常启动时的误报；
   - 启动器/更新/页面中的仓库引用统一为本项目；移除上游作者机器路径与无关的旧兼容路径；重新编译可执行文件。
2. **存档修改器**
   - 新增安全 CLI（在线 Admin API / 离线 SQLite），支持多用户目标解析、写前自动 baseline 快照、二次确认、读回校验、备份/恢复、`--dry-run`、`--json`；
   - 新增独立 WPF 存档修改器 `BD2SaveEditor.exe`（中文深色界面、DPAPI 会话记忆、目标玩家选择、槽位与资源编辑、自动备份与校验）。
3. **本地 PvP / 黄金竞技场脚本对手**
   - 新增数据驱动的对手配置 `pvp_bots.json` 与领域模块 `pvp_bots.py`，支持阵容、服装、等级、装备、觉醒、增益、祝福、VP 段位、权重/轮换/首选、种子策略与热加载；
   - 默认匹配来源为 `bots_first`（本地脚本优先，真实玩家与旧 AI 镜像按配置回退）；完整接入 PvP 与 Colosseum 匹配/开战/结算/历史/回放数据；
   - 新增只读 CLI、单元/集成测试与用户文档。
4. **原版更新跟随**
   - 新增 `update_from_official.py`：`status/check/apply/rollback/doctor`、白名单备份/回滚、离线降级、客户端 DLL 兼容性守卫与兼容性报告；
   - 上游热更同步脚本保持职责分离，更新器在其外做安全编排。
5. **工程与文档**
   - 新增一键脚本（初始化/启动/停止/健康检查/测试/更新/存档/PvP/打包）、可复现的便携发行包构建器；
   - 新增架构、测试、PvP、存档修改器、更新与归属文档；重新整理项目导航。
   - 清理本机/内部信息：移除维护者机器路径、账号、日志、截图、运行时状态与开发过程文档，统一使用通用默认路径与占位符。
6. **运行环境**
   - 便携 Python 运行时补充 Pillow、numpy 与 cryptography / cffi / pycparser：前两者支持完整回归与可选 Mod Studio 测试，cryptography 用于在没有 openssl 时于本机首次运行生成 CA:FALSE 自签证书；其他第三方组件保持原样。
   - 新增 `server/tools/make_cert.py` 作为 `client/patches/make_cert.ps1` 的 Python 兜底；本地证书私钥不进入源码仓库与发行包，首次初始化在本机生成。

## 第三方组件

- Python 3.12、pycryptodome、Pillow、numpy、cryptography / cffi / pycparser
- BepInEx 5.4.23.3 / UnityDoorstop、HarmonyX、dnlib
- 许可与声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；Release 内保留相应的第三方许可证文件。

## 合规提示

- **仅限个人学习、研究与本地非商业使用**；严禁转卖、付费打包、付费安装、商业分发或在二手平台售卖。
- 不得公开分发官方 `Assembly-CSharp.dll`、`BrownDust II.exe`、官方音画资源、账号令牌或私人存档。
- 本项目与 Neowiz / Gamfs / Brown Dust 2 官方无关联；游戏名称与素材版权归其权利人所有。
- 《棕色尘埃2》PC 客户端与游戏资源需由使用者自行合法取得并安装；本仓库/Release 不提供官方客户端或受版权保护的官方 DLL。

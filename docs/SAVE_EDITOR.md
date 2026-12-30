# 存档修改器（CLI + 独立 WPF GUI）

> 安全模型：**写前备份、二次确认、写后读回、可回滚**。真实存档操作前请额外保留备份。
> 相关文件：`server/tools/save_editor.py`、`launcher/save_editor/`、`launcher/build_save_editor.ps1`、`BD2SaveEditor.exe`、`scripts/save-editor.ps1`。

## 1. 两种模式

| 模式 | 连接对象 | 适用场景 | 说明 |
|---|---|---|---|
| 在线（默认） | 本机 Admin API（默认 `http://127.0.0.1:8899`） | 服务端运行中；推荐日常使用 | 通过管理员登录与领域服务写入，自动创建服务端 baseline 快照 |
| 离线（`--offline`） | 直接 SQLite（默认 `server/state/bd2.sqlite3`） | 服务端与游戏均已停止 | 写前自动 SQLite Backup、完整性检查、写锁；支持能力较在线少 |

**不要**在服务端运行时直接离线写同一数据库；工具会检测游戏进程/Admin 端口并拒绝不安全的离线写。

## 2. 前置

- 服务端运行中（`scripts\health.ps1` 可确认 443/8899 正常）；
- 管理员账号：默认 `admin`，出厂默认密码见 `server/config/server.json` 的 `auth.default_admin_password`（默认 `admin123`，首次使用后请尽快修改，例如通过 Web 管理后台或 `POST /admin/auth/change_password`）；
- 推荐把密码放在环境变量 `BD2_SAVE_EDITOR_PASSWORD`，避免出现在命令历史中；不传时 CLI 会提示交互输入；
- 游戏账号 `alice` 只是普通玩家账号的示例；请用 `users` 命令查看实际账号。

## 3. 多用户目标解析（重要）

服务端使用本地多账号模型：`admin`（管理员）与通过游戏登录弹窗注册的玩家（普通账号，例如 `player`）各自拥有独立存档。Admin API 的管理员登录默认只绑定管理员自己的存档；如果直接改，会改错对象。

本工具规则：

- 先调用 `/admin/users` 解析所有用户，再通过 `X-Target-User-Id` 显式指定目标；
- **CLI**：`--user <用户名>` 或 `--target-user-id <id>`；未指定时：唯一有效玩家账号自动选中；没有玩家时才选管理员自己；**多个玩家时必须显式指定**，否则拒绝写操作并列出候选；
- **GUI**：顶部「目标玩家」下拉框；默认规则与 CLI 一致并记忆上次选择；
- 目标未绑定有效存档时直接拒绝，不会回退到管理员存档；
- `backup` / `backups` / `restore` 是**服务端级**操作（覆盖全部用户与槽位），不接受 `--user`/`--target-user-id`。

## 4. 快速使用

```powershell
# 查看用户与绑定关系
powershell -File scripts\save-editor.ps1 users
powershell -File scripts\save-editor.ps1 users --json

# 查看目标玩家存档摘要
powershell -File scripts\save-editor.ps1 show --user <玩家账号> --json

# 修改金币/钻石（先 --dry-run 可以只看计划）
powershell -File scripts\save-editor.ps1 set-currency --user <玩家账号> --gold 100000 --free-jewelry 5000 --dry-run
powershell -File scripts\save-editor.ps1 set-currency --user <玩家账号> --gold 100000 --free-jewelry 5000 --yes

# 修改玩家等级（exp=level*1000）
powershell -File scripts\save-editor.ps1 set-level --user <玩家账号> --level 60 --yes

# 在线发放道具/货币（复杂类型仅在线）
powershell -File scripts\save-editor.ps1 grant-item --user <玩家账号> --type 1 --id <道具ID> --count 10 --yes

# 解锁全部卡带
powershell -File scripts\save-editor.ps1 unlock-all --user <玩家账号> --yes

# 发送邮件（仅在线；可附附件 --item TYPE:ID:COUNT）
powershell -File scripts\save-editor.ps1 send-mail --user <玩家账号> --title "补偿" --message "..." --item 1:1001:10 --yes
```

> 具体子命令参数请以 `python server\tools\save_editor.py <command> --help` 为准；`--item-type` / `--item-id` 需要对应客户端版本的静态表 ID。

## 5. 备份与恢复（在线 = 服务端 baseline）

```powershell
# 创建显式快照（整个服务端：全部用户与槽位）
powershell -File scripts\save-editor.ps1 backup --name "before-change" --note "修改前备份"

# 列出可恢复快照
powershell -File scripts\save-editor.ps1 backups

# 还原快照（会先自动再备份当前状态；服务端级还原）
powershell -File scripts\save-editor.ps1 restore <snapshot-id> --yes
```

- 快照 ID 形如 `<时间>_<序号>_<短哈希>_<名称>`；
- 在线写操作会自动创建 baseline 快照，快照存放在 `backups/state/`（由服务端管理与列表接口）；
- 还原会覆盖全部用户与槽位，请确认目标快照；`--dry-run` 可只预览。

## 6. 离线模式

```powershell
# 务必先停止游戏与服务端（scripts\stop.ps1）
python server\tools\save_editor.py --offline list
python server\tools\save_editor.py --offline --db server\state\bd2.sqlite3 show --slot 1
python server\tools\save_editor.py --offline --db server\state\bd2.sqlite3 set-currency --slot 1 --gold 100000 --yes
python server\tools\save_editor.py --offline --db server\state\bd2.sqlite3 backup --name before-edit
```

- 离线写前自动在 `<db 目录>\backups\save_editor\` 创建时间戳快照，并运行 `PRAGMA integrity_check`；
- 多槽位数据库离线操作必须显式指定 `--slot`（避免猜错管理员/激活槽位）；
- 离线不支持：`send-mail`、复杂类型 `grant-item`（角色/装备/服装/随机箱/内容券/皮肤/生活货币等）、`users`、`restore --include-config` 以及非激活槽位在线编辑；
- 离线 `unlock-all` 需要 `analysis/export/common/PackTable.jsonl`（Release 已包含）；
- 若检测到游戏进程或 Admin 端口正在使用同一数据库，会拒绝离线写并给出错误。

## 7. 安全模型

1. **认证**：CLI/GUI 通过 `/auth/api/login` 登录管理员；不保存明文密码；GUI 勾选「记住会话」时仅以 Windows DPAPI（当前用户）加密保存会话 Cookie，保存位置为 `%APPDATA%\BD2SaveEditor\settings.json`；
2. **写前备份**：所有写操作先创建服务端 baseline 快照；备份失败则中止，不写入；
3. **二次确认**：CLI 需要交互确认或 `--yes`；GUI 每次写操作弹确认框；`--dry-run` 零写入；
4. **读回校验**：写入后重新读取目标摘要并断言期望变化；失败时报告错误与可用回滚快照 ID；
5. **参数与边界**：货币/等级等做数值范围校验；不支持的离线操作明确报错，不静默降级；
6. **敏感信息**：不打印密码/令牌；JSON 输出不包含会话 Cookie。

## 8. 退出码与 `--json`

- 退出码（与 `save_editor.py` 内实现一致）：`0` 成功；`1` 一般失败/内部错误；`2` 参数/用法/数据校验错误；`3` 用户取消或非交互缺少 `--yes`；`4` 不支持的操作；`5` 连接失败/服务不可达；`6` 认证或权限失败；`7` 备份/恢复失败；`8` 读回校验失败；`9` 安全闸拒绝（离线写入时服务/游戏仍在使用数据库等）。
- `--json`：stdout 只输出一个 JSON 对象；成功含 `ok: true`、目标槽位/目标用户、`before/after`（写操作）、`verification`、`backup`（如适用）；失败含 `ok: false`、`error`、`exit_code`。

## 9. 图形界面（BD2SaveEditor.exe）

- 打开方式：主启动器「存档修改器」按钮（如服务端未运行会先拉起服务端），或 `powershell -File scripts\save-editor.ps1 -Gui`，或直接运行 `BD2SaveEditor.exe`；
- 支持：地址、管理员账号/密码、记住会话、目标玩家选择、槽位列表/摘要、金币/钻石、玩家等级、发放道具、全解锁、重命名/切换/保护槽位、确认弹窗、自动 baseline、读回校验、成功/失败提示、操作日志；
- 服务端未运行时提示先通过启动器或脚本启动；
- 构建：`powershell -File launcher\build_save_editor.ps1`（Windows 自带 .NET Framework 4.x csc.exe，无 NuGet 依赖）。`BD2SaveEditor.exe --help/--version` 可在无 GUI 环境检查版本与用法。

## 10. 已知限制

- 在线仅支持目标用户的**激活槽位**（Admin API 边界）；离线可在多槽位时显式 `--slot`；
- 游戏内 UserId/昵称不可通过本工具修改（`rename` 只改槽位显示名，现有 Admin API 无昵称端点）；
- 在线 `restore` 覆盖全部用户与槽位，属于服务端级操作；
- GUI 已编译通过基础启动检查；首次使用建议先在测试账号验证；
- 工具不修改游戏规则/协议，仅通过既有 Admin API 或 SQLite 数据表操作；跨版本字段变化可能导致操作失败，请先确认存档与工具版本匹配。

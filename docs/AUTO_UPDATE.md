# 原版更新跟随与兼容性守卫（AUTO_UPDATE）

> 入口：`server/tools/update_from_official.py`；包装脚本：`scripts\update.ps1`。
> 目标版本：官方 PC 2.41.13。上游热更同步器：`server/tools/sync_official_hotfix.py`（职责分离，保持独立）。

## 1. 能自动做什么、不能自动做什么

| 能力 | 状态 | 说明 |
|---|---|---|
| 检测官方客户端/热更版本 | ✅ 自动 | 只读探测官方版本接口，与本机客户端哈希、manifest、`server/config/server.json` 对照 |
| 同步本机官方缓存中的资源/配置表/音频 | ✅ 自动 | 以 NTFS 硬链镜像 `Addressables` 资源、解密/打包 `GameData`、同步 SoundData；不复制大文件 |
| 备份关键配置/清单并在失败时回滚 | ✅ 自动 | 白名单 4 文件；保留备份 ID，可 `rollback` |
| 检测客户端 DLL/大版本变化并阻断 | ✅ 自动 | 命中未知哈希/基线不一致返回退出码 `3`，生成兼容性报告；不盲用旧补丁 |
| 离线运行/降级 | ✅ 自动 | `--offline` 或网络不可用时使用本地快照，退出码 `4` |
| 下载官方新客户端/新资源 | ❌ 不自动 | 需先用官方客户端完整拉取一次资源；工具只镜像本机已有官方缓存 |
| 为新版客户端生成 DLL 补丁/协议/领域逻辑 | ❌ 不自动 | 代码级更新需要人工重新反编译、生成补丁与协议契约、更新静态表并回归；不得声称“全自动适配未来版本” |

**结论**：本项目自动跟随的是**资源/配置表热更与安全守卫**；跨客户端大版本仍需人工适配。

## 2. 常用命令

```powershell
# 本地状态（只读、不联网）
powershell -File scripts\update.ps1 status

# 探测官方版本（只读）；发现可同步热更退出码 2；离线/不可达退出码 4
powershell -File scripts\update.ps1 check

# 离线检查（不联网，使用本地快照）
powershell -File scripts\update.ps1 check --offline

# 只读演练：展示计划，不写任何文件
powershell -File scripts\update.ps1 apply --dry-run

# 执行：只读预检 → 白名单备份 → 调用同步器 → 校验/报告；失败自动回滚
powershell -File scripts\update.ps1 apply

# 回滚最近一次（或 --backup <id>）备份：只恢复白名单配置/清单
powershell -File scripts\update.ps1 rollback
powershell -File scripts\update.ps1 rollback --dry-run

# 环境体检（默认不联网；--online 才探测官方）
powershell -File scripts\update.ps1 doctor
powershell -File scripts\update.ps1 doctor --online
```

通用参数：`--json`（stdout 仅机器可读 JSON）、`--root`、`--game-dir`、`--report-dir`、`--backup-dir`、`--config` 透传。
退出码：`0` 成功/无需操作/dry-run；`1` 一般错误（含参数错误）；`2` `check` 发现可同步热更；`3` 兼容性守卫阻断；`4` 离线或远端不可用降级。

## 3. 版本探测与本地状态

`status` / `load_local_state()` 读取：

- 本机官方客户端目录（解析顺序：`--game-dir` → 环境变量 `BD2_GAME_DIR` → `launcher/config.json` → `client/manifest.json` → 自动探测）；
- `Assembly-CSharp.dll` SHA-256：区分基线（原版）哈希 / 当前补丁哈希 / 未知哈希；
- `client/manifest.json`、`server/config/server.json`、`client/state`、`server/gamedata/_sync_state.json`、当前 bundle/gamedata 版本；
- 最近远端探测快照与指纹（`fingerprints.jsonl`）。

远端探测（只读匿名接口）返回 client 版本、bundle 版本、gamedata 版本与维护状态。离线时 `check` 使用本地最近远端快照并在摘要中明确写“离线，使用本地快照”。

## 4. `apply` 状态机

```text
读本地状态 → DLL/基线守卫
   ├─ 未知/变化/缺失 → 生成 compat_report.json，退出 3（不改状态）
   └─ 通过 → 探测远端（离线时按 --allow-offline 处理）
        → 调用 sync_official_hotfix.py --check（只读预检）
        → 判定无需操作？→ 不备份、不改状态，退出 0
        → 白名单备份 4 个关键文件
        → 调用 sync_official_hotfix.py 执行同步
        → 重新读状态、生成报告/指纹
        → 失败（含上游返回 3）→ 自动回滚本次备份并返回相应退出码
```

白名单备份文件：`server/config/server.json`、`server/config/live_ops.json`、`server/gamedata/_sync_state.json`、`client/manifest.json`。
**永不备份/回滚**：`server/state/**`（玩家存档）、`client/state/**`、`client/profiles/**`、`analysis/**`、`server/gamedata/<version>` 生成物、`server/cdn/**`、HKCU 注册表。

## 5. 兼容性守卫与报告

触发阻断（退出码 `3`）的典型原因：DLL 哈希为未知值、DLL 缺失、基线哈希缺失、客户端大版本变化、manifest 与 server.json 版本不一致、上游守卫返回 3。报告字段包含：

- `compatibility.auto_sync_capable`：可自动同步的项目（资源/配置表/音频等）；
- `compatibility.manual_required`：必须人工处理的项目（DLL 补丁、协议/契约、领域逻辑、回归等）；
- `compatibility.reasons[]`：原因代码与说明；
- 本机/远端指纹与版本。

报告位置（默认，可配置）：`server/logs/update_from_official/`：`latest_report.json`、`compat_report.json`、`history/<run>_<cmd>.json`、`fingerprints.jsonl`；备份默认在 `backups/update_from_official/<id>/`。

## 6. 备份与回滚边界

- `rollback` 只恢复本工具备份的 4 个白名单文件；先做完整性/路径/哈希/JSON 预校验，写入后复核；
- 不恢复：`analysis/**`、`server/gamedata/<version>` 生成物、BundleCache、CDN 镜像、SoundData、官方缓存、`client/state`、`server/state`（玩家存档）与 HKCU 键；
- 因此回滚后资源/配置表可能仍是新版，需按提示重新同步或使用发行包/备份恢复；回滚不会触碰玩家存档；
- 备份/回滚默认不启停服务端；需要重启时由用户手动 `scripts\stop.ps1` / `scripts\play.ps1`（或按需 `--restart-server` 透传）。

## 7. 故障排查

| 现象 | 处理 |
|---|---|
| `check` 返回 4 | 网络不可用/官方接口不可达；使用 `--offline` 查看本地快照，或检查网络后重试；仍可正常启动现有版本 |
| `apply` 返回 3 | 客户端 DLL/大版本变化或基线不一致；不要覆盖旧补丁；查看 `compat_report.json`；需人工重新适配当前版本的补丁链/协议/领域逻辑 |
| 热更后游戏仍显示旧内容 | 官方客户端尚未把新资源下载到本机；先用「打开官服客户端」拉取一次官方更新，再回私服执行 `apply` |
| 同步后个别资源 404 | 检查 `server/logs/cdn.log` 与 `server/config/server.json` 的 `cdn.root_dir`；确认官方缓存完整、路径正确；本工具不联网补下缺失 bundle |
| 想恢复更新前配置 | `scripts\update.ps1 rollback`；仅恢复配置/清单，资源仍为新版；必要时使用发行包整体恢复 |
| 服务端运行中执行更新 | 建议先停止游戏与服务端；默认策略不自动重启服务 |

## 8. 测试

```powershell
Push-Location server
..\runtime\python\python.exe -X utf8 -m unittest tests.unit.test_update_from_official -v
Pop-Location
```

共 32 项离线测试（临时目录 + FakeRunner，不联网、不改真实文件），覆盖：no-op、热更路径（mock）、DLL 守卫、离线降级、rollback、白名单/损坏/篡改备份、备份恢复不覆盖用户存档、CLI JSON 与退出码、报告与指纹。真实只读/演练与真实 `apply` 的边界见 README 与测试指南；真实 `rollback` 未在真实环境执行，仅由模拟测试覆盖。

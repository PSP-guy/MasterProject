# -*- coding: utf-8 -*-
"""BrownDust2 本地私服存档修改器 CLI（安全在线 Admin API + 离线 SQLite 直改）。

定位
====
供本地私服玩家在“不改真实存档、不误操作”的前提下修改存档。默认在线模式通过
`http://127.0.0.1:8899` 的既有 Admin HTTP API 操作；`--offline` 用于**服务端已停止**
时直接对 SQLite 存档库做受控编辑。GUI 版本见 `launcher/save_editor/` 与根目录
`BD2SaveEditor.exe`；本文档只实现 CLI，不修改任何服务端业务代码。

安全模型（请先读）
==================
1. **写前必备份**：所有写命令（set-currency / set-level / grant-item / unlock-all /
   send-mail / switch / rename / protect / restore）在真正写入前创建快照：
   * 在线：调用既有 `POST /admin/baseline/save`（`include_db=true`）生成服务端 baseline
     快照，并立即用 `GET /admin/baseline/list` 读回确认；
   * 离线：用 SQLite Online Backup API（能合并 WAL）导出到
     `<backup-dir>/<id>/bd2.sqlite3`，写 `manifest.json`，再做 `PRAGMA integrity_check`。
   备份失败则不写入；写入/校验失败时错误信息与 `--json` 输出都会带备份 ID 与恢复方式。
2. **二次确认**：计划与变更前后摘要会先打印；交互终端需输入 `y` 确认，脚本/自动化必须
   显式传 `--yes`，否则返回专用退出码 `3` 且不产生任何写入或备份。`--dry-run` 只读、
   不备份、不确认。
3. **读回验证**：每次写入后重新读取权威数据并做断言（货币/等级/道具总数/卡带解锁/
   槽位名称与保护/切换结果/整库账号与核心表计数等）；失败返回退出码 `8` 并指出备份。
4. **离线安全闸**：离线写操作前必须通过：
   * 存档库存在、`PRAGMA integrity_check == ok`、核心表齐全；
   * 未检测到游戏客户端 `BrownDust II.exe` 在运行（`tasklist` 探测；跨平台恒为未运行）；
   * 若未显式指定 `--db`：默认 Admin 端口（默认 127.0.0.1:8899）不可连接，否则视为
     服务端仍在运行并拒绝离线写入；
   * `BEGIN IMMEDIATE` 取得写锁成功（失败 = 被其它进程占用/锁定 -> 退出码 9）。
   离线修改期间服务端必须保持停止；本工具不会启动/停止任何真实服务或游戏。
5. **多用户目标解析（防止默认误改管理员自己的存档）**：存在多个 auth_user 时，
   `POST /auth/api/login` 得到的管理员身份默认只对应 admin 自己的存档（account 1）；
   真正的游戏账号（如 alice / account 2）必须带 `target_user_id` 才能读写。
   Admin API 通过 `X-Target-User-Id` 请求头 / body / query 的 `target_user_id` 切换目标；
   本工具对 GET/POST 统一发送 `X-Target-User-Id`。CLI 的规则：
   * `--user <用户名>`：经 `GET /admin/users` 精确解析为 auth_user.id（大小写不敏感的唯一
     匹配也接受，歧义/不存在则报错）；
   * `--target-user-id <ID>`：直接指定 auth_user.id；
   * 两者都不给：**若恰好有 1 个非管理员且绑定有效存档的玩家 -> 自动选中该玩家**
     （payload 中 `target_user.defaulted=true`）；若没有玩家（只有管理员）-> 管理员自己；
     若有多个玩家 -> 拒绝（退出码 2）并列出候选，必须显式选择。
   因此默认不会误改 admin 自己的存档；需要操作 admin 自己的存档时显式传 `--user admin`。
   目标用户没有有效存档绑定（account_id<=0 或 owner_index<=0）时直接拒绝，避免服务端
   `_user_aid` 静默回退到激活槽位。`users` 子命令可列出用户与绑定关系。
   `backup/backups/restore` 是服务端级（全部用户/槽位）操作，不接受 `--user/--target-user-id`。
6. **槽位约束（在线 API 的既有边界）**：在线数据修改命令的 `--slot` 只能指向**目标用户**
   的当前激活槽位；指向非激活槽位会被拒绝（退出码 4）并提示先 `switch`（switch 也按目标
   用户生效）。`switch/rename/protect` 可直接指定目标用户的任意槽位；`list/show` 对非激活
   槽位只显示 `/admin/slots` 能提供的概要（`detail_limited=true`）。
   离线模式按 `--slot <存档ID>` 操作：**库中存在多个槽位时，离线数据写命令必须显式
   `--slot`**（不接受 `--user`；离线没有 auth 上下文，不会猜测“激活/管理员”槽位）；
   只读 `show` 与单槽位库仍可省略。
7. **不支持的离线操作**（明确报错退出码 4，不静默降级）：
   * `send-mail`：邮件索引/过期时间/附件结算涉及服务端领域逻辑，仅在线支持；
   * `grant-item` 的非堆叠复杂类型（角色 6、装备 10、服装 11、内容券 19、随机箱 9、
     图鉴/食谱 7/17、皮肤/奖杯 28/45、形象 61/62、生活货币 64/73/74 等）：离线仅支持
     货币类型 `2/3/4/12/20` 与普通堆叠类型 `1/5/8/13/25`，其余请启动服务端后在线发放；
   * `restore --include-config`（配置还原）仅在线支持，离线恢复只恢复数据库。
8. **不会做的事**：不打印/记录管理员密码；不绕过登录与 RBAC；不修改 `server/admin.py`
   或任何领域代码；不自动停止服务端/游戏；不触碰非目标数据库；不删除任何备份。

在线 / 离线字段对照（以真实代码为准）
=====================================
* 登录：`POST /auth/api/login {"username","password"}` -> Set-Cookie `bd2_admin_sid`；
  `GET /auth/api/me` 校验会话；需要 `role == "admin"`。
* 用户/目标：`GET /admin/users`（admin-only）列出 auth 用户及其 account_id/owner_index；
  之后所有请求带 `X-Target-User-Id: <auth_user.id>`，或 body/query 的 `target_user_id`。
* 槽位：`GET /admin/slots`、`GET /admin/summary`、`GET /admin/state`；
  `POST /admin/slots/{switch,rename,protect}`。
* 货币：`POST /admin/set_currency` 请求字段是 **camelCase**：
  `gold`、`freeJewelry`、`jewelry`、`catalyst`、`mileage`。CLI 参数用 snake_case
  （`--gold/--free-jewelry/--jewelry/--catalyst/--mileage`），内部映射到真实字段。
  `state_summary` 的 Gold/FreeJewelry = max(account_profile 值, player_item 中
  类型 4/3 的数量)；离线写入会同时更新 profile 与 player_item，保证读回一致。
* 等级：`POST /admin/set_level {"level"}`；底层写 `exp = level*1000` 与
  `level_reward = level`（UserDBInfo 无 Level 字段，为官方近似语义）。
* 发放：`POST /admin/grant_item {"itemId","count","itemType"}`。
* 全解锁：`POST /admin/unlock_all`；底层 `world_quest.unlock_all_packs` 把
  `PackTable.jsonl` 中 `0 < Id < 10000` 且 `PackHide` 为假的卡带以及已有卡带行
  设为 `is_buy=1, clear_quest_count=9999`。
* 邮件：`POST /admin/send_mail {"title","message","sender","items":[{"Type","Id","Count"}]}`。
* 备份：`POST /admin/baseline/save {"name","note","include_db"}`、
  `GET /admin/baseline/list`、`POST /admin/baseline/restore
  {"id","confirm":true,"restore_ops":false,"restore_db":true}`（还原前服务端自动
  生成 safety backup，返回 `auto_backup_id`）。
* 离线 SQLite 表：`account` / `account_profile` / `meta` / `player_item` /
  `player_char` / `player_costume` / `player_equip` / `pack_state` / `player_mail` /
  `account_tutorial` / `player_mission` / `player_deck` / `section`。

退出码
======
0 成功（含 --dry-run 与已确认无需变更的只读命令）
1 一般错误（服务端业务错误 / 未预期错误 / 快照不存在等）
2 参数与校验错误（范围非法、缺少必填项、槽位不存在、无变化等）
3 需要二次确认：未传 --yes 且非交互，或用户取消
4 当前模式不支持该操作（如离线 send-mail、离线复杂类型发放、在线改非激活槽位）
5 无法连接服务端（会提示先用 BD2Launcher.exe / server\\server_ctrl.ps1 启动）
6 认证/权限失败（密码错误、非管理员、会话失效；还原后会话失效也归此类上报）
7 备份创建或备份读回校验失败
8 写入后读回验证失败（错误中会带备份信息）
9 离线安全闸失败（库不存在/损坏/缺表/被锁定/检测到服务端或游戏仍在运行）

AI 导航（按源码顺序）
====================
- 常量、退出码、EditorError、校验工具：文件顶部。
- Options / 参数解析 build_parser：`parse_args`、`Options`。
- 在线客户端：`AdminClient`、`_online_login`、`_online_backup`、`_online_fetch_data`。
- 多用户目标解析：`_resolve_online_target`、`_online_user_view`、`_announce_target`、`cmd_users`。
- 离线访问：`OfflineDB`、`_make_offline_backup`、`_restore_db_from_snapshot`、离线摘要。
- 摘要归一化：`build_online_summary`、`_offline_summary`、`_format_summary`。
- 各子命令：`cmd_list` / `cmd_show` / `cmd_backup` / `cmd_backups` / `cmd_restore` /
  `cmd_set_currency` / `cmd_set_level` / `cmd_grant_item` / `cmd_unlock_all` /
  `cmd_send_mail` / `cmd_switch` / `cmd_rename` / `cmd_protect`。
- 入口：`main`、`_dispatch`、`_report_error`。

用法示例（PowerShell；密码建议用环境变量，避免留在命令历史里）
==============================================================
    $env:BD2_SAVE_EDITOR_PASSWORD = '<管理员密码>'
    python server\\tools\\save_editor.py users
    python server\\tools\\save_editor.py list
    python server\\tools\\save_editor.py --user alice show --slot 1
    python server\\tools\\save_editor.py --user admin list
    python server\\tools\\save_editor.py set-currency --gold 100000 --free-jewelry 5000 --yes
    python server\\tools\\save_editor.py set-level 60 --yes
    python server\\tools\\save_editor.py grant-item --type 8 --id 1000 --count 25 --yes
    python server\\tools\\save_editor.py unlock-all --yes
    python server\\tools\\save_editor.py backup --name before-boss
    python server\\tools\\save_editor.py backups
    python server\\tools\\save_editor.py restore <快照ID> --yes

    # 离线（务必先停止服务端与游戏）
    python server\\tools\\save_editor.py --offline show
    python server\\tools\\save_editor.py --offline list
    python server\\tools\\save_editor.py --offline set-currency --slot 2 --gold 100000 --yes
    python server\\tools\\save_editor.py --offline backup
    python server\\tools\\save_editor.py --offline restore <快照ID> --yes

测试隔离
========
`server/tests/unit/test_save_editor.py` 仅使用临时 SQLite 文件与 127.0.0.1 随机端口
的隔离 Admin 服务端 / mock，不连接真实 8899/443，不写真实 `server/state`、不启动游戏。
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "1.0.0"

SERVER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_DIR.parent
DEFAULT_URL = "http://127.0.0.1:8899"
DEFAULT_DB_PATH = SERVER_DIR / "state" / "bd2.sqlite3"
DEFAULT_PACK_TABLE = REPO_ROOT / "analysis" / "export" / "common" / "PackTable.jsonl"
ENV_PASSWORD = "BD2_SAVE_EDITOR_PASSWORD"
ENV_URL = "BD2_SAVE_EDITOR_URL"
ENV_USERNAME = "BD2_SAVE_EDITOR_USERNAME"
ENV_BACKUP_DIR = "BD2_SAVE_EDITOR_BACKUP_DIR"
ENV_DEBUG = "BD2_SAVE_EDITOR_DEBUG"

# 与 server/domain/world_quest.py 的 UNLOCK_COUNT 保持一致（不直接 import 领域代码，保持离线独立）。
UNLOCK_COUNT = 9999
DEFAULT_NEXT_INVEN_INDEX = 552133984

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_CONFIRM = 3
EXIT_UNSUPPORTED = 4
EXIT_CONNECT = 5
EXIT_AUTH = 6
EXIT_BACKUP = 7
EXIT_VERIFY = 8
EXIT_SAFETY = 9

# CLI / GUI 统一的输入上限（避免 int32 溢出与明显不合理的值破坏客户端；不是服务端限制）。
MAX_CURRENCY = 2_000_000_000
MAX_LEVEL = 9999
MAX_ITEM_COUNT = 1_000_000
MAX_ITEM_TYPE = 999
MAX_ITEM_ID = 99_999_999
MAX_SLOT_NAME = 64

CURRENCY_FIELDS = {
    "gold": {"api": "gold", "profile": "gold", "item_type": 4, "label": "金币"},
    "free_jewelry": {"api": "freeJewelry", "profile": "free_jewelry", "item_type": 3, "label": "免费钻"},
    "jewelry": {"api": "jewelry", "profile": "jewelry", "item_type": None, "label": "付费钻"},
    "catalyst": {"api": "catalyst", "profile": "catalyst", "item_type": None, "label": "天赋特效药"},
    "mileage": {"api": "mileage", "profile": "mileage", "item_type": None, "label": "里程"},
}
# 离线 grant-item：可安全“累加堆叠”的普通道具类型（与在线 reward 领域逻辑一致或等价）。
# 其余类型（角色/装备/服装/皮肤/随机箱/期限票券/图鉴食谱等）需要领域代码，离线一律拒绝。
OFFLINE_STACK_TYPES = {1, 5, 8, 13, 25}
OFFLINE_CURRENCY_TYPES = {2, 3, 4, 12, 20}
OFFLINE_GRANT_TYPES = OFFLINE_STACK_TYPES | OFFLINE_CURRENCY_TYPES
# 领域常量（见 server/domain/economy/currencies.py），仅用于说明与离线校验。
ITEM_TYPE_CHAR = 6
ITEM_TYPE_EQUIP = 10
ITEM_TYPE_COSTUME = 11
ITEM_TYPE_RANDOM_BOX = 9
ITEM_TYPE_CONTENT_TICKET = 19

REQUIRED_TABLES = {
    "account",
    "account_profile",
    "meta",
    "player_item",
    "player_char",
    "player_costume",
    "player_equip",
    "pack_state",
    "player_mail",
    "account_tutorial",
    "player_mission",
    "player_deck",
    "section",
}
TABLE_COUNT_NAMES = (
    "account",
    "account_profile",
    "player_item",
    "player_equip",
    "player_char",
    "player_costume",
    "pack_state",
    "player_mail",
    "account_tutorial",
    "player_mission",
    "player_deck",
    "section",
)
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_PROFILE_DEFAULTS = {
    "gold": 0,
    "free_jewelry": 0,
    "jewelry": 0,
    "catalyst": 0,
    "mileage": 0,
    "exp": 0,
    "level_reward": 1,
    "total_battle_power": 0,
    "highest_total_battle_power": 0,
    "master_title_name": "",
}
_SLOT_FLAG_KEYS = (
    "id",
    "slot_no",
    "slot_name",
    "slot_tag",
    "is_protected",
    "is_active",
    "owner_index",
    "user_id",
    "last_play_pack",
    "master_title_name",
)


class EditorError(Exception):
    """带退出码与结构化细节的可预期错误。"""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR, details: dict | None = None):
        super().__init__(message)
        self.message = str(message)
        self.exit_code = int(exit_code)
        self.details = dict(details or {})


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _now_ms() -> int:
    return int(time.time() * 1000)


def _int(value, default: int = 0) -> int:
    try:
        if isinstance(value, bool):
            return int(value)
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _check(checks: list[dict], name: str, ok: bool, detail: str = "") -> None:
    """记录一项读回校验；失败立即抛 EXIT_VERIFY（调用方负责补挂备份信息）。"""
    checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    if not ok:
        raise EditorError(
            f"读回验证失败：{name}" + (f"（{detail}）" if detail else ""),
            EXIT_VERIFY,
            details={"checks": checks},
        )


def _attach_backup(exc: EditorError, backup: dict | None) -> EditorError:
    if backup:
        details = dict(exc.details or {})
        details["backup"] = backup
        exc.details = details
    return exc


def _check_unit_interval(value, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EditorError(f"{name} 必须是整数。", EXIT_USAGE)
    if value < minimum or value > maximum:
        raise EditorError(f"{name} 超出允许范围 [{minimum}, {maximum}]：{value}", EXIT_USAGE)
    return value


def _validate_slot_name(name: str) -> str:
    clean = str(name or "").strip()
    if not clean:
        raise EditorError("槽位名称不能为空。", EXIT_USAGE)
    if any(ord(ch) < 32 for ch in clean):
        raise EditorError("槽位名称不能包含换行或控制字符。", EXIT_USAGE)
    if len(clean) > MAX_SLOT_NAME:
        raise EditorError(f"槽位名称过长（最多 {MAX_SLOT_NAME} 个字符）。", EXIT_USAGE)
    return clean


def _normalize_base_url(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        raise EditorError("服务端地址不能为空，例如 http://127.0.0.1:8899。", EXIT_USAGE)
    if "://" not in text:
        text = "http://" + text
    try:
        parsed = urllib.parse.urlparse(text)
        port = parsed.port  # 触发非法端口校验
    except ValueError as exc:
        raise EditorError(f"服务端地址格式非法：{raw}（{exc}）", EXIT_USAGE) from exc
    if parsed.scheme not in ("http", "https"):
        raise EditorError("服务端地址仅支持 http:// 或 https://。", EXIT_USAGE)
    if not parsed.hostname:
        raise EditorError("服务端地址缺少主机名，例如 http://127.0.0.1:8899。", EXIT_USAGE)
    path = (parsed.path or "").rstrip("/")
    if path not in ("", "/admin"):
        raise EditorError(
            "服务端地址应填写基础地址（如 http://127.0.0.1:8899），不要附带 /admin 以外的路径。",
            EXIT_USAGE,
        )
    # 统一还原为 scheme://netloc（保留 IPv6 方括号与端口）。
    return f"{parsed.scheme}://{parsed.netloc}"


def _admin_port_reachable(url: str, timeout: float = 0.6) -> bool:
    """仅探测本机回环地址上的 Admin 端口；离线写入前用于判断服务端是否仍在运行。"""
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def game_running() -> bool:
    """探测《BrownDust II.exe》是否在运行；非 Windows 或探测失败时返回 False。"""
    if os.name != "nt":
        return False
    try:
        proc = subprocess.run(
            ["tasklist.exe", "/FI", "IMAGENAME eq BrownDust II.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=5,
        )
        return b'"browndust ii.exe"' in (proc.stdout or b"").lower()
    except Exception:
        return False


def _say(opts: "Options", text: str = "", *, stream=None) -> None:
    """人类模式输出；--json 模式下 stdout 必须保持纯 JSON，因此不打印。"""
    if opts.json or opts.quiet:
        return
    target = stream if stream is not None else sys.stdout
    print(text, file=target)


def _warn(opts: "Options", warnings: list[str], text: str) -> None:
    warnings.append(text)
    if not opts.json and not opts.quiet:
        print(f"[提示] {text}", file=sys.stderr)


def _emit(opts: "Options", payload: dict) -> int:
    if opts.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return EXIT_OK


def _confirm(opts: "Options", plan_text: str = "") -> bool:
    """写操作二次确认；用户取消返回 False。非交互且未 --yes 时抛 EXIT_CONFIRM。"""
    if opts.dry_run or opts.yes:
        return True
    if not sys.stdin.isatty():
        raise EditorError(
            "该写操作需要二次确认：请在交互终端中确认，或在命令中显式追加 --yes。",
            EXIT_CONFIRM,
        )
    out = sys.stderr if opts.json else sys.stdout
    if plan_text:
        out.write(plan_text.rstrip() + "\n")
    out.write("确认执行以上修改？输入 y 确认，其他任意输入取消 [y/N]: ")
    out.flush()
    try:
        line = sys.stdin.readline()
    except (EOFError, KeyboardInterrupt) as exc:
        out.write("\n")
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM) from exc
    return str(line or "").strip().lower() in ("y", "yes", "是")


# ---------------------------------------------------------------------------
# 参数解析与运行选项
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    mode = common.add_mutually_exclusive_group()
    mode.add_argument("--online", dest="mode", action="store_const", const="online",
                      default=argparse.SUPPRESS, help="通过 Admin HTTP API 操作（默认）")
    mode.add_argument("--offline", dest="mode", action="store_const", const="offline",
                      default=argparse.SUPPRESS, help="服务端停止时直接编辑 SQLite（自动备份 + 锁/完整性检查）")
    common.add_argument("--url", default=argparse.SUPPRESS,
                        help=f"服务端基础地址（默认 {DEFAULT_URL}，也可用环境变量 {ENV_URL}）")
    common.add_argument("--username", default=argparse.SUPPRESS,
                        help=f"管理员账号（默认 admin / 环境变量 {ENV_USERNAME}）")
    common.add_argument("--password", default=argparse.SUPPRESS,
                        help=f"管理员密码（不推荐写在命令行；建议用环境变量 {ENV_PASSWORD} 或交互输入）")
    common.add_argument("--db", default=argparse.SUPPRESS,
                        help="离线模式下的 SQLite 存档路径（默认 server/state/bd2.sqlite3 或 BD2_STATE_DB）")
    common.add_argument("--backup-dir", default=argparse.SUPPRESS,
                        help=f"离线快照目录（默认 <db 目录>/backups/save_editor 或 {ENV_BACKUP_DIR}）")
    common.add_argument("--pack-table", default=argparse.SUPPRESS,
                        help="离线 unlock-all 使用的 PackTable.jsonl 路径（默认 analysis/export/common/PackTable.jsonl）")
    common.add_argument("--timeout", type=float, default=argparse.SUPPRESS,
                        help="在线 HTTP 请求超时秒数（默认 10）")
    common.add_argument("--slot", type=int, default=argparse.SUPPRESS,
                        help="目标槽位 ID（默认当前激活槽位；在线仅支持当前激活槽位）")
    target_group = common.add_mutually_exclusive_group()
    target_group.add_argument("--user", default=argparse.SUPPRESS, metavar="USERNAME",
                              help="在线目标玩家用户名（经 /admin/users 解析为 target_user_id；"
                                   "未指定时：唯一玩家账号自动选中，多玩家必须显式指定，绝不默认改管理员自己的存档）")
    target_group.add_argument("--target-user-id", dest="target_user_id", type=int, default=argparse.SUPPRESS,
                              help="在线目标 auth_user ID（等价于 --user；对应 /admin/users 的 id）")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="输出机器可读 JSON（stdout 仅 JSON；错误也输出 JSON）")
    common.add_argument("--yes", "-y", action="store_true", default=argparse.SUPPRESS,
                        help="跳过交互二次确认（自动化必填）")
    common.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                        help="演练：只读并输出计划，不确认、不备份、不写入")
    common.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS,
                        help="人类模式少打印提示（不影响错误与 JSON）")

    parser = argparse.ArgumentParser(
        prog="save_editor.py",
        parents=[common],
        description="BrownDust2 本地私服存档修改器 CLI（安全在线 Admin API / 离线 SQLite）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python server\\tools\\save_editor.py list\n"
            "  python server\\tools\\save_editor.py users\n"
            "  python server\\tools\\save_editor.py --user alice list\n"
            "  python server\\tools\\save_editor.py --user alice show --slot 1\n"
            "  python server\\tools\\save_editor.py set-currency --gold 100000 --free-jewelry 5000 --yes\n"
            "  python server\\tools\\save_editor.py set-level 60 --yes\n"
            "  python server\\tools\\save_editor.py grant-item --type 8 --id 1000 --count 25 --yes\n"
            "  python server\\tools\\save_editor.py unlock-all --yes\n"
            "  python server\\tools\\save_editor.py backup --name before-boss\n"
            "  python server\\tools\\save_editor.py restore <快照ID> --yes\n"
            "  python server\\tools\\save_editor.py --offline list\n"
            "\n安全：写操作先备份、二次确认（或 --yes）、读回验证；退出码见 docs/SAVE_EDITOR.md。\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"BD2 save_editor {VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    sub.add_parser("list", parents=[common], help="列出槽位与摘要")
    sub.add_parser("users", parents=[common], help="列出 auth 用户及其存档绑定（在线；解析 --user）")
    p_show = sub.add_parser("show", parents=[common], help="显示槽位/存档摘要")
    p_show.add_argument("slot_id", nargs="?", type=int, default=None,
                        help="槽位 ID（可省略；也可用 --slot）")

    p_backup = sub.add_parser("backup", parents=[common], help="创建快照（在线 baseline / 离线 SQLite backup）")
    p_backup.add_argument("--name", default="", help="快照显示名称")
    p_backup.add_argument("--note", default="", help="快照备注")

    sub.add_parser("backups", parents=[common], help="列出可恢复快照")

    p_restore = sub.add_parser("restore", parents=[common], help="从快照还原（会先自动备份当前存档）")
    p_restore.add_argument("snapshot_id", help="快照 ID（来自 backups 命令）")
    p_restore.add_argument("--include-config", action="store_true",
                           help="在线模式同时还原 live_ops.json / server.json（离线不支持）")

    p_cur = sub.add_parser("set-currency", parents=[common], help="设置货币（未指定的保持不变）")
    p_cur.add_argument("--gold", type=int, default=None, help="金币（>=0）")
    p_cur.add_argument("--free-jewelry", dest="free_jewelry", type=int, default=None, help="免费钻（>=0）")
    p_cur.add_argument("--jewelry", type=int, default=None, help="付费钻（>=0）")
    p_cur.add_argument("--catalyst", type=int, default=None, help="天赋特效药（>=0）")
    p_cur.add_argument("--mileage", type=int, default=None, help="里程（>=0）")

    p_lv = sub.add_parser("set-level", parents=[common], help="设置玩家等级（exp=level*1000）")
    p_lv.add_argument("level", type=int, help=f"等级 1..{MAX_LEVEL}")

    p_grant = sub.add_parser("grant-item", parents=[common], help="发放道具/货币（在线全类型；离线仅安全类型）")
    p_grant.add_argument("--type", "--item-type", dest="item_type", type=int, required=True,
                         help="itemType，如 8=资源、3=免费钻、4=金币、6=角色、11=服装、10=装备")
    p_grant.add_argument("--id", "--item-id", dest="item_id", type=int, required=True,
                         help="itemId（货币通常为 0）")
    p_grant.add_argument("--count", type=int, default=1, help="数量（>=1）")

    sub.add_parser("unlock-all", parents=[common], help="解锁全部卡带")

    p_mail = sub.add_parser("send-mail", parents=[common], help="向当前激活存档发送邮件（仅在线）")
    p_mail.add_argument("--item", dest="items", action="append", default=[],
                        metavar="TYPE:ID:COUNT", help="邮件附件，可重复，如 3:0:500 或 11:64701:1")
    p_mail.add_argument("--title", default="", help="邮件标题（留空则由服务端生成）")
    p_mail.add_argument("--message", default="", help="邮件正文")
    p_mail.add_argument("--sender", default="", help="发件人（默认：自建服管理台）")

    p_sw = sub.add_parser("switch", parents=[common], help="切换当前激活槽位（写前自动备份）")
    p_sw.add_argument("slot_id", type=int, help="目标槽位 ID")
    p_rn = sub.add_parser("rename", parents=[common], help="重命名槽位（写前自动备份）")
    p_rn.add_argument("slot_id", type=int, help="目标槽位 ID")
    p_rn.add_argument("name", help="新槽位名称")
    p_pr = sub.add_parser("protect", parents=[common], help="开启/关闭槽位保护锁（写前自动备份）")
    p_pr.add_argument("slot_id", type=int, help="目标槽位 ID")
    p_pr.add_argument("state", choices=("on", "off"), help="on=开启保护，off=解除保护")
    return parser


class Options:
    """把 argparse 结果与默认值/环境变量收敛为运行选项。"""

    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.command = getattr(args, "command", None)
        self.mode = getattr(args, "mode", None) or "online"
        if self.mode not in ("online", "offline"):
            self.mode = "online"
        self.url = _normalize_base_url(
            getattr(args, "url", None) or os.environ.get(ENV_URL) or DEFAULT_URL
        )
        self.username = (
            getattr(args, "username", None)
            or os.environ.get(ENV_USERNAME)
            or "admin"
        )
        self._password = getattr(args, "password", None)
        self.timeout = float(getattr(args, "timeout", None) or 10.0)
        if self.timeout <= 0 or self.timeout > 120:
            raise EditorError("--timeout 必须在 (0, 120] 秒范围内。", EXIT_USAGE)

        raw_db = getattr(args, "db", None)
        self.explicit_db = bool(raw_db)
        env_db = os.environ.get("BD2_STATE_DB")
        self.db_path = os.path.abspath(str(raw_db or env_db or str(DEFAULT_DB_PATH)))

        backup_arg = getattr(args, "backup_dir", None)
        self.backup_dir = os.path.abspath(
            str(backup_arg or os.environ.get(ENV_BACKUP_DIR))
            if (backup_arg or os.environ.get(ENV_BACKUP_DIR))
            else os.path.join(os.path.dirname(self.db_path), "backups", "save_editor")
        )
        baseline_env = os.environ.get("BD2_BACKUPS_DIR")
        self.baseline_dir = os.path.abspath(
            baseline_env if baseline_env else os.path.join(os.path.dirname(self.db_path), "backups")
        )

        pack_arg = getattr(args, "pack_table", None)
        export_env = os.environ.get("BD2_EXPORT_DIR")
        self.pack_table = os.path.abspath(
            str(pack_arg)
            if pack_arg
            else (
                os.path.join(export_env, "common", "PackTable.jsonl")
                if export_env
                else str(DEFAULT_PACK_TABLE)
            )
        )

        self.slot = getattr(args, "slot", None)
        self.user = getattr(args, "user", None)
        self.target_user_id = getattr(args, "target_user_id", None)
        if self.target_user_id is not None and int(self.target_user_id) <= 0:
            raise EditorError("--target-user-id 必须是正整数。", EXIT_USAGE)
        self.json = bool(getattr(args, "json", False))
        self.yes = bool(getattr(args, "yes", False))
        self.dry_run = bool(getattr(args, "dry_run", False))
        self.quiet = bool(getattr(args, "quiet", False))


def _resolve_password(opts: Options) -> str:
    given = opts._password
    if given is not None and str(given) != "":
        return str(given)
    env_pw = os.environ.get(ENV_PASSWORD)
    if env_pw:
        return env_pw
    if sys.stdin.isatty():
        try:
            pw = getpass.getpass("管理员密码: ")
        except (EOFError, KeyboardInterrupt) as exc:
            raise EditorError("已取消输入管理员密码。", EXIT_CONFIRM) from exc
        if pw:
            return pw
    raise EditorError(
        "未提供管理员密码：请设置环境变量 BD2_SAVE_EDITOR_PASSWORD、使用 --password，"
        "或在交互终端中运行以便安全输入（密码不会写入日志）。",
        EXIT_USAGE,
    )


# ---------------------------------------------------------------------------
# 在线 Admin API 客户端
# ---------------------------------------------------------------------------
class AdminClient:
    """仅依赖标准库的 Admin HTTP 客户端（Cookie 会话 + JSON）。"""

    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = _normalize_base_url(base_url)
        self.timeout = float(timeout)
        # 多 auth_user 时（真实部署常见：admin + alice），Admin API 默认只操作
        # 管理员自己的存档；必须通过 X-Target-User-Id 指向玩家 auth_user，避免误改 admin 存档。
        self.target_user_id: int | None = None
        self.target: dict | None = None
        self.user: dict = {}
        self.cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.cookies),
        )

    def _open(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        url = self.base_url + path
        data = None
        headers = {
            "Accept": "application/json",
            "User-Agent": f"BD2SaveEditor/{VERSION}",
        }
        if self.target_user_id:
            # _resolve_target / _resolve_target_strict 在 body、query 之后也会读取该请求头；
            # GET 与 POST 统一注入，保证 /admin/slots、/admin/summary、/admin/state 与写接口
            # 全部作用于同一目标用户。
            headers["X-Target-User-Id"] = str(int(self.target_user_id))
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                status = int(getattr(resp, "status", 200))
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                raw = exc.read()
            except Exception:
                raw = b""
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise EditorError(
                f"无法连接服务端 {self.base_url}（{reason}）。请先通过 BD2Launcher.exe 或 "
                "server\\server_ctrl.ps1 -Action start 启动本地自建服；若服务端已停止且你确认要"
                "直接改库，请改用 --offline 并阅读安全提示。",
                EXIT_CONNECT,
            ) from exc
        try:
            doc = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            doc = {"ok": False, "error": f"服务端返回了非 JSON 响应（HTTP {status}）"}
        if not isinstance(doc, dict):
            doc = {"ok": False, "error": f"服务端返回了非对象 JSON 响应（HTTP {status}）"}
        return status, doc

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        status, doc = self._open(method, path, body)
        err = str(doc.get("error") or "")
        if status == 401:
            raise EditorError(f"认证失败或会话已失效：{err or 'unauthorized'}", EXIT_AUTH)
        if status == 403:
            raise EditorError(f"权限不足：{err or 'forbidden'}", EXIT_AUTH)
        if status >= 400 or doc.get("ok") is False:
            if status in (400, 409, 422):
                code = EXIT_USAGE
            elif status == 404:
                code = EXIT_ERROR
            else:
                code = EXIT_ERROR
            raise EditorError(
                f"服务端拒绝请求（HTTP {status}）：{err or '未知错误'}", code,
                details={"http_status": status},
            )
        return doc

    def login(self, username: str, password: str) -> dict:
        status, doc = self._open(
            "POST", "/auth/api/login", {"username": str(username), "password": str(password)}
        )
        if status != 200 or not doc.get("ok"):
            err = str(doc.get("error") or "登录失败")
            raise EditorError(f"管理员登录失败：{err}", EXIT_AUTH)
        user = doc.get("user") if isinstance(doc.get("user"), dict) else {}
        if str(user.get("role") or "") != "admin":
            try:
                self._open("POST", "/auth/api/logout", {})
            except Exception:
                pass
            raise EditorError("需要管理员账号（当前账号角色不是 admin），操作已拒绝。", EXIT_AUTH)
        self.user = user
        return user

    def get(self, path: str) -> dict:
        return self._call("GET", path)

    def post(self, path: str, body: dict | None = None) -> dict:
        return self._call("POST", path, body if body is not None else {})

    # ---- 高层的 Admin API 封装（字段名完全对应 server/admin.py） ----
    def list_slots(self) -> list[dict]:
        doc = self.get("/admin/slots")
        slots = doc.get("slots")
        return slots if isinstance(slots, list) else []

    def list_users(self) -> list[dict]:
        doc = self.get("/admin/users")
        users = doc.get("users")
        return users if isinstance(users, list) else []

    def summary(self) -> dict:
        return self.get("/admin/summary")

    def state(self) -> dict:
        return self.get("/admin/state")

    def save_baseline(self, name: str, note: str = "") -> dict:
        return self.post("/admin/baseline/save", {"name": name, "note": note, "include_db": True})

    def list_baselines(self) -> list[dict]:
        doc = self.get("/admin/baseline/list")
        items = doc.get("items")
        return items if isinstance(items, list) else []

    def restore_baseline(self, snapshot_id: str, include_config: bool = False) -> dict:
        return self.post(
            "/admin/baseline/restore",
            {
                "id": snapshot_id,
                "confirm": True,
                "restore_ops": bool(include_config),
                "restore_db": True,
            },
        )

    def set_currency(self, values: dict) -> dict:
        body = {}
        for field, value in values.items():
            body[CURRENCY_FIELDS[field]["api"]] = int(value)
        return self.post("/admin/set_currency", body)

    def set_level(self, level: int) -> dict:
        return self.post("/admin/set_level", {"level": int(level)})

    def grant_item(self, item_type: int, item_id: int, count: int) -> dict:
        return self.post(
            "/admin/grant_item",
            {"itemType": int(item_type), "itemId": int(item_id), "count": int(count)},
        )

    def unlock_all(self) -> dict:
        return self.post("/admin/unlock_all", {})

    def send_mail(self, payload: dict) -> dict:
        return self.post("/admin/send_mail", payload)

    def switch_slot(self, slot_id: int) -> dict:
        return self.post("/admin/slots/switch", {"id": int(slot_id)})

    def rename_slot(self, slot_id: int, name: str) -> dict:
        return self.post("/admin/slots/rename", {"id": int(slot_id), "slot_name": str(name)})

    def protect_slot(self, slot_id: int, protected: bool) -> dict:
        return self.post("/admin/slots/protect", {"id": int(slot_id), "protected": bool(protected)})


def _online_login(opts: Options, *, resolve_target: bool = True) -> AdminClient:
    """登录管理员；默认同时解析目标玩家（多 auth_user 场景必须带 target_user_id）。"""
    password = _resolve_password(opts)
    client = AdminClient(opts.url, timeout=opts.timeout)
    client.login(opts.username, password)
    if resolve_target:
        target = _resolve_online_target(client, opts)
        client.target = target
        client.target_user_id = int(target["id"])
    return client


def _online_user_view(raw: dict) -> dict:
    """归一化 /admin/users 的一行（仅保留目标解析/展示需要的字段，不包含任何密码/令牌）。"""
    u = raw if isinstance(raw, dict) else {}
    return {
        "id": _int(u.get("id")),
        "username": str(u.get("username") or ""),
        "display_name": str(u.get("display_name") or u.get("username") or ""),
        "role": str(u.get("role") or "player"),
        "account_id": _int(u.get("account_id")),
        "owner_index": _int(u.get("owner_index")),
        "user_id": str(u.get("user_id") or ""),
        "slot_count": _int(u.get("slot_count")),
        "char_count": _int(u.get("char_count")),
        "costume_count": _int(u.get("costume_count")),
        "gold": _int(u.get("gold")),
        "diamonds": _int(u.get("diamonds")),
        "mail_unread": _int(u.get("mail_unread")),
        "pack": _int(u.get("pack")),
    }


def _user_has_valid_save(view: dict) -> bool:
    """判断用户是否绑定有效存档；不信任 API 对“账号缺失”的静默回退（_user_aid 会回退到激活槽位）。"""
    return _int(view.get("account_id")) > 0 and _int(view.get("owner_index")) > 0


def _user_label(view: dict) -> str:
    return (
        f"{view.get('username')}（{view.get('role')}，auth_user_id={view.get('id')}，"
        f"account_id={view.get('account_id')}，owner_index={view.get('owner_index')}）"
    )


def _resolve_online_target(client: AdminClient, opts: Options) -> dict:
    """解析在线操作的目标用户（target_user_id）。

    规则（防止默认误改管理员自己的存档）：
    * 指定 --target-user-id：按 id 匹配 /admin/users，并要求绑定有效存档；
    * 指定 --user：按用户名精确匹配，并要求绑定有效存档；
    * 都未指定：
        - 恰好 1 个非管理员且绑定有效存档的玩家 -> 自动选中该玩家（defaulted=true）；
        - 没有玩家（只有管理员）-> 选中当前登录管理员自己；
        - 多个玩家 -> 拒绝并列出候选，要求显式 --user / --target-user-id（退出码 2）。
    """
    raw_users = client.list_users()
    users = [_online_user_view(u) for u in raw_users if isinstance(u, dict)]
    if not users:
        raise EditorError("服务端 /admin/users 未返回任何 auth 用户，无法确定目标存档。", EXIT_ERROR)
    by_id = {u["id"]: u for u in users if u["id"] > 0}
    admin_view = _online_user_view(client.user) if client.user else {}
    me_id = _int(admin_view.get("id"))
    defaulted = False
    chosen: dict | None = None
    if opts.target_user_id is not None:
        chosen = by_id.get(int(opts.target_user_id))
        if chosen is None:
            available = ", ".join(f"{u['username']}(id={u['id']})" for u in users)
            raise EditorError(
                f"目标用户不存在: auth_user_id={opts.target_user_id}。可用用户: {available}；"
                "可运行 `save_editor.py users` 查看。",
                EXIT_USAGE,
            )
    elif opts.user is not None:
        wanted = str(opts.user).strip()
        matches = [u for u in users if u["username"] == wanted]
        if not matches:
            # 用户名大小写不敏感的唯一匹配（仍拒绝歧义）
            ci = [u for u in users if u["username"].lower() == wanted.lower()]
            matches = ci if len(ci) == 1 else []
        if not matches:
            available = ", ".join(u["username"] for u in users)
            raise EditorError(
                f"目标用户不存在: {wanted!r}。可用用户名: {available}；可运行 `save_editor.py users` 查看。",
                EXIT_USAGE,
            )
        chosen = matches[0]
    else:
        players = [u for u in users if u["role"] != "admin" and _user_has_valid_save(u)]
        if len(players) == 1:
            chosen = players[0]
            defaulted = True
        elif len(players) > 1:
            candidates = "; ".join(_user_label(u) for u in players)
            raise EditorError(
                f"检测到多个玩家账号，无法确定要修改哪一个：{candidates}。请使用 --user <用户名> 或 "
                "--target-user-id <ID> 明确指定目标（默认不会修改管理员自己的存档）；"
                "可先运行 `save_editor.py users` 查看用户与存档绑定。",
                EXIT_USAGE,
            )
        else:
            # 只有管理员（或没有绑定有效存档的玩家）：默认操作管理员自己的存档。
            chosen = by_id.get(me_id) or next(
                (u for u in users if u["role"] == "admin" and _int(u["id"]) == me_id), None
            )
            if chosen is None:
                chosen = next((u for u in users if u["role"] == "admin" and _user_has_valid_save(u)), None)
            if chosen is None:
                raise EditorError(
                    "没有可用的目标用户/存档：未找到非管理员玩家，也未找到当前管理员记录。", EXIT_USAGE
                )
            defaulted = True
    if not _user_has_valid_save(chosen):
        raise EditorError(
            f"目标用户 {chosen['username']}（auth_user_id={chosen['id']}）未绑定有效的游戏存档"
            f"（account_id={chosen.get('account_id')}, owner_index={chosen.get('owner_index')}）。"
            "操作已拒绝，避免 API 回退到其它槽位。",
            EXIT_USAGE,
        )
    result = dict(chosen)
    result["defaulted"] = bool(defaulted)
    return result


def _announce_target(opts: Options, client: AdminClient) -> None:
    target = client.target or {}
    if not target or opts.json:
        return
    auto = "（未指定 --user：自动选择唯一玩家账号；不会默认改管理员自己的存档）" if target.get("defaulted") else ""
    _say(
        opts,
        f"目标用户: {target.get('username')} | auth_user_id={target.get('id')} | role={target.get('role')} | "
        f"account_id={target.get('account_id')} | owner_index={target.get('owner_index')}{auto}",
    )


def _target_payload(client: AdminClient) -> dict | None:
    target = client.target
    return dict(target) if isinstance(target, dict) else None


def _target_desc(client: AdminClient) -> str:
    target = client.target or {}
    return f"目标用户 {target.get('username')}（auth_user_id={target.get('id')}）"


def _online_backup(client: AdminClient, name: str, note: str = "") -> dict:
    """创建 baseline 数据库快照并读回确认；任何一步失败都抛 EXIT_BACKUP。"""
    if client.target:
        note = (note + "；" if note else "") + _target_desc(client)
    doc = client.save_baseline(name, note)
    item = doc.get("item") if isinstance(doc.get("item"), dict) else {}
    snap_id = str(item.get("id") or "")
    if not snap_id:
        raise EditorError("服务端未返回 baseline 备份 ID，已中止写入。", EXIT_BACKUP)
    if not item.get("has_db"):
        raise EditorError(
            f"服务端备份 {snap_id} 未包含数据库（has_db=false），已中止写入。", EXIT_BACKUP
        )
    listed = None
    try:
        items = client.list_baselines()
    except EditorError:
        items = []
    for row in items:
        if isinstance(row, dict) and str(row.get("id") or "") == snap_id:
            listed = row
            break
    if listed is None or not listed.get("has_db"):
        raise EditorError(
            f"备份后读回校验失败：未在 baseline 列表中找到刚创建的备份 {snap_id}，已中止写入。",
            EXIT_BACKUP,
        )
    return {
        "kind": "baseline",
        "id": snap_id,
        "name": str(listed.get("name") or item.get("name") or ""),
        "created_at_text": str(listed.get("created_at_text") or ""),
        "size_bytes": _int(listed.get("size_bytes")),
        "accounts": _int(listed.get("accounts")),
        "has_db": True,
    }


class OnlineData:
    """一次在线读取的原始数据与归一化摘要。"""

    def __init__(self, slots: list[dict], summary_raw: dict, state_raw: dict, active_id: int, summary: dict):
        self.slots = slots
        self.summary_raw = summary_raw
        self.state_raw = state_raw
        self.active_id = active_id
        self.summary = summary


def _find_slot_row(slots: list[dict], slot_id: int) -> dict | None:
    for row in slots:
        if isinstance(row, dict) and _int(row.get("id")) == int(slot_id):
            return row
    return None


def _online_fetch_data(client: AdminClient, *, enforce_slot: int | None = None) -> OnlineData:
    """读取当前激活槽位的完整数据；enforce_slot 用于数据写命令的在线槽位约束。"""
    slots = client.list_slots()
    summary_raw = client.summary()
    state_raw = client.state()
    slot_info = summary_raw.get("slot") if isinstance(summary_raw.get("slot"), dict) else {}
    active_id = _int(slot_info.get("id"))
    if active_id <= 0:
        raise EditorError("服务端未返回当前激活槽位信息。", EXIT_ERROR)
    if enforce_slot is not None and int(enforce_slot) != active_id:
        row = _find_slot_row(slots, int(enforce_slot))
        if row is None:
            raise EditorError(
                f"目标用户 {_user_label(client.target or {})} 下不存在槽位: {enforce_slot}"
                "（或该槽位不属于此用户）。",
                EXIT_USAGE,
            )
        raise EditorError(
            f"在线模式只能修改目标用户的当前激活槽位（目标用户 {_user_label(client.target or {})}；"
            f"当前激活槽位 id={active_id}；请求槽位 id={enforce_slot}）。"
            f"请先执行 `save_editor.py switch {enforce_slot}` 切换槽位，再重新执行本操作；"
            "或停止服务端后使用 --offline。",
            EXIT_UNSUPPORTED,
        )
    row = _find_slot_row(slots, active_id)
    summary = build_online_summary(summary_raw, row, state_raw)
    return OnlineData(slots, summary_raw, state_raw, active_id, summary)


def _online_fetch_slot_summary(client: AdminClient, target_id: int, *,
                               slots: list[dict] | None = None,
                               summary_raw: dict | None = None) -> dict:
    """读取任意槽位摘要：激活槽位返回完整摘要，其余返回 /admin/slots 概要（detail_limited）。"""
    if slots is None:
        slots = client.list_slots()
    if summary_raw is None:
        summary_raw = client.summary()
    active_id = _int((summary_raw.get("slot") or {}).get("id"))
    row = _find_slot_row(slots, target_id)
    if int(target_id) == active_id:
        state_raw = client.state()
        return build_online_summary(summary_raw, row, state_raw)
    if row is None:
        raise EditorError(
            f"目标用户 {_user_label(client.target or {})} 下不存在槽位: {target_id}"
            "（或该槽位不属于此用户）。",
            EXIT_USAGE,
        )
    return build_online_limited_summary(row, active_id)


# ---------------------------------------------------------------------------
# 摘要归一化与展示
# ---------------------------------------------------------------------------
def _normalize_profile(raw: dict | None, *, effective_gold: int | None = None,
                       effective_free: int | None = None) -> dict:
    prof = raw if isinstance(raw, dict) else {}
    out = {
        "gold": _int(prof.get("gold"), 0),
        "free_jewelry": _int(prof.get("free_jewelry"), 0),
        "jewelry": _int(prof.get("jewelry"), 0),
        "catalyst": _int(prof.get("catalyst"), 0),
        "mileage": _int(prof.get("mileage"), 0),
        "exp": _int(prof.get("exp"), 0),
        "level_reward": _int(prof.get("level_reward"), 1) or 1,
        "total_battle_power": _int(prof.get("total_battle_power"), 0),
        "highest_total_battle_power": _int(prof.get("highest_total_battle_power"), 0),
        "master_title_name": str(prof.get("master_title_name") or ""),
    }
    if effective_gold is not None:
        out["gold"] = int(effective_gold)
    if effective_free is not None:
        out["free_jewelry"] = int(effective_free)
    return out


def _slot_identity(raw: dict | None, *, slot_no: int | None = None) -> dict:
    src = raw if isinstance(raw, dict) else {}
    return {
        "id": _int(src.get("id")),
        "slot_no": _int(src.get("slot_no"), slot_no or 0),
        "slot_name": str(src.get("slot_name") or ""),
        "slot_tag": str(src.get("slot_tag") or "main"),
        "is_protected": _flag(src.get("is_protected")),
        "is_active": _flag(src.get("is_active")),
        "owner_index": _int(src.get("owner_index")),
        "user_id": str(src.get("user_id") or ""),
        "last_play_pack": _int(src.get("last_play_pack"), 21),
        "master_title_name": str(src.get("master_title_name") or ""),
    }


def _progress_from_packs(packs: list[dict], tutorials: int, mails: int, missions: int) -> dict:
    unlocked = 0
    completed = 0
    highest = 0
    total_cleared = 0
    for p in packs:
        if not isinstance(p, dict):
            continue
        if p.get("is_buy"):
            unlocked += 1
        if p.get("is_complete"):
            completed += 1
        cq = _int(p.get("clear_quest_count"), 0)
        if cq > highest:
            highest = cq
        total_cleared += cq
    return {
        "packs_total": len(packs),
        "packs_unlocked": unlocked,
        "packs_completed": completed,
        "highest_clear_quest_count": highest,
        "cleared_quest_total": total_cleared,
        "tutorials": int(tutorials),
        "active_mails": int(mails),
        "missions": int(missions),
    }


def build_online_summary(summary_raw: dict, slot_row: dict | None, state_raw: dict) -> dict:
    """把 /admin/summary + /admin/slots + /admin/state 归一化为与离线一致的摘要。"""
    summary_raw = summary_raw if isinstance(summary_raw, dict) else {}
    state_raw = state_raw if isinstance(state_raw, dict) else {}
    slot_row = slot_row if isinstance(slot_row, dict) else {}
    s_slot = summary_raw.get("slot") if isinstance(summary_raw.get("slot"), dict) else {}
    s_user = summary_raw.get("user") if isinstance(summary_raw.get("user"), dict) else {}
    s_counts = summary_raw.get("counts") if isinstance(summary_raw.get("counts"), dict) else {}
    raw_acct = state_raw.get("slot") if isinstance(state_raw.get("slot"), dict) else {}
    prof_raw = state_raw.get("profile") if isinstance(state_raw.get("profile"), dict) else {}

    active_id = _int(s_slot.get("id"))
    account_id = active_id or _int(slot_row.get("id"))
    merged_slot = {}
    for src in (raw_acct, s_slot, slot_row):
        for key, val in src.items():
            if key in _SLOT_FLAG_KEYS and merged_slot.get(key) in (None, "", 0) and val is not None:
                merged_slot[key] = val
    merged_slot["id"] = account_id
    merged_slot["is_active"] = _int(merged_slot.get("id")) == active_id
    merged_slot["slot_name"] = str(s_slot.get("slot_name") or merged_slot.get("slot_name") or "")
    merged_slot["slot_no"] = _int(s_slot.get("slot_no"), _int(merged_slot.get("slot_no")))
    merged_slot["slot_tag"] = str(s_slot.get("slot_tag") or merged_slot.get("slot_tag") or "main")
    merged_slot["is_protected"] = _flag(s_slot.get("is_protected", merged_slot.get("is_protected")))
    merged_slot["master_title_name"] = str(
        s_slot.get("master_title_name") or slot_row.get("master_title_name") or prof_raw.get("master_title_name") or ""
    )
    slot = _slot_identity(merged_slot)

    characters = state_raw.get("characters") if isinstance(state_raw.get("characters"), list) else []
    costumes = state_raw.get("costumes") if isinstance(state_raw.get("costumes"), list) else []
    items = state_raw.get("items") if isinstance(state_raw.get("items"), list) else []
    equips = state_raw.get("equips") if isinstance(state_raw.get("equips"), list) else []
    tutorials = state_raw.get("tutorials") if isinstance(state_raw.get("tutorials"), list) else []
    mails = state_raw.get("mails") if isinstance(state_raw.get("mails"), list) else []
    missions = state_raw.get("missions") if isinstance(state_raw.get("missions"), list) else []
    packs = state_raw.get("packs") if isinstance(state_raw.get("packs"), list) else []

    gold = _int(s_user.get("Gold"), _int(prof_raw.get("gold")))
    free_jewelry = _int(s_user.get("FreeJewelry"), _int(prof_raw.get("free_jewelry")))
    profile = _normalize_profile(prof_raw, effective_gold=gold, effective_free=free_jewelry)
    level = _int(s_user.get("Level"), profile["level_reward"]) or 1

    counts = {
        "characters": len(characters) if state_raw.get("characters") is not None else _int(s_counts.get("characters")),
        "costumes": len(costumes) if state_raw.get("costumes") is not None else _int(s_counts.get("costumes")),
        "items": len(items) if state_raw.get("items") is not None else _int(s_counts.get("items")),
        "equips": len(equips) if state_raw.get("equips") is not None else _int(s_counts.get("equips")),
        "mails": len(mails) if state_raw.get("mails") is not None else _int(s_counts.get("mails")),
        "tutorials": len(tutorials) if state_raw.get("tutorials") is not None else _int(s_counts.get("tutorials")),
        "packs": len(packs),
        "missions": len(missions),
    }
    progress = _progress_from_packs(packs, counts["tutorials"], counts["mails"], counts["missions"])
    user = {
        "OwnerIndex": _int(s_user.get("OwnerIndex"), slot["owner_index"]),
        "UserId": str(s_user.get("UserId") or slot["user_id"]),
        "Level": level,
        "Gold": gold,
        "FreeJewelry": free_jewelry,
        "MasterTitle": str(s_user.get("MasterTitle") or profile["master_title_name"]),
    }
    return {
        "slot": slot,
        "user": user,
        "profile": profile,
        "counts": counts,
        "progress": progress,
        "schema_version": _int(summary_raw.get("schema_version"), 2),
        "state_file": str(summary_raw.get("state_file") or ""),
        "detail_limited": False,
    }


def build_online_limited_summary(slot_row: dict, active_id: int) -> dict:
    """非激活槽位在线仅能从 /admin/slots 读取概要，不能读取完整进度。"""
    row = slot_row if isinstance(slot_row, dict) else {}
    counts_raw = row.get("counts") if isinstance(row.get("counts"), dict) else {}
    slot = _slot_identity(row)
    slot["is_active"] = _int(row.get("id")) == int(active_id)
    gold = _int(counts_raw.get("gold"))
    free_jewelry = _int(counts_raw.get("free_jewelry"))
    return {
        "slot": slot,
        "user": {
            "OwnerIndex": _int(row.get("owner_index")),
            "UserId": str(row.get("user_id") or ""),
            "Level": None,
            "Gold": gold,
            "FreeJewelry": free_jewelry,
            "MasterTitle": str(row.get("master_title_name") or ""),
        },
        "profile": None,
        "counts": {
            "characters": _int(counts_raw.get("characters")),
            "costumes": _int(counts_raw.get("costumes")),
            "items": _int(counts_raw.get("items")),
            "equips": _int(counts_raw.get("equips")),
            "mails": _int(counts_raw.get("mails")),
        },
        "progress": None,
        "schema_version": None,
        "state_file": "",
        "detail_limited": True,
        "note": "在线模式仅当前激活槽位可读取完整摘要；请先 switch 到该槽位，或使用 --offline。",
    }


def _slot_title(slot: dict | None) -> str:
    s = slot if isinstance(slot, dict) else {}
    flags = []
    if s.get("is_active"):
        flags.append("当前激活")
    if s.get("is_protected"):
        flags.append("受保护")
    suffix = f" [{'/'.join(flags)}]" if flags else ""
    return f"#{s.get('slot_no')} {s.get('slot_name') or '(未命名)'} (id={s.get('id')}){suffix}"


def _format_summary(summary: dict) -> list[str]:
    s = summary if isinstance(summary, dict) else {}
    u = s.get("user") if isinstance(s.get("user"), dict) else {}
    p = s.get("profile") if isinstance(s.get("profile"), dict) else {}
    c = s.get("counts") if isinstance(s.get("counts"), dict) else {}
    pr = s.get("progress") if isinstance(s.get("progress"), dict) else {}
    lines = [
        f"槽位: {_slot_title(s.get('slot'))}",
        f"账号: OwnerIndex={u.get('OwnerIndex')} UserId={u.get('UserId')} 等级={u.get('Level') if u.get('Level') is not None else '-'}",
        f"货币: 金币={u.get('Gold')} 免费钻={u.get('FreeJewelry')} 付费钻={p.get('jewelry', '-')} "
        f"天赋药={p.get('catalyst', '-')} 里程={p.get('mileage', '-')}",
        f"内容: 角色={c.get('characters')} 服装={c.get('costumes')} 道具={c.get('items')} "
        f"装备={c.get('equips')} 邮件={c.get('mails')} 教程={c.get('tutorials', '-')}",
    ]
    if pr:
        lines.append(
            f"进度: 卡带 已解锁 {pr.get('packs_unlocked')}/{pr.get('packs_total')} "
            f"已完成 {pr.get('packs_completed')} 最高通关 {pr.get('highest_clear_quest_count')} | "
            f"任务 {c.get('missions', '-')}"
        )
    if u.get("MasterTitle"):
        lines.append(f"称号: {u.get('MasterTitle')}")
    if s.get("state_file"):
        lines.append(f"存档文件: {s.get('state_file')}")
    if s.get("detail_limited"):
        lines.append("说明: " + str(s.get("note") or "仅概要（非当前激活槽位）"))
    return lines


def _print_summary_block(opts: Options, title: str, summary: dict) -> None:
    if opts.json:
        return
    _say(opts, title)
    for line in _format_summary(summary):
        _say(opts, "  " + line)


def _light_entry(summary: dict) -> dict:
    """把完整摘要压成 list 输出用的概要行。"""
    s = summary if isinstance(summary, dict) else {}
    u = s.get("user") if isinstance(s.get("user"), dict) else {}
    c = s.get("counts") if isinstance(s.get("counts"), dict) else {}
    return {
        "slot": s.get("slot"),
        "level": u.get("Level"),
        "gold": u.get("Gold"),
        "free_jewelry": u.get("FreeJewelry"),
        "counts": {
            "characters": c.get("characters"),
            "costumes": c.get("costumes"),
            "items": c.get("items"),
            "equips": c.get("equips"),
            "mails": c.get("mails"),
        },
        "detail_limited": bool(s.get("detail_limited")),
    }


def _print_slot_list(opts: Options, entries: list[dict]) -> None:
    if opts.json:
        return
    if not entries:
        _say(opts, "没有找到任何存档槽位。")
        return
    _say(opts, "存档槽位:")
    for e in entries:
        slot = e.get("slot") or {}
        c = e.get("counts") or {}
        star = "*" if slot.get("is_active") else " "
        lvl = e.get("level") if e.get("level") is not None else "-"
        _say(
            opts,
            f" {star} {_slot_title(slot)} | 等级 {lvl} | 金币 {e.get('gold')} | 免费钻 {e.get('free_jewelry')} | "
            f"角色 {c.get('characters')} 服装 {c.get('costumes')} 道具 {c.get('items')} 装备 {c.get('equips')} 邮件 {c.get('mails')}"
            + ("  [仅概要]" if e.get("detail_limited") else ""),
        )


# ---------------------------------------------------------------------------
# 离线 SQLite 访问层
# ---------------------------------------------------------------------------
def _row_dict(row) -> dict | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _table_counts(conn: sqlite3.Connection) -> dict:
    out = {}
    for name in TABLE_COUNT_NAMES:
        try:
            out[name] = int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
        except sqlite3.Error:
            out[name] = -1
    return out


def _validate_db_connection(conn: sqlite3.Connection, label: str) -> None:
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.DatabaseError as exc:
        raise EditorError(f"{label} 无法读取或已损坏：{exc}", EXIT_SAFETY) from exc
    result = str(row[0]) if row is not None else "unknown"
    if result.lower() != "ok":
        raise EditorError(f"{label} 完整性校验失败（PRAGMA integrity_check={result}）。", EXIT_SAFETY)
    missing = sorted(REQUIRED_TABLES - _table_names(conn))
    if missing:
        raise EditorError(
            f"{label} 缺少核心表：{', '.join(missing)}。它可能不是 BD2 v2 存档库，或版本过旧；"
            "请先启动一次服务端完成迁移。",
            EXIT_SAFETY,
        )


class OfflineDB:
    """离线数据库连接；写模式为 autocommit + 显式 BEGIN IMMEDIATE 事务。"""

    def __init__(self, path: str, *, write: bool = False, busy_timeout: float = 3.0):
        self.path = os.path.abspath(str(path))
        self.write = bool(write)
        self.busy_timeout = float(busy_timeout)
        self.conn: sqlite3.Connection | None = None
        self._in_tx = False

    def __enter__(self) -> "OfflineDB":
        if not os.path.isfile(self.path):
            raise EditorError(
                f"存档数据库不存在：{self.path}。请确认 --db 路径，或先启动一次服务端初始化存档。",
                EXIT_SAFETY,
            )
        try:
            conn = sqlite3.connect(self.path, timeout=self.busy_timeout, isolation_level=None)
        except sqlite3.Error as exc:
            raise EditorError(f"无法打开存档数据库 {self.path}：{exc}", EXIT_SAFETY) from exc
        conn.row_factory = sqlite3.Row
        self.conn = conn
        try:
            conn.execute(f"PRAGMA busy_timeout={max(1, int(self.busy_timeout * 1000))}")
            conn.execute("PRAGMA foreign_keys=ON")
            if not self.write:
                conn.execute("PRAGMA query_only=ON")
            label = "当前存档库" if self.write else "存档数据库"
            _validate_db_connection(conn, label)
        except Exception:
            self.close()
            raise
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False

    def validate(self, label: str = "当前存档库") -> None:
        assert self.conn is not None
        _validate_db_connection(self.conn, label)

    def begin_write(self) -> None:
        assert self.conn is not None
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            self._in_tx = True
        except sqlite3.OperationalError as exc:
            text = str(exc).lower()
            if "locked" in text or "busy" in text:
                raise EditorError(
                    "存档数据库正被其他进程占用/锁定（BEGIN IMMEDIATE 失败）。请确认服务端与游戏已停止、"
                    "没有其它工具在写库，然后重试。",
                    EXIT_SAFETY,
                ) from exc
            raise EditorError(f"无法取得存档写锁：{exc}", EXIT_SAFETY) from exc

    def commit(self) -> None:
        assert self.conn is not None
        self.conn.execute("COMMIT")
        self._in_tx = False

    def rollback(self) -> None:
        if self.conn is None:
            return
        try:
            if self.conn.in_transaction or self._in_tx:
                self.conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        self._in_tx = False

    def close(self) -> None:
        if self.conn is not None:
            try:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            self.conn = None
        self._in_tx = False


def _offline_accounts(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM account ORDER BY id").fetchall()]


def _offline_active_id(conn: sqlite3.Connection, accounts: list[dict] | None = None) -> int:
    accts = accounts if accounts is not None else _offline_accounts(conn)
    ids = [_int(a.get("id")) for a in accts]
    row = conn.execute("SELECT value FROM meta WHERE key='current_account'").fetchone()
    aid = _int(row["value"]) if row is not None else 0
    if aid in ids:
        return aid
    return ids[0] if ids else 0


def _offline_profile(conn: sqlite3.Connection, account_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM account_profile WHERE account_id=?", (int(account_id),)
    ).fetchone()
    if row is None:
        return dict(_PROFILE_DEFAULTS)
    d = dict(row)
    out = {}
    for key, default in _PROFILE_DEFAULTS.items():
        val = d.get(key, default)
        out[key] = str(val or "") if key == "master_title_name" else _int(val, default if isinstance(default, int) else 0)
    return out


def _offline_item_total(conn: sqlite3.Connection, account_id: int, item_type: int, item_id: int = 0) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(count), 0) AS total FROM player_item "
        "WHERE account_id=? AND item_type=? AND item_id=?",
        (int(account_id), int(item_type), int(item_id)),
    ).fetchone()
    return _int(row["total"]) if row is not None else 0


def _offline_summary(conn: sqlite3.Connection, account_id: int, *, db_path: str = "") -> dict:
    aid = int(account_id)
    acct_row = conn.execute("SELECT * FROM account WHERE id=?", (aid,)).fetchone()
    if acct_row is None:
        raise EditorError(f"存档槽位不存在: {aid}", EXIT_USAGE)
    acct = dict(acct_row)
    accounts = _offline_accounts(conn)
    active_id = _offline_active_id(conn, accounts)
    slot_no = 0
    for idx, a in enumerate(accounts, 1):
        if _int(a.get("id")) == aid:
            slot_no = idx
            break
    prof = _offline_profile(conn, aid)
    now_ms = _now_ms()
    gold_eff = max(prof["gold"], _offline_item_total(conn, aid, 4, 0))
    free_eff = max(prof["free_jewelry"], _offline_item_total(conn, aid, 3, 0))
    profile = _normalize_profile(prof, effective_gold=gold_eff, effective_free=free_eff)

    characters = int(conn.execute("SELECT COUNT(*) FROM player_char WHERE account_id=?", (aid,)).fetchone()[0])
    costumes = int(conn.execute("SELECT COUNT(*) FROM player_costume WHERE account_id=?", (aid,)).fetchone()[0])
    items = int(conn.execute("SELECT COUNT(*) FROM player_item WHERE account_id=?", (aid,)).fetchone()[0])
    equips = int(conn.execute("SELECT COUNT(*) FROM player_equip WHERE account_id=?", (aid,)).fetchone()[0])
    tutorials = int(conn.execute("SELECT COUNT(*) FROM account_tutorial WHERE account_id=?", (aid,)).fetchone()[0])
    missions = int(conn.execute("SELECT COUNT(*) FROM player_mission WHERE account_id=?", (aid,)).fetchone()[0])
    mails = int(
        conn.execute(
            "SELECT COUNT(*) FROM player_mail WHERE account_id=? AND is_open=0 "
            "AND (CAST(reward_expire_time AS INTEGER)=0 OR CAST(reward_expire_time AS INTEGER)>?)",
            (aid, now_ms),
        ).fetchone()[0]
    )
    pack_rows = conn.execute(
        "SELECT pack_id, is_buy, is_complete, clear_quest_count FROM pack_state WHERE account_id=?",
        (aid,),
    ).fetchall()
    packs = [
        {
            "is_buy": _flag(r["is_buy"]),
            "is_complete": _flag(r["is_complete"]),
            "clear_quest_count": _int(r["clear_quest_count"]),
        }
        for r in pack_rows
    ]
    progress = _progress_from_packs(packs, tutorials, mails, missions)
    slot = _slot_identity(
        {
            "id": aid,
            "slot_no": slot_no,
            "slot_name": str(acct.get("slot_name") or f"存档 {aid}"),
            "slot_tag": str(acct.get("slot_tag") or "main"),
            "is_protected": _flag(acct.get("is_protected")),
            "is_active": aid == active_id,
            "owner_index": _int(acct.get("owner_index")),
            "user_id": str(acct.get("user_id") or ""),
            "last_play_pack": _int(acct.get("last_play_pack"), 21),
            "master_title_name": profile["master_title_name"],
        }
    )
    level = profile["level_reward"] or 1
    return {
        "slot": slot,
        "user": {
            "OwnerIndex": slot["owner_index"],
            "UserId": slot["user_id"],
            "Level": level,
            "Gold": gold_eff,
            "FreeJewelry": free_eff,
            "MasterTitle": profile["master_title_name"],
        },
        "profile": profile,
        "counts": {
            "characters": characters,
            "costumes": costumes,
            "items": items,
            "equips": equips,
            "mails": mails,
            "tutorials": tutorials,
            "packs": len(packs),
            "missions": missions,
        },
        "progress": progress,
        "schema_version": _int(acct.get("schema_version"), 2),
        "state_file": db_path or "",
        "detail_limited": False,
    }


def _offline_resolve_target(conn: sqlite3.Connection, slot_arg: int | None, *,
                            require_explicit: bool = False) -> tuple[int, dict]:
    """离线解析目标槽位。

    require_explicit=True（所有离线数据写命令）且库中存在多个槽位时，必须显式 --slot：
    离线模式没有 auth_user 上下文，不能安全猜测“激活/管理员”槽位，避免误改 admin 存档。
    只读 show 与单槽位库仍可使用默认。
    """
    accounts = _offline_accounts(conn)
    active_id = _offline_active_id(conn, accounts)
    if not accounts:
        raise EditorError("存档库中没有任何槽位（account 表为空）。", EXIT_USAGE)
    if slot_arg is None and require_explicit and len(accounts) > 1:
        slots_desc = "; ".join(
            f"#{idx} {a.get('slot_name') or '(未命名)'} (id={a.get('id')})"
            for idx, a in enumerate(accounts, 1)
        )
        raise EditorError(
            f"离线存档库中存在多个槽位：{slots_desc}。请使用 --slot <ID> 明确指定目标槽位"
            "（可先运行 `save_editor.py --offline list` 查看）；离线模式没有用户上下文，"
            "为避免误改管理员/其它槽位，不会在多个槽位时自动猜测激活槽位。",
            EXIT_USAGE,
        )
    target = int(slot_arg) if slot_arg is not None else active_id
    if target <= 0 or not any(_int(a.get("id")) == target for a in accounts):
        raise EditorError(f"存档槽位不存在: {target}", EXIT_USAGE)
    return target, {"active_id": active_id, "accounts": accounts}


def _offline_slot_counts(conn: sqlite3.Connection) -> dict:
    return _table_counts(conn)


# ---- 离线备份 ----
def _new_snapshot_id() -> str:
    now = _now_ms()
    return f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(now / 1000.0))}_{now % 1000:03d}_{secrets.token_hex(2)}"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: str, obj: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _make_offline_backup(db_path: str, backup_dir: str, *, name: str, note: str,
                         operation: str, target_desc: str = "",
                         summary: dict | None = None) -> dict:
    """用 SQLite Online Backup API 导出一致快照（合并 WAL），校验并写 manifest。"""
    db_path = os.path.abspath(db_path)
    backup_dir = os.path.abspath(backup_dir)
    if not os.path.isfile(db_path):
        raise EditorError(f"存档数据库不存在，无法备份：{db_path}", EXIT_SAFETY)
    created_ms = _now_ms()
    display_name = str(name or "").strip() or f"离线备份 {time.strftime('%Y-%m-%d %H:%M:%S')}"
    sid = _new_snapshot_id()
    folder = os.path.join(backup_dir, sid)
    dest = os.path.join(folder, "bd2.sqlite3")
    try:
        os.makedirs(folder, exist_ok=False)
    except OSError as exc:
        raise EditorError(f"无法创建离线备份目录 {folder}：{exc}", EXIT_BACKUP) from exc
    src = None
    dst = None
    try:
        src = sqlite3.connect(db_path, timeout=10, isolation_level=None)
        src.execute("PRAGMA busy_timeout=10000")
        dst = sqlite3.connect(dest, timeout=10, isolation_level=None)
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.close()
        dst = None
        for suffix in ("-wal", "-shm"):
            extra = dest + suffix
            if os.path.exists(extra):
                try:
                    os.remove(extra)
                except OSError:
                    pass
        # 快照自身校验（完整性 + 核心表 + 账号数）
        with OfflineDB(dest, write=False) as snap_db:
            assert snap_db.conn is not None
            accounts = int(snap_db.conn.execute("SELECT COUNT(*) FROM account").fetchone()[0])
            schema_version = _int(
                (snap_db.conn.execute("SELECT schema_version FROM account ORDER BY id LIMIT 1").fetchone() or [2])[0],
                2,
            )
        size_bytes = os.path.getsize(dest)
        manifest = {
            "id": sid,
            "kind": "offline_db",
            "name": display_name,
            "note": str(note or "").strip(),
            "created_at": created_ms,
            "created_at_text": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created_ms / 1000.0)),
            "accounts": accounts,
            "schema_version": schema_version,
            "size_bytes": size_bytes,
            "db_file": "bd2.sqlite3",
            "db_bytes": size_bytes,
            "db_sha256": _sha256_file(dest),
            "source_db": db_path,
            "operation": operation,
            "target": target_desc,
            "summary": summary or {},
            "has_db": True,
        }
        _atomic_write_json(os.path.join(folder, "manifest.json"), manifest)
    except EditorError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise EditorError(f"离线备份创建失败：{exc}", EXIT_BACKUP) from exc
    finally:
        for conn in (dst, src):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return {
        "kind": "offline_db",
        "id": sid,
        "name": display_name,
        "note": manifest["note"],
        "path": folder,
        "db_file": dest,
        "created_at_text": manifest["created_at_text"],
        "accounts": accounts,
        "size_bytes": size_bytes,
        "db_sha256": manifest["db_sha256"],
        "has_db": True,
    }


def _read_manifest(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else {}
    except Exception:
        return {}


def _list_offline_backups(opts: Options) -> list[dict]:
    """列出离线快照目录与同库的基线目录（baseline 快照离线也可恢复）。"""
    entries: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for root, default_kind in ((opts.backup_dir, "offline_db"), (opts.baseline_dir, "baseline")):
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            if not _SAFE_NAME_RE.fullmatch(name):
                continue
            target = os.path.join(root, name)
            if not os.path.isdir(target):
                continue
            db_file = os.path.join(target, "bd2.sqlite3")
            if not os.path.isfile(db_file):
                continue
            manifest = _read_manifest(os.path.join(target, "manifest.json"))
            kind = default_kind
            if default_kind == "baseline" and not manifest:
                # 没有 manifest 的 baseline 目录无法确认来源，不列出也不作为恢复源。
                continue
            if (kind, name) in seen:
                continue
            seen.add((kind, name))
            created = _int(manifest.get("created_at"), 0)
            entries.append(
                {
                    "id": name,
                    "kind": kind,
                    "name": str(manifest.get("name") or name),
                    "note": str(manifest.get("note") or ""),
                    "created_at": created,
                    "created_at_text": str(manifest.get("created_at_text") or ""),
                    "accounts": manifest.get("accounts"),
                    "size_bytes": _int(manifest.get("size_bytes"), os.path.getsize(db_file)),
                    "path": target,
                    "has_db": True,
                }
            )
    entries.sort(key=lambda e: (_int(e.get("created_at"), 0), str(e.get("id"))), reverse=True)
    return entries


def _find_offline_snapshot(opts: Options, snapshot_id: str) -> dict:
    sid = str(snapshot_id or "").strip()
    if not sid or sid in (".", "..") or not _SAFE_NAME_RE.fullmatch(sid):
        raise EditorError(f"无效的快照 ID: {snapshot_id!r}（仅允许字母/数字/下划线/点/连字符）。", EXIT_USAGE)
    for root, kind in ((opts.backup_dir, "offline_db"), (opts.baseline_dir, "baseline")):
        root_abs = os.path.abspath(root)
        target = os.path.abspath(os.path.join(root_abs, sid))
        if os.path.dirname(target) != root_abs or not os.path.isdir(target):
            continue
        db_file = os.path.join(target, "bd2.sqlite3")
        if not os.path.isfile(db_file):
            continue
        manifest = _read_manifest(os.path.join(target, "manifest.json"))
        if kind == "baseline" and not manifest:
            continue
        return {"id": sid, "kind": kind, "path": target, "db_file": db_file, "manifest": manifest}
    raise EditorError(
        f"未找到快照: {sid}。已搜索离线备份目录 {opts.backup_dir} 与基线目录 {opts.baseline_dir}；"
        "可先运行 backups 查看可用 ID。",
        EXIT_ERROR,
    )


def _inspect_db_file(path: str, label: str) -> dict:
    """校验快照数据库并返回账号数、核心表计数等（只读）。"""
    try:
        with OfflineDB(path, write=False) as db:
            assert db.conn is not None
            counts = _table_counts(db.conn)
            accounts = counts.get("account", 0)
            sv_row = db.conn.execute(
                "SELECT schema_version FROM account ORDER BY id LIMIT 1"
            ).fetchone()
            schema_version = _int(sv_row[0], 2) if sv_row is not None else 2
    except EditorError as exc:
        raise EditorError(f"{label}校验失败：{exc.message}", EXIT_SAFETY) from exc
    return {"accounts": accounts, "table_counts": counts, "schema_version": schema_version}


def _restore_db_from_snapshot(source_db: str, live_db: str) -> None:
    """用 SQLite Online Backup API 把快照库写回实时库（WAL 安全）。"""
    src = None
    dst = None
    try:
        src = sqlite3.connect(source_db, timeout=10, isolation_level=None)
        dst = sqlite3.connect(live_db, timeout=10, isolation_level=None)
        dst.execute("PRAGMA busy_timeout=10000")
        src.backup(dst)
        try:
            dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
    except Exception as exc:
        raise EditorError(f"数据库还原失败：{exc}", EXIT_ERROR) from exc
    finally:
        for conn in (dst, src):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


# ---- 离线写锁 / 安全闸 ----
def _offline_write_guards(opts: Options) -> list[str]:
    """离线写入前的运行环境闸门；返回提示列表。必须在取得写锁之前调用。"""
    warnings: list[str] = []
    if game_running():
        raise EditorError(
            "检测到游戏客户端（BrownDust II.exe）正在运行。请先关闭游戏客户端，再执行离线写入，"
            "避免客户端/服务端缓存与磁盘存档不一致。",
            EXIT_SAFETY,
        )
    if not opts.explicit_db and _admin_port_reachable(opts.url):
        raise EditorError(
            f"检测到本机服务端仍在运行（{opts.url} 可访问）。离线写入已中止：请先通过 BD2Launcher.exe "
            "或 server\\server_ctrl.ps1 -Action stop 停止服务端，或改用 --online。",
            EXIT_SAFETY,
        )
    if opts.explicit_db:
        warnings.append("使用显式 --db：跳过 Admin 端口探测，请自行确认该数据库未被运行中的服务端使用。")
    return warnings


def _offline_guard_payload(opts: Options, *, need_lock_probe: bool = False) -> list[str]:
    """只做“服务端/游戏是否在运行”的环境检查（不打开数据库）；用于 restore 早期阶段。"""
    warnings: list[str] = []
    if game_running():
        raise EditorError(
            "检测到游戏客户端（BrownDust II.exe）正在运行。请先关闭游戏客户端，再执行离线操作。",
            EXIT_SAFETY,
        )
    if not opts.explicit_db and _admin_port_reachable(opts.url):
        raise EditorError(
            f"检测到本机服务端仍在运行（{opts.url} 可访问）。离线还原已中止：请先停止服务端，"
            "或改用在线模式 restore。",
            EXIT_SAFETY,
        )
    if opts.explicit_db:
        warnings.append("使用显式 --db：跳过 Admin 端口探测，请自行确认该数据库未被运行中的服务端使用。")
    return warnings


def _probe_write_lock(db_path: str, busy_timeout: float = 1.0) -> None:
    """短事务探测数据库是否可取得写锁；失败即视为被占用。"""
    conn = None
    try:
        conn = sqlite3.connect(db_path, timeout=busy_timeout, isolation_level=None)
        conn.execute(f"PRAGMA busy_timeout={max(1, int(busy_timeout * 1000))}")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
    except sqlite3.OperationalError as exc:
        text = str(exc).lower()
        if "locked" in text or "busy" in text:
            raise EditorError(
                "存档数据库正被其他进程占用/锁定（写锁探测失败）。请确认服务端与游戏已停止、"
                "没有其它工具在写库，然后重试。",
                EXIT_SAFETY,
            ) from exc
        raise EditorError(f"写锁探测失败：{exc}", EXIT_SAFETY) from exc
    except sqlite3.Error as exc:
        raise EditorError(f"写锁探测失败：{exc}", EXIT_SAFETY) from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


# ---- 离线写操作原语（调用方负责事务/备份） ----
def _offline_next_inven(conn: sqlite3.Connection, account_id: int) -> int:
    row = conn.execute("SELECT next_inven_index FROM account WHERE id=?", (int(account_id),)).fetchone()
    raw = _int(row["next_inven_index"], 0) if row is not None else 0
    n = raw if raw > 0 else DEFAULT_NEXT_INVEN_INDEX
    conn.execute("UPDATE account SET next_inven_index=? WHERE id=?", (n + 1, int(account_id)))
    return n


def _offline_require_profile(conn: sqlite3.Connection, account_id: int) -> dict:
    row = conn.execute("SELECT * FROM account_profile WHERE account_id=?", (int(account_id),)).fetchone()
    if row is None:
        raise EditorError(
            f"account_profile 记录缺失（account_id={account_id}）；为安全起见拒绝离线写入，"
            "请先启动一次服务端补齐该槽位资料。",
            EXIT_SAFETY,
        )
    return dict(row)


def _offline_set_currency(conn: sqlite3.Connection, account_id: int, values: dict) -> None:
    aid = int(account_id)
    _offline_require_profile(conn, aid)
    ts = _now_ms()
    if values:
        sets = ", ".join(f"{CURRENCY_FIELDS[f]['profile']}=?" for f in values)
        params = [int(v) for v in values.values()] + [ts, aid]
        conn.execute(f"UPDATE account_profile SET {sets}, updated_at=? WHERE account_id=?", params)
    for field, val in values.items():
        itype = CURRENCY_FIELDS[field]["item_type"]
        if itype is None:
            continue
        rows = conn.execute(
            "SELECT id, inven_index FROM player_item WHERE account_id=? AND item_type=? AND item_id=0 ORDER BY id",
            (aid, itype),
        ).fetchall()
        if rows:
            conn.execute(
                "UPDATE player_item SET count=?, updated_at=? WHERE id=?",
                (int(val), ts, int(rows[0]["id"])),
            )
            for extra in rows[1:]:
                conn.execute(
                    "UPDATE player_item SET count=0, updated_at=? WHERE id=?",
                    (ts, int(extra["id"])),
                )
        else:
            inven = _offline_next_inven(conn, aid)
            conn.execute(
                "INSERT INTO player_item(account_id, inven_index, item_type, item_id, count, updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (aid, inven, itype, 0, int(val), ts),
            )


def _offline_set_level(conn: sqlite3.Connection, account_id: int, level: int) -> None:
    aid = int(account_id)
    _offline_require_profile(conn, aid)
    conn.execute(
        "UPDATE account_profile SET exp=?, level_reward=?, updated_at=? WHERE account_id=?",
        (int(level) * 1000, int(level), _now_ms(), aid),
    )


def _offline_grant_item(conn: sqlite3.Connection, account_id: int, itype: int, iid: int,
                        count: int, *, before_gold: int, before_free: int) -> dict:
    """离线安全发放：货币类型与普通堆叠类型；返回结构与在线 grant_item_admin 对齐。"""
    aid = int(account_id)
    _offline_require_profile(conn, aid)
    ts = _now_ms()
    if itype in (3, 4):
        field = "free_jewelry" if itype == 3 else "gold"
        before_eff = int(before_free if itype == 3 else before_gold)
        new_total = before_eff + int(count)
        conn.execute(
            f"UPDATE account_profile SET {field}=?, updated_at=? WHERE account_id=?",
            (new_total, ts, aid),
        )
        rows = conn.execute(
            "SELECT id, inven_index FROM player_item WHERE account_id=? AND item_type=? AND item_id=0 ORDER BY id",
            (aid, itype),
        ).fetchall()
        if rows:
            conn.execute(
                "UPDATE player_item SET count=?, updated_at=? WHERE id=?",
                (new_total, ts, int(rows[0]["id"])),
            )
            inven = _int(rows[0]["inven_index"])
            for extra in rows[1:]:
                conn.execute(
                    "UPDATE player_item SET count=0, updated_at=? WHERE id=?",
                    (ts, int(extra["id"])),
                )
        else:
            inven = _offline_next_inven(conn, aid)
            conn.execute(
                "INSERT INTO player_item(account_id, inven_index, item_type, item_id, count, updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (aid, inven, itype, 0, new_total, ts),
            )
        return {"ok": True, "InvenIndex": inven, "Count": new_total}
    if itype in (2, 12, 20):
        field = {2: "jewelry", 12: "catalyst", 20: "mileage"}[itype]
        prof = _offline_require_profile(conn, aid)
        new_total = _int(prof.get(field), 0) + int(count)
        conn.execute(
            f"UPDATE account_profile SET {field}=?, updated_at=? WHERE account_id=?",
            (new_total, ts, aid),
        )
        return {"ok": True, "InvenIndex": 0, "Count": new_total}
    if itype not in OFFLINE_STACK_TYPES:
        raise EditorError(
            f"离线模式不支持发放该道具类型（itemType={itype}）。", EXIT_UNSUPPORTED
        )
    rows = conn.execute(
        "SELECT id, inven_index, count FROM player_item WHERE account_id=? AND item_type=? AND item_id=? ORDER BY id",
        (aid, itype, iid),
    ).fetchall()
    before_total = sum(_int(r["count"]) for r in rows)
    new_total = before_total + int(count)
    if rows:
        conn.execute(
            "UPDATE player_item SET count=?, updated_at=? WHERE id=?",
            (new_total, ts, int(rows[0]["id"])),
        )
        inven = _int(rows[0]["inven_index"])
    else:
        inven = _offline_next_inven(conn, aid)
        conn.execute(
            "INSERT INTO player_item(account_id, inven_index, item_type, item_id, count, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (aid, inven, itype, iid, new_total, ts),
        )
    return {"ok": True, "InvenIndex": inven, "Count": new_total}


def _load_pack_table_ids(pack_table_path: str) -> set[int]:
    path = os.path.abspath(str(pack_table_path))
    if not os.path.isfile(path):
        raise EditorError(
            f"找不到卡带表 PackTable.jsonl：{path}。离线 unlock-all 需要与在线一致的卡带清单；"
            "请确认 analysis/export/common/PackTable.jsonl 存在，或用 --pack-table / 环境变量 "
            "BD2_EXPORT_DIR 指定导出目录。",
            EXIT_SAFETY,
        )
    visible: set[int] = set()
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if not isinstance(row, dict):
                    continue
                pid = _int(row.get("Id"))
                if pid <= 0:
                    continue
                if bool(row.get("PackHide")):
                    continue
                if pid < 10000:
                    visible.add(pid)
    except EditorError:
        raise
    except Exception as exc:
        raise EditorError(f"读取卡带表 {path} 失败：{exc}", EXIT_SAFETY) from exc
    if not visible:
        raise EditorError(f"卡带表 {path} 中没有任何可解锁卡带（0<Id<10000 且未隐藏）。", EXIT_SAFETY)
    return visible


def _offline_unlock_all(conn: sqlite3.Connection, account_id: int, visible_ids: set[int]) -> dict:
    aid = int(account_id)
    existing = {
        _int(r["pack_id"])
        for r in conn.execute("SELECT pack_id FROM pack_state WHERE account_id=?", (aid,)).fetchall()
    }
    targets = sorted(existing | set(visible_ids))
    ts = _now_ms()
    for pid in targets:
        conn.execute(
            "INSERT INTO pack_state(account_id, pack_id, is_buy, clear_quest_count, updated_at) "
            "VALUES(?,?,1,?,?) "
            "ON CONFLICT(account_id, pack_id) DO UPDATE SET "
            "is_buy=1, clear_quest_count=excluded.clear_quest_count, updated_at=excluded.updated_at",
            (aid, int(pid), UNLOCK_COUNT, ts),
        )
    return {"ok": True, "packs": len(targets), "new_packs": sorted(set(targets) - existing)}


# ---------------------------------------------------------------------------
# 命令公共准备
# ---------------------------------------------------------------------------
def _no_slot_option(opts: Options, command: str) -> None:
    if opts.slot is not None:
        raise EditorError(f"{command} 不支持 --slot（请使用位置参数或按说明省略）。", EXIT_USAGE)


def _no_target_option(opts: Options, command: str) -> None:
    if opts.user is not None or opts.target_user_id is not None:
        raise EditorError(
            f"{command} 不支持 --user / --target-user-id：baseline 快照与还原是服务端级操作"
            "（覆盖全部用户与槽位），不存在单一目标用户。",
            EXIT_USAGE,
        )


def _require_slot_int(value, name: str = "槽位 ID") -> int:
    if value is None:
        raise EditorError(f"缺少{name}。", EXIT_USAGE)
    if isinstance(value, int) and value > 0:
        return value
    raise EditorError(f"{name} 必须是正整数：{value!r}", EXIT_USAGE)


def _print_plan_changes(opts: Options, before: dict, after_values: dict, changes: dict) -> None:
    if opts.json:
        return
    _print_summary_block(opts, "变更前摘要:", before)
    _say(opts, "计划: " + ", ".join(f"{CURRENCY_FIELDS[k]['label']} {v['from']} -> {v['to']}" for k, v in changes.items()))


def _finish_payload(*, command: str, mode: str, slot: dict | None, before, after, backup,
                    checks: list[dict], result=None, warnings: list[str] | None = None,
                    dry_run: bool = False, plan: dict | None = None, **extra) -> dict:
    payload = {
        "ok": True,
        "command": command,
        "mode": mode,
        "dry_run": bool(dry_run),
        "slot": slot,
        "before": before,
        "after": after,
        "backup": backup,
        "verification": {"ok": True, "checks": checks},
        "warnings": list(warnings or []),
    }
    if result is not None:
        payload["result"] = result
    if plan is not None:
        payload["plan"] = plan
    payload.update({k: v for k, v in extra.items() if v is not None})
    return payload


def _print_success_footer(opts: Options, backup: dict | None, checks: list[dict], after: dict | None) -> None:
    if opts.json:
        return
    if after is not None:
        _print_summary_block(opts, "变更后摘要:", after)
    if backup:
        kind = "服务端 baseline 快照" if backup.get("kind") == "baseline" else "离线数据库快照"
        _say(opts, f"已创建{kind}: {backup.get('id')}（可用于 restore {backup.get('id')}）")
    if checks:
        _say(opts, "读回验证: 通过 - " + "; ".join(c.get("name", "") for c in checks))


# ===========================================================================
# list / show
# ===========================================================================
def cmd_list(opts: Options, args: argparse.Namespace) -> int:
    if opts.slot is not None:
        raise EditorError("list 不支持 --slot；查看指定槽位请使用 show --slot <ID>。", EXIT_USAGE)
    if opts.dry_run:
        raise EditorError("list 是只读命令，不需要 --dry-run。", EXIT_USAGE)
    if opts.mode == "offline":
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            accounts = _offline_accounts(db.conn)
            active_id = _offline_active_id(db.conn, accounts)
            entries = [
                _light_entry(_offline_summary(db.conn, _int(a["id"]), db_path=opts.db_path))
                for a in accounts
            ]
        _print_slot_list(opts, entries)
        if not opts.json:
            _say(opts, f"当前激活槽位 ID: {active_id}（离线模式；数据库: {opts.db_path}）")
        return _emit(
            opts,
            {
                "ok": True,
                "command": "list",
                "mode": "offline",
                "active_slot_id": active_id,
                "slots": entries,
                "state_file": opts.db_path,
            },
        )

    client = _online_login(opts)
    _announce_target(opts, client)
    slots = client.list_slots()
    summary_raw = client.summary()
    active_id = _int((summary_raw.get("slot") or {}).get("id"))
    level_by_id: dict[int, int] = {}
    gold_by_id: dict[int, int] = {}
    free_by_id: dict[int, int] = {}
    if active_id:
        s_user = summary_raw.get("user") or {}
        level_by_id[active_id] = _int(s_user.get("Level"), 1)
        gold_by_id[active_id] = _int(s_user.get("Gold"))
        free_by_id[active_id] = _int(s_user.get("FreeJewelry"))
    entries = []
    active_row = None
    for row in slots:
        if not isinstance(row, dict):
            continue
        rid = _int(row.get("id"))
        counts_raw = row.get("counts") if isinstance(row.get("counts"), dict) else {}
        slot = _slot_identity(row)
        slot["is_active"] = rid == active_id
        entry = {
            "slot": slot,
            "level": level_by_id.get(rid),
            "gold": gold_by_id.get(rid, _int(counts_raw.get("gold"))),
            "free_jewelry": free_by_id.get(rid, _int(counts_raw.get("free_jewelry"))),
            "counts": {
                "characters": _int(counts_raw.get("characters")),
                "costumes": _int(counts_raw.get("costumes")),
                "items": _int(counts_raw.get("items")),
                "equips": _int(counts_raw.get("equips")),
                "mails": _int(counts_raw.get("mails")),
            },
            "detail_limited": rid != active_id,
        }
        entries.append(entry)
        if rid == active_id:
            active_row = entry
    if active_id and active_row is None:
        # 极端不一致时的兜底：至少让当前激活槽位出现在列表里。
        s_slot = summary_raw.get("slot") or {}
        s_user = summary_raw.get("user") or {}
        s_counts = summary_raw.get("counts") or {}
        slot = _slot_identity(s_slot)
        slot["is_active"] = True
        entry = {
            "slot": slot,
            "level": _int(s_user.get("Level"), 1),
            "gold": _int(s_user.get("Gold")),
            "free_jewelry": _int(s_user.get("FreeJewelry")),
            "counts": {k: _int(s_counts.get(k)) for k in ("characters", "costumes", "items", "equips", "mails")},
            "detail_limited": False,
        }
        entries.insert(0, entry)
    _print_slot_list(opts, entries)
    if not opts.json:
        _say(opts, f"当前激活槽位 ID: {active_id}（在线模式；非激活槽位仅显示概要）")
    return _emit(
        opts,
        {
            "ok": True,
            "command": "list",
            "mode": "online",
            "active_slot_id": active_id,
            "slots": entries,
            "target_user": _target_payload(client),
        },
    )


def cmd_show(opts: Options, args: argparse.Namespace) -> int:
    if opts.dry_run:
        raise EditorError("show 是只读命令，不需要 --dry-run。", EXIT_USAGE)
    positional = getattr(args, "slot_id", None)
    if positional is not None and opts.slot is not None and int(positional) != int(opts.slot):
        raise EditorError("位置参数槽位 ID 与 --slot 不一致。", EXIT_USAGE)
    target = positional if positional is not None else opts.slot

    if opts.mode == "offline":
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            aid, _meta = _offline_resolve_target(db.conn, target)
            summary = _offline_summary(db.conn, aid, db_path=opts.db_path)
        _print_summary_block(opts, "存档摘要:", summary)
        return _emit(
            opts,
            {
                "ok": True,
                "command": "show",
                "mode": "offline",
                "slot": summary["slot"],
                "summary": summary,
                "detail_limited": False,
            },
        )

    client = _online_login(opts)
    _announce_target(opts, client)
    summary_raw = client.summary()
    active_id = _int((summary_raw.get("slot") or {}).get("id"))
    target_id = int(target) if target is not None else active_id
    summary = _online_fetch_slot_summary(client, target_id, summary_raw=summary_raw)
    _print_summary_block(opts, "存档摘要:", summary)
    return _emit(
        opts,
        {
            "ok": True,
            "command": "show",
            "mode": "online",
            "slot": summary["slot"],
            "summary": summary,
            "detail_limited": bool(summary.get("detail_limited")),
            "target_user": _target_payload(client),
        },
    )


# ===========================================================================
# backup / backups / restore
# ===========================================================================
def cmd_backup(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "backup")
    _no_target_option(opts, "backup")
    name = str(getattr(args, "name", "") or "").strip()
    note = str(getattr(args, "note", "") or "").strip()

    if opts.mode == "offline":
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            accounts = _offline_accounts(db.conn)
            active_id = _offline_active_id(db.conn, accounts)
            before = _offline_summary(db.conn, active_id, db_path=opts.db_path) if accounts else None
        display = name or f"离线备份 {time.strftime('%Y-%m-%d %H:%M:%S')}"
        plan = {"kind": "offline_db", "name": display, "note": note,
                "source_db": opts.db_path, "backup_dir": opts.backup_dir,
                "include_db": True, "slot": before["slot"] if before else None}
        if opts.dry_run:
            _say(opts, "（演练模式）将创建离线 SQLite 快照（Online Backup API，合并 WAL），不实际写入。")
            _say(opts, f"目标数据库: {opts.db_path}")
            _say(opts, f"备份目录: {opts.backup_dir}")
            return _emit(opts, {"ok": True, "command": "backup", "mode": "offline",
                                "dry_run": True, "plan": plan, "before": before})
        if before is not None:
            _print_summary_block(opts, "当前存档摘要:", before)
        info = _make_offline_backup(
            opts.db_path, opts.backup_dir,
            name=display, note=note, operation="backup",
            target_desc=_slot_title(before["slot"]) if before else "",
            summary={"active_slot": before["slot"]} if before else {},
        )
        backups = _list_offline_backups(opts)
        found = next((b for b in backups if b["kind"] == "offline_db" and b["id"] == info["id"]), None)
        if found is None:
            raise EditorError(
                f"备份 {info['id']} 创建后未在 backups 列表中读回确认，请检查目录 {info['path']}。",
                EXIT_BACKUP,
            )
        _say(opts, f"已创建离线备份: {info['id']}")
        _say(opts, f"  路径: {info['path']}")
        _say(opts, f"  大小: {info['size_bytes']} 字节 | 账号数: {info['accounts']} | SHA256: {info['db_sha256']}")
        _say(opts, "  快照完整性校验: 通过（PRAGMA integrity_check=ok，核心表齐全）")
        return _emit(
            opts,
            {
                "ok": True,
                "command": "backup",
                "mode": "offline",
                "dry_run": False,
                "backup": info,
                "verification": {"ok": True, "checks": [
                    {"name": "离线快照完整性校验", "ok": True, "detail": "integrity_check=ok"},
                    {"name": "备份列表读回确认", "ok": True, "detail": info["id"]},
                ]},
            },
        )

    display = name or f"存档修改器手动备份 {time.strftime('%Y-%m-%d %H:%M:%S')}"
    plan = {"kind": "baseline", "name": display, "note": note, "include_db": True}
    if opts.dry_run:
        _say(opts, "（演练模式）将创建服务端 baseline 快照（含数据库），不实际写入。")
        _say(opts, f"服务端: {opts.url}")
        return _emit(opts, {"ok": True, "command": "backup", "mode": "online",
                            "dry_run": True, "plan": plan})
    client = _online_login(opts, resolve_target=False)
    info = _online_backup(client, display, note)
    _say(opts, f"已创建服务端 baseline 快照: {info['id']}")
    _say(opts, f"  名称: {info['name']} | 时间: {info['created_at_text']} | 账号数: {info['accounts']} | 大小: {info['size_bytes']} 字节")
    _say(opts, "  读回确认: 通过（baseline 列表中存在该 ID 且 has_db=true）")
    return _emit(
        opts,
        {
            "ok": True,
            "command": "backup",
            "mode": "online",
            "dry_run": False,
            "backup": info,
            "verification": {"ok": True, "checks": [
                {"name": "服务端返回数据库快照", "ok": True, "detail": info["id"]},
                {"name": "baseline 列表读回确认", "ok": True, "detail": info["id"]},
            ]},
        },
    )


def cmd_backups(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "backups")
    _no_target_option(opts, "backups")
    if opts.mode == "offline":
        entries = _list_offline_backups(opts)
        if not opts.json:
            _say(opts, f"离线备份目录: {opts.backup_dir}")
            _say(opts, f"基线快照目录: {opts.baseline_dir}")
            if not entries:
                _say(opts, "没有可恢复的快照。可先运行 backup 创建。")
            for e in entries:
                tag = "离线" if e["kind"] == "offline_db" else "基线"
                _say(opts, f"  [{tag}] {e['id']} | {e['name']} | {e['created_at_text']} | 账号数 {e['accounts']} | {e['size_bytes']} 字节")
        return _emit(opts, {"ok": True, "command": "backups", "mode": "offline",
                            "backups": entries, "backup_dir": opts.backup_dir,
                            "baseline_dir": opts.baseline_dir})
    client = _online_login(opts, resolve_target=False)
    items = client.list_baselines()
    entries = []
    for it in items:
        if not isinstance(it, dict):
            continue
        entries.append(
            {
                "id": str(it.get("id") or ""),
                "kind": "baseline",
                "name": str(it.get("name") or ""),
                "note": str(it.get("note") or ""),
                "created_at": _int(it.get("created_at")),
                "created_at_text": str(it.get("created_at_text") or ""),
                "accounts": it.get("accounts"),
                "users": it.get("users"),
                "size_bytes": _int(it.get("size_bytes")),
                "has_db": _flag(it.get("has_db")),
                "is_auto": _flag(it.get("is_auto")),
            }
        )
    if not opts.json:
        _say(opts, "服务端 baseline 快照:")
        if not entries:
            _say(opts, "  （暂无）")
        for e in entries:
            _say(opts, f"  {e['id']} | {e['name']} | {e['created_at_text']} | 账号数 {e['accounts']} | "
                       f"has_db={e['has_db']}" + (" | 自动备份" if e["is_auto"] else ""))
    return _emit(opts, {"ok": True, "command": "backups", "mode": "online", "backups": entries})


def cmd_restore(opts: Options, args: argparse.Namespace) -> int:
    if opts.mode == "offline":
        return _restore_offline(opts, args)
    return _restore_online(opts, args)


def _restore_offline(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "restore")
    if bool(getattr(args, "include_config", False)):
        raise EditorError(
            "离线 restore 只恢复数据库，不支持 --include-config（live_ops.json / server.json 请用在线 "
            "baseline restore 或手动管理）。",
            EXIT_UNSUPPORTED,
        )
    snapshot = _find_offline_snapshot(opts, args.snapshot_id)
    src_inspect = _inspect_db_file(snapshot["db_file"], f"快照 {snapshot['id']} ")
    manifest = snapshot.get("manifest") or {}
    src_counts = src_inspect["table_counts"]
    live_exists = os.path.isfile(opts.db_path)
    warnings: list[str] = []
    before = None
    if live_exists:
        try:
            with OfflineDB(opts.db_path, write=False) as db:
                assert db.conn is not None
                before_meta = _offline_active_id(db.conn)
                if before_meta:
                    before = _offline_summary(db.conn, before_meta, db_path=opts.db_path)
        except EditorError as exc:
            raise EditorError(
                f"当前存档库无法通过校验，拒绝在未备份的情况下覆盖：{exc.message}。"
                "如当前库已损坏，请先手动将其移走备份，再执行离线恢复（本工具不会删除损坏库）。",
                EXIT_SAFETY,
            ) from exc
    target_slot = before["slot"] if before else None
    plan = {
        "snapshot_id": snapshot["id"],
        "snapshot_kind": snapshot["kind"],
        "snapshot_path": snapshot["path"],
        "snapshot_accounts": src_inspect["accounts"],
        "include_config": False,
        "safety_backup": "将先自动备份当前数据库" if live_exists else "当前数据库不存在，无安全备份",
        "target_slot": target_slot,
    }
    if not opts.json:
        _say(opts, f"即将用快照还原整个存档数据库: [{snapshot['kind']}] {snapshot['id']}")
        _say(opts, f"  快照来源: {snapshot['path']}")
        _say(opts, f"  快照账号数: {src_inspect['accounts']} | 快照文件校验: 通过")
        _say(opts, "  注意: 将覆盖当前数据库中的全部槽位；还原前会自动创建当前存档的安全备份。")
        if before:
            _print_summary_block(opts, "还原前当前激活槽位摘要:", before)
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行还原、未创建安全备份。")
        return _emit(opts, {"ok": True, "command": "restore", "mode": "offline",
                            "dry_run": True, "plan": plan, "before": before,
                            "snapshot": {"id": snapshot["id"], "kind": snapshot["kind"],
                                         "path": snapshot["path"]}})
    if not _confirm(opts, f"将通过离线 SQLite Backup API 用快照 {snapshot['id']} 覆盖当前数据库 {opts.db_path}。"):
        raise EditorError("已取消还原，未做任何修改。", EXIT_CONFIRM)

    guard_warnings = _offline_guard_payload(opts)
    warnings.extend(guard_warnings)
    if live_exists:
        _probe_write_lock(opts.db_path, busy_timeout=1.0)
    backup = None
    if live_exists:
        backup = _make_offline_backup(
            opts.db_path, opts.backup_dir,
            name=f"还原前自动备份 ({snapshot['id']})",
            note=f"离线还原快照 {snapshot['id']} 前自动留存",
            operation="restore",
            target_desc=_slot_title(target_slot) if target_slot else "",
            summary={"active_slot": target_slot} if target_slot else {},
        )
    try:
        _restore_db_from_snapshot(snapshot["db_file"], opts.db_path)
        after_inspect = _inspect_db_file(opts.db_path, "还原后的数据库")
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            accounts = _offline_accounts(db.conn)
            if not accounts:
                raise EditorError("还原后的数据库没有任何账号。", EXIT_VERIFY)
            active_id = _offline_active_id(db.conn, accounts)
            after = _offline_summary(db.conn, active_id, db_path=opts.db_path)
        checks: list[dict] = []
        _check(checks, "快照来源校验", src_inspect["accounts"] >= 0, "快照 integrity_check=ok")
        _check(checks, "还原后数据库完整性", True, "integrity_check=ok，核心表齐全")
        _check(checks, "账号数一致", after_inspect["accounts"] == src_counts["account"],
               f"期望 {src_counts['account']}，实际 {after_inspect['accounts']}")
        _check(checks, "核心表行数一致", after_inspect["table_counts"] == src_counts,
               "account/account_profile/player_item 等 12 张核心表计数与快照一致")
        _check(checks, "还原后摘要可读", after["slot"]["id"] == active_id,
               f"当前激活槽位 #{after['slot']['slot_no']} (id={active_id})")
    except EditorError as exc:
        # 还原本身或还原后的校验失败：若存在还原前安全备份，自动回滚，避免留下半还原状态。
        rolled_back = False
        if backup is not None:
            try:
                _restore_db_from_snapshot(backup["db_file"], opts.db_path)
                rolled_back = True
            except Exception:
                rolled_back = False
        details = dict(exc.details or {})
        details["auto_rolled_back"] = rolled_back
        exc.details = details
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    if manifest and _int(manifest.get("accounts"), -1) not in (-1, src_inspect["accounts"]):
        _warn(opts, warnings, f"快照 manifest.accounts={manifest.get('accounts')} 与数据库实际账号数 "
                              f"{src_inspect['accounts']} 不一致（以数据库实际为准）。")
    payload = _finish_payload(
        command="restore", mode="offline", slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result={
            "snapshot": {"id": snapshot["id"], "kind": snapshot["kind"], "path": snapshot["path"],
                         "accounts": src_inspect["accounts"], "table_counts": src_counts},
        },
    )
    return _emit(opts, payload)


def _restore_online(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "restore")
    _no_target_option(opts, "restore")
    include_config = bool(getattr(args, "include_config", False))
    client = _online_login(opts, resolve_target=False)
    baseline_items = client.list_baselines()
    snap = next((b for b in baseline_items if str(b.get("id") or "") == str(args.snapshot_id)), None)
    if snap is None:
        raise EditorError(
            f"服务端未找到 baseline 快照: {args.snapshot_id}；请先运行 backups 查看可用 ID。", EXIT_ERROR
        )
    if not snap.get("has_db"):
        raise EditorError(f"快照 {args.snapshot_id} 不包含数据库（has_db=false），无法还原存档。", EXIT_ERROR)
    before_data = _online_fetch_data(client)
    before = before_data.summary
    plan = {
        "snapshot_id": str(snap.get("id")),
        "snapshot_name": str(snap.get("name") or ""),
        "snapshot_accounts": snap.get("accounts"),
        "include_config": include_config,
        "safety_backup": "服务端 restore_baseline 会自动创建 safety backup",
        "current_active_slot": before["slot"],
    }
    if not opts.json:
        _say(opts, f"即将用服务端 baseline 快照还原整个数据库: {snap.get('id')}（{snap.get('name')}）")
        _say(opts, f"  快照时间: {snap.get('created_at_text')} | 账号数: {snap.get('accounts')} | 包含数据库: 是")
        _say(opts, "  注意: 将还原整个服务端数据库（所有槽位）；服务端会自动创建还原前 safety backup。")
        if include_config:
            _say(opts, "  另: --include-config 将同时还原 live_ops.json / server.json（请确认旧配置仍适用）。")
        _print_summary_block(opts, "还原前当前激活槽位摘要:", before)
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行还原、未创建服务端 safety backup。")
        return _emit(opts, {"ok": True, "command": "restore", "mode": "online",
                            "dry_run": True, "plan": plan, "before": before})
    if not _confirm(opts, f"将调用 /admin/baseline/restore 用快照 {snap.get('id')} 覆盖数据库"
                           + ("与运营/服务端配置。" if include_config else "。")):
        raise EditorError("已取消还原，未做任何修改。", EXIT_CONFIRM)

    backup = None
    warnings: list[str] = []
    try:
        resp = client.restore_baseline(str(snap.get("id")), include_config=include_config)
        auto_id = str(resp.get("auto_backup_id") or "")
        if not auto_id:
            raise EditorError("服务端未返回 auto_backup_id（还原前安全备份），无法确认安全备份存在。",
                              EXIT_VERIFY)
        # 读回安全备份并重新读取当前状态（会话通常被服务端保留）。
        try:
            after_items = client.list_baselines()
        except EditorError as exc:
            raise EditorError(
                f"还原请求已提交，但读取快照列表失败：{exc.message}。请重新登录后运行 backups 确认；"
                f"服务端返回的还原前安全备份 ID: {auto_id}",
                EXIT_VERIFY,
            ) from exc
        safety = next((b for b in after_items if str(b.get("id") or "") == auto_id), None)
        if safety is None or not safety.get("has_db"):
            raise EditorError(
                f"还原后未在 baseline 列表中找到安全备份 {auto_id}，无法确认可回滚性。",
                EXIT_VERIFY,
            )
        backup = {
            "kind": "baseline",
            "id": auto_id,
            "name": str(safety.get("name") or ""),
            "created_at_text": str(safety.get("created_at_text") or ""),
            "accounts": safety.get("accounts"),
            "size_bytes": _int(safety.get("size_bytes")),
            "has_db": True,
            "is_auto": True,
        }
        after_data = _online_fetch_data(client)
        after = after_data.summary
        checks: list[dict] = []
        _check(checks, "服务端确认已还原指定快照", str(resp.get("restored") or "") == str(snap.get("id")),
               f"restored={resp.get('restored')}")
        _check(checks, "还原前安全备份存在", True, f"auto_backup_id={auto_id}")
        _check(checks, "还原后状态可读", _int(after["slot"]["id"]) > 0,
               f"当前激活槽位 {_slot_title(after['slot'])}")
        _check(checks, "数据库还原标志", bool(resp.get("restore_db", True)), "restore_db=true")
    except EditorError as exc:
        if exc.exit_code == EXIT_AUTH:
            raise _attach_backup(EditorError(
                "还原已提交，但当前管理员会话已失效（可能快照中的账号/密码更旧）。请重新登录后检查存档；"
                + (f"还原前安全备份: {backup['id']}" if backup else "请立即运行 backups 查看自动安全备份。"),
                EXIT_AUTH,
            ), backup) from exc
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(
        opts,
        _finish_payload(
            command="restore", mode="online", slot=after["slot"], before=before, after=after,
            backup=backup, checks=checks, warnings=warnings,
            result={
                "snapshot": {"id": str(snap.get("id")), "name": str(snap.get("name") or ""),
                             "created_at_text": str(snap.get("created_at_text") or "")},
                "restored": resp.get("restored"),
                "restore_ops": bool(resp.get("restore_ops")),
                "restore_db": bool(resp.get("restore_db")),
                "auto_backup_id": backup["id"],
            },
        ),
    )


# ===========================================================================
# set-currency
# ===========================================================================
def _collect_currency_values(args: argparse.Namespace) -> dict:
    values: dict[str, int] = {}
    for field in CURRENCY_FIELDS:
        raw = getattr(args, field, None)
        if raw is not None:
            values[field] = _check_unit_interval(
                raw, CURRENCY_FIELDS[field]["label"], 0, MAX_CURRENCY
            )
    if not values:
        raise EditorError(
            "至少指定一个货币参数：--gold / --free-jewelry / --jewelry / --catalyst / --mileage。",
            EXIT_USAGE,
        )
    return values


def _currency_before_value(summary: dict, field: str):
    if field == "gold":
        return summary["user"]["Gold"]
    if field == "free_jewelry":
        return summary["user"]["FreeJewelry"]
    return summary["profile"].get(field) if summary.get("profile") else None


def _currency_after_value(summary: dict, field: str):
    return _currency_before_value(summary, field)


def _build_currency_changes(before: dict, values: dict) -> dict:
    return {
        field: {"from": _currency_before_value(before, field), "to": int(val), "label": CURRENCY_FIELDS[field]["label"]}
        for field, val in values.items()
    }


def _verify_currency(after: dict, values: dict, checks: list[dict]) -> None:
    for field, val in values.items():
        actual = _currency_after_value(after, field)
        _check(checks, f"读回{CURRENCY_FIELDS[field]['label']}", actual == int(val),
               f"期望 {val}，实际 {actual}")


def _apply_currency_offline(opts: Options, values: dict, before: dict, plan: dict,
                            warnings: list[str]) -> int:
    target_slot = before["slot"]
    target_id = int(target_slot["id"])
    if not _confirm(opts, "将设置槽位 " + _slot_title(target_slot) + " 的货币："
                    + ", ".join(f"{CURRENCY_FIELDS[k]['label']}={v}" for k, v in values.items())):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
    with OfflineDB(opts.db_path, write=True) as db:
        assert db.conn is not None
        warnings.extend(_offline_write_guards(opts))
        db.begin_write()
        backup = None
        try:
            backup = _make_offline_backup(
                opts.db_path, opts.backup_dir,
                name="存档修改器自动备份·设置货币",
                note=f"操作：set-currency；目标：{_slot_title(target_slot)}；变更：{values}",
                operation="set-currency", target_desc=_slot_title(target_slot),
                summary={"active_slot": target_slot},
            )
            _offline_set_currency(db.conn, target_id, values)
            db.commit()
        except Exception:
            db.rollback()
            raise
    try:
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            after = _offline_summary(db.conn, target_id, db_path=opts.db_path)
        checks: list[dict] = []
        _verify_currency(after, values, checks)
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="set-currency", mode="offline", slot=target_slot, before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result={"changed": values},
    ))


def cmd_set_currency(opts: Options, args: argparse.Namespace) -> int:
    values = _collect_currency_values(args)
    if opts.mode == "offline":
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            target_id, _meta = _offline_resolve_target(db.conn, opts.slot, require_explicit=True)
            before = _offline_summary(db.conn, target_id, db_path=opts.db_path)
        changes = _build_currency_changes(before, values)
        plan = {"set": values, "changes": changes}
        if not opts.json:
            _print_summary_block(opts, "目标槽位变更前摘要:", before)
            _say(opts, "计划: " + ", ".join(
                f"{CURRENCY_FIELDS[k]['label']} {v['from']} -> {v['to']}" for k, v in changes.items()))
        if opts.dry_run:
            if not opts.json:
                _say(opts, "（演练模式）未执行写入、未创建备份。")
            return _emit(opts, {"ok": True, "command": "set-currency", "mode": "offline",
                                "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
        return _apply_currency_offline(opts, values, before, plan, [])

    client = _online_login(opts)
    _announce_target(opts, client)
    before_data = _online_fetch_data(client, enforce_slot=opts.slot)
    before = before_data.summary
    changes = _build_currency_changes(before, values)
    plan = {"set": values, "changes": changes}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, "计划: " + ", ".join(
            f"{CURRENCY_FIELDS[k]['label']} {v['from']} -> {v['to']}" for k, v in changes.items()))
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "set-currency", "mode": "online",
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, "将设置槽位 " + _slot_title(before["slot"]) + " 的货币："
                    + ", ".join(f"{CURRENCY_FIELDS[k]['label']}={v}" for k, v in values.items())):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
    warnings: list[str] = []
    backup = None
    try:
        backup = _online_backup(
            client, "存档修改器自动备份·设置货币",
            f"操作：set-currency；目标：{_slot_title(before['slot'])}；计划：{values}",
        )
        result = client.set_currency(values)
        after_data = _online_fetch_data(client)
        if after_data.active_id != before_data.active_id:
            raise EditorError("写入后激活槽位发生变化，读回验证失败。", EXIT_VERIFY)
        after = after_data.summary
        checks: list[dict] = []
        _verify_currency(after, values, checks)
        changed_resp = result.get("changed") if isinstance(result.get("changed"), dict) else {}
        for field, val in values.items():
            if CURRENCY_FIELDS[field]["profile"] in changed_resp:
                _check(checks, f"服务端确认 {CURRENCY_FIELDS[field]['label']} 已变更",
                       _int(changed_resp.get(CURRENCY_FIELDS[field]["profile"]), -1) == int(val),
                       f"changed.{CURRENCY_FIELDS[field]['profile']}={changed_resp.get(CURRENCY_FIELDS[field]['profile'])}")
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="set-currency", mode="online", slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result=result,
        target_user=_target_payload(client),
    ))


# ===========================================================================
# set-level
# ===========================================================================
def cmd_set_level(opts: Options, args: argparse.Namespace) -> int:
    level = _check_unit_interval(args.level, "等级", 1, MAX_LEVEL)
    if opts.mode == "offline":
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            target_id, _meta = _offline_resolve_target(db.conn, opts.slot, require_explicit=True)
            before = _offline_summary(db.conn, target_id, db_path=opts.db_path)
        plan = {"level": level, "changes": {"level": {"from": before["user"]["Level"], "to": level}},
                "exp": level * 1000}
        if not opts.json:
            _print_summary_block(opts, "目标槽位变更前摘要:", before)
            _say(opts, f"计划: 玩家等级 {before['user']['Level']} -> {level}（exp={level * 1000}）")
        if opts.dry_run:
            if not opts.json:
                _say(opts, "（演练模式）未执行写入、未创建备份。")
            return _emit(opts, {"ok": True, "command": "set-level", "mode": "offline",
                                "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
        if not _confirm(opts, f"将把槽位 {_slot_title(before['slot'])} 的等级设为 {level}（exp={level * 1000}）。"):
            raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
        warnings: list[str] = []
        with OfflineDB(opts.db_path, write=True) as db:
            assert db.conn is not None
            warnings.extend(_offline_write_guards(opts))
            db.begin_write()
            backup = None
            try:
                backup = _make_offline_backup(
                    opts.db_path, opts.backup_dir,
                    name="存档修改器自动备份·设置等级",
                    note=f"操作：set-level；目标：{_slot_title(before['slot'])}；等级 -> {level}",
                    operation="set-level", target_desc=_slot_title(before["slot"]),
                    summary={"active_slot": before["slot"]},
                )
                _offline_set_level(db.conn, target_id, level)
                db.commit()
            except Exception:
                db.rollback()
                raise
        try:
            with OfflineDB(opts.db_path, write=False) as db:
                assert db.conn is not None
                after = _offline_summary(db.conn, target_id, db_path=opts.db_path)
            checks: list[dict] = []
            _check(checks, "读回玩家等级", after["user"]["Level"] == level,
                   f"期望 {level}，实际 {after['user']['Level']}")
            _check(checks, "读回经验值", after["profile"]["exp"] == level * 1000,
                   f"期望 {level * 1000}，实际 {after['profile']['exp']}")
        except EditorError as exc:
            raise _attach_backup(exc, backup)
        _print_success_footer(opts, backup, checks, after)
        return _emit(opts, _finish_payload(
            command="set-level", mode="offline", slot=after["slot"], before=before, after=after,
            backup=backup, checks=checks, warnings=warnings, result={"ok": True, "level": level, "Exp": level * 1000},
        ))

    client = _online_login(opts)
    _announce_target(opts, client)
    before_data = _online_fetch_data(client, enforce_slot=opts.slot)
    before = before_data.summary
    plan = {"level": level, "changes": {"level": {"from": before["user"]["Level"], "to": level}},
            "exp": level * 1000}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: 玩家等级 {before['user']['Level']} -> {level}（exp={level * 1000}）")
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "set-level", "mode": "online",
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将把槽位 {_slot_title(before['slot'])} 的等级设为 {level}（exp={level * 1000}）。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
    warnings = []
    backup = None
    try:
        backup = _online_backup(
            client, "存档修改器自动备份·设置等级",
            f"操作：set-level；目标：{_slot_title(before['slot'])}；等级 -> {level}",
        )
        result = client.set_level(level)
        after_data = _online_fetch_data(client)
        if after_data.active_id != before_data.active_id:
            raise EditorError("写入后激活槽位发生变化，读回验证失败。", EXIT_VERIFY)
        after = after_data.summary
        checks = []
        _check(checks, "读回玩家等级", after["user"]["Level"] == level,
               f"期望 {level}，实际 {after['user']['Level']}")
        _check(checks, "读回经验值", after["profile"]["exp"] == level * 1000,
               f"期望 {level * 1000}，实际 {after['profile']['exp']}")
        _check(checks, "服务端确认等级", _int(result.get("level"), -1) == level, f"level={result.get('level')}")
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="set-level", mode="online", slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result=result,
        target_user=_target_payload(client),
    ))


# ===========================================================================
# grant-item
# ===========================================================================
def _grant_before_state(before: dict, item_type: int, item_id: int) -> tuple[int, str]:
    """返回 (before_total, unit) 用于计划/校验；货币类型给出有效总数。"""
    if item_type == 3:
        return int(before["user"]["FreeJewelry"]), "免费钻"
    if item_type == 4:
        return int(before["user"]["Gold"]), "金币"
    if item_type in (2, 12, 20):
        field = {2: "jewelry", 12: "catalyst", 20: "mileage"}[item_type]
        return _int((before.get("profile") or {}).get(field), 0), CURRENCY_FIELDS[field]["label"]
    return -1, ""


def _verify_grant_online(before_data: OnlineData, after_data: OnlineData, result: dict,
                         item_type: int, item_id: int, count: int, checks: list[dict]) -> None:
    before = before_data.summary
    after = after_data.summary
    before_state = before_data.state_raw or {}
    after_state = after_data.state_raw or {}
    if item_type == 3:
        expected = int(before["user"]["FreeJewelry"]) + count
        _check(checks, "读回免费钻", after["user"]["FreeJewelry"] == expected,
               f"期望 {expected}，实际 {after['user']['FreeJewelry']}")
    elif item_type == 4:
        expected = int(before["user"]["Gold"]) + count
        _check(checks, "读回金币", after["user"]["Gold"] == expected,
               f"期望 {expected}，实际 {after['user']['Gold']}")
    elif item_type in (2, 12, 20):
        field = {2: "jewelry", 12: "catalyst", 20: "mileage"}[item_type]
        expected = _int((before.get("profile") or {}).get(field), 0) + count
        actual = _int((after.get("profile") or {}).get(field), 0)
        _check(checks, f"读回{CURRENCY_FIELDS[field]['label']}", actual == expected,
               f"期望 {expected}，实际 {actual}")
    else:
        if item_type == ITEM_TYPE_CHAR:
            _check(checks, "角色数量未减少", after["counts"]["characters"] >= before["counts"]["characters"],
                   f"{before['counts']['characters']} -> {after['counts']['characters']}")
        elif item_type == ITEM_TYPE_EQUIP:
            _check(checks, "装备数量未减少", after["counts"]["equips"] >= before["counts"]["equips"],
                   f"{before['counts']['equips']} -> {after['counts']['equips']}")
        elif item_type == ITEM_TYPE_COSTUME:
            _check(checks, "服装数量未减少", after["counts"]["costumes"] >= before["counts"]["costumes"],
                   f"{before['counts']['costumes']} -> {after['counts']['costumes']}")
        else:
            def _item_total(state: dict, itype: int, iid: int) -> int:
                rows = state.get("items") if isinstance(state.get("items"), list) else []
                total = 0
                for it in rows:
                    if isinstance(it, dict) and _int(it.get("Type")) == itype and _int(it.get("Id")) == iid:
                        total += _int(it.get("Count"))
                return total

            after_total = _item_total(after_state, item_type, item_id)
            server_total = _int(result.get("Count"), -1)
            _check(checks, "读回道具总数与服务端返回一致", after_total == server_total,
                   f"服务端 Count={server_total}，状态汇总={after_total}")
            if item_type not in (ITEM_TYPE_RANDOM_BOX,):
                before_total = _item_total(before_state, item_type, item_id)
                # 普通堆叠应增加 count；唯一解锁/特殊类型（图鉴/食谱/内容券等）只要求
                # 服务端返回值与读回一致。
                if item_type in (1, 5, 8, 13, 25):
                    _check(checks, "读回道具总数按发放数量增加", after_total == before_total + count,
                           f"{before_total} + {count} -> {after_total}")
    _check(checks, "服务端返回成功", bool(result.get("ok")), "ok=true")


def cmd_grant_item(opts: Options, args: argparse.Namespace) -> int:
    item_type = _check_unit_interval(args.item_type, "itemType", 1, MAX_ITEM_TYPE)
    item_id = _check_unit_interval(args.item_id, "itemId", 0, MAX_ITEM_ID)
    count = _check_unit_interval(args.count, "数量", 1, MAX_ITEM_COUNT)

    if opts.mode == "offline":
        if item_type not in OFFLINE_GRANT_TYPES:
            supported = "2/3/4/12/20（货币）与 1/5/8/13/25（普通堆叠道具）"
            raise EditorError(
                f"离线模式不支持发放 itemType={item_type}（角色 6、装备 10、服装 11、随机箱 9、"
                f"内容券 19、图鉴/食谱 7/17、皮肤/奖杯 28/45、形象 61/62、生活货币 64/73/74 等需要"
                f"服务端领域逻辑）。离线仅支持：{supported}；请启动服务端后使用 --online 发放。",
                EXIT_UNSUPPORTED,
            )
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            target_id, _meta = _offline_resolve_target(db.conn, opts.slot, require_explicit=True)
            before = _offline_summary(db.conn, target_id, db_path=opts.db_path)
            if item_type in (2, 3, 4, 12, 20):
                before_total, _unit = _grant_before_state(before, item_type, item_id)
            else:
                before_total = _offline_item_total(db.conn, target_id, item_type, item_id)
        expected_total = before_total + count
        if item_type in (2, 3, 4, 12, 20):
            if expected_total > MAX_CURRENCY:
                raise EditorError(
                    f"发放后{('免费钻' if item_type == 3 else '金币' if item_type == 4 else '货币')}"
                    f"将达到 {expected_total}，超过允许上限 {MAX_CURRENCY}；已拒绝执行。", EXIT_USAGE
                )
        else:
            if expected_total > MAX_ITEM_COUNT:
                raise EditorError(
                    f"发放后该道具总数将达到 {expected_total}，超过允许上限 {MAX_ITEM_COUNT}；已拒绝执行。",
                    EXIT_USAGE,
                )
        plan = {"item_type": item_type, "item_id": item_id, "count": count,
                "before_total": before_total, "expected_total": expected_total}
        if not opts.json:
            _print_summary_block(opts, "目标槽位变更前摘要:", before)
            _say(opts, f"计划: 发放 itemType={item_type} itemId={item_id} x{count}（该道具/货币总数 "
                       f"{before_total} -> {expected_total}）")
        if opts.dry_run:
            if not opts.json:
                _say(opts, "（演练模式）未执行写入、未创建备份。")
            return _emit(opts, {"ok": True, "command": "grant-item", "mode": "offline",
                                "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
        if not _confirm(opts, f"将向槽位 {_slot_title(before['slot'])} 发放 itemType={item_type} "
                              f"itemId={item_id} x{count}。"):
            raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
        warnings: list[str] = []
        with OfflineDB(opts.db_path, write=True) as db:
            assert db.conn is not None
            warnings.extend(_offline_write_guards(opts))
            db.begin_write()
            backup = None
            try:
                backup = _make_offline_backup(
                    opts.db_path, opts.backup_dir,
                    name="存档修改器自动备份·发放道具",
                    note=f"操作：grant-item；目标：{_slot_title(before['slot'])}；type={item_type} id={item_id} x{count}",
                    operation="grant-item", target_desc=_slot_title(before["slot"]),
                    summary={"active_slot": before["slot"]},
                )
                result = _offline_grant_item(
                    db.conn, target_id, item_type, item_id, count,
                    before_gold=int(before["user"]["Gold"]),
                    before_free=int(before["user"]["FreeJewelry"]),
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
        try:
            with OfflineDB(opts.db_path, write=False) as db:
                assert db.conn is not None
                after = _offline_summary(db.conn, target_id, db_path=opts.db_path)
                checks: list[dict] = []
                _check(checks, "服务端等价返回 Count", _int(result.get("Count"), -1) == expected_total,
                       f"Count={result.get('Count')}，期望 {expected_total}")
                if item_type in (3, 4):
                    actual = after["user"]["FreeJewelry" if item_type == 3 else "Gold"]
                    _check(checks, f"读回{CURRENCY_FIELDS['free_jewelry' if item_type == 3 else 'gold']['label']}",
                           actual == expected_total, f"期望 {expected_total}，实际 {actual}")
                elif item_type in (2, 12, 20):
                    field = {2: "jewelry", 12: "catalyst", 20: "mileage"}[item_type]
                    actual = _int((after.get("profile") or {}).get(field), 0)
                    _check(checks, f"读回{CURRENCY_FIELDS[field]['label']}", actual == expected_total,
                           f"期望 {expected_total}，实际 {actual}")
                else:
                    actual = _offline_item_total(db.conn, target_id, item_type, item_id)
                    _check(checks, "读回道具总数", actual == expected_total,
                           f"期望 {expected_total}，实际 {actual}")
        except EditorError as exc:
            raise _attach_backup(exc, backup)
        _print_success_footer(opts, backup, checks, after)
        return _emit(opts, _finish_payload(
            command="grant-item", mode="offline", slot=after["slot"], before=before, after=after,
            backup=backup, checks=checks, warnings=warnings, result=result,
        ))

    client = _online_login(opts)
    _announce_target(opts, client)
    before_data = _online_fetch_data(client, enforce_slot=opts.slot)
    before = before_data.summary
    if item_type in (3, 4):
        before_total, _unit = _grant_before_state(before, item_type, item_id)
    elif item_type in (2, 12, 20):
        before_total, _unit = _grant_before_state(before, item_type, item_id)
    else:
        before_state = before_data.state_raw or {}
        rows = before_state.get("items") if isinstance(before_state.get("items"), list) else []
        before_total = sum(
            _int(it.get("Count")) for it in rows
            if isinstance(it, dict) and _int(it.get("Type")) == item_type and _int(it.get("Id")) == item_id
        )
    expected_total = before_total + count
    if item_type in (2, 3, 4, 12, 20) and expected_total > MAX_CURRENCY:
        raise EditorError(
            f"发放后货币/道具总数将达到 {expected_total}，超过允许上限 {MAX_CURRENCY}；已拒绝执行。",
            EXIT_USAGE,
        )
    if item_type not in (2, 3, 4, 12, 20) and item_type not in (ITEM_TYPE_CHAR, ITEM_TYPE_EQUIP, ITEM_TYPE_COSTUME) \
            and expected_total > MAX_ITEM_COUNT:
        raise EditorError(
            f"发放后该道具总数将达到 {expected_total}，超过允许上限 {MAX_ITEM_COUNT}；已拒绝执行。", EXIT_USAGE
        )
    plan = {"item_type": item_type, "item_id": item_id, "count": count,
            "before_total": before_total, "expected_total": expected_total}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: 发放 itemType={item_type} itemId={item_id} x{count}（可量化总数 {before_total} -> {expected_total}；"
                   "角色/服装/装备/随机箱等复杂类型由服务端按领域规则结算）")
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "grant-item", "mode": "online",
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将向槽位 {_slot_title(before['slot'])} 发放 itemType={item_type} "
                          f"itemId={item_id} x{count}。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
    warnings = []
    backup = None
    try:
        backup = _online_backup(
            client, "存档修改器自动备份·发放道具",
            f"操作：grant-item；目标：{_slot_title(before['slot'])}；type={item_type} id={item_id} x{count}",
        )
        result = client.grant_item(item_type, item_id, count)
        after_data = _online_fetch_data(client)
        if after_data.active_id != before_data.active_id:
            raise EditorError("写入后激活槽位发生变化，读回验证失败。", EXIT_VERIFY)
        after = after_data.summary
        checks = []
        _verify_grant_online(before_data, after_data, result, item_type, item_id, count, checks)
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="grant-item", mode="online", slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result=result,
        target_user=_target_payload(client),
    ))


# ===========================================================================
# unlock-all
# ===========================================================================
def cmd_unlock_all(opts: Options, args: argparse.Namespace) -> int:
    if opts.mode == "offline":
        visible_ids = _load_pack_table_ids(opts.pack_table)
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            target_id, _meta = _offline_resolve_target(db.conn, opts.slot, require_explicit=True)
            before = _offline_summary(db.conn, target_id, db_path=opts.db_path)
            existing = {
                _int(r["pack_id"])
                for r in db.conn.execute("SELECT pack_id FROM pack_state WHERE account_id=?", (target_id,)).fetchall()
            }
        targets = sorted(existing | visible_ids)
        new_packs = sorted(set(targets) - existing)
        plan = {"packs": len(targets), "existing_packs": len(existing), "new_packs": len(new_packs),
                "new_pack_ids": new_packs, "pack_table": opts.pack_table}
        if not opts.json:
            _print_summary_block(opts, "目标槽位变更前摘要:", before)
            _say(opts, f"计划: 解锁 {len(targets)} 个卡带（已有 {len(existing)} 个，将新增 {len(new_packs)} 个）；"
                       "按 PackTable.jsonl 中 0<Id<10000 且未隐藏的卡带 + 现有卡带行执行。")
        if opts.dry_run:
            if not opts.json:
                _say(opts, "（演练模式）未执行写入、未创建备份。")
            return _emit(opts, {"ok": True, "command": "unlock-all", "mode": "offline",
                                "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
        if not _confirm(opts, f"将解锁槽位 {_slot_title(before['slot'])} 的 {len(targets)} 个卡带。"):
            raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
        warnings: list[str] = []
        with OfflineDB(opts.db_path, write=True) as db:
            assert db.conn is not None
            warnings.extend(_offline_write_guards(opts))
            db.begin_write()
            backup = None
            try:
                backup = _make_offline_backup(
                    opts.db_path, opts.backup_dir,
                    name="存档修改器自动备份·全解锁卡带",
                    note=f"操作：unlock-all；目标：{_slot_title(before['slot'])}；目标卡带数 {len(targets)}",
                    operation="unlock-all", target_desc=_slot_title(before["slot"]),
                    summary={"active_slot": before["slot"]},
                )
                result = _offline_unlock_all(db.conn, target_id, visible_ids)
                db.commit()
            except Exception:
                db.rollback()
                raise
        try:
            with OfflineDB(opts.db_path, write=False) as db:
                assert db.conn is not None
                after = _offline_summary(db.conn, target_id, db_path=opts.db_path)
                checks: list[dict] = []
                rows = db.conn.execute(
                    "SELECT pack_id, is_buy, clear_quest_count FROM pack_state WHERE account_id=?", (target_id,)
                ).fetchall()
                by_pid = {_int(r["pack_id"]): r for r in rows}
                locked = [pid for pid in targets
                          if pid not in by_pid or not _flag(by_pid[pid]["is_buy"])
                          or _int(by_pid[pid]["clear_quest_count"]) < UNLOCK_COUNT]
                _check(checks, "目标卡带均已解锁", not locked,
                       f"未满足的卡带: {locked[:10]}" + (" ..." if len(locked) > 10 else ""))
                _check(checks, "读回已解锁卡带数", after["progress"]["packs_unlocked"] >= len(targets),
                       f"已解锁 {after['progress']['packs_unlocked']}，目标 {len(targets)}")
                _check(checks, "返回目标卡带数一致", _int(result.get("packs"), -1) == len(targets),
                       f"packs={result.get('packs')}")
        except EditorError as exc:
            raise _attach_backup(exc, backup)
        _print_success_footer(opts, backup, checks, after)
        return _emit(opts, _finish_payload(
            command="unlock-all", mode="offline", slot=after["slot"], before=before, after=after,
            backup=backup, checks=checks, warnings=warnings, result=result,
        ))

    client = _online_login(opts)
    _announce_target(opts, client)
    before_data = _online_fetch_data(client, enforce_slot=opts.slot)
    before = before_data.summary
    plan = {"packs_before_unlocked": before["progress"]["packs_unlocked"],
            "packs_before_total": before["progress"]["packs_total"],
            "action": "调用 /admin/unlock_all 解锁全部卡带"}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: 调用服务端 unlock_all 解锁全部卡带（当前已解锁 "
                   f"{before['progress']['packs_unlocked']}/{before['progress']['packs_total']}）。")
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "unlock-all", "mode": "online",
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将解锁槽位 {_slot_title(before['slot'])} 的全部卡带。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
    warnings = []
    backup = None
    try:
        backup = _online_backup(
            client, "存档修改器自动备份·全解锁卡带",
            f"操作：unlock-all；目标：{_slot_title(before['slot'])}",
        )
        result = client.unlock_all()
        after_data = _online_fetch_data(client)
        if after_data.active_id != before_data.active_id:
            raise EditorError("写入后激活槽位发生变化，读回验证失败。", EXIT_VERIFY)
        after = after_data.summary
        checks = []
        expected_packs = _int(result.get("packs"), -1)
        _check(checks, "服务端返回解锁数量", expected_packs >= 0, f"packs={expected_packs}")
        _check(checks, "读回已解锁卡带数", after["progress"]["packs_unlocked"] >= expected_packs,
               f"已解锁 {after['progress']['packs_unlocked']}，服务端目标 {expected_packs}")
        packs_raw = after_data.state_raw.get("packs") if isinstance(after_data.state_raw.get("packs"), list) else []
        fully_unlocked = sum(
            1 for p in packs_raw
            if isinstance(p, dict) and p.get("is_buy") and _int(p.get("clear_quest_count")) >= UNLOCK_COUNT
        )
        _check(checks, "读回 clear_quest_count>=9999 的卡带数", fully_unlocked >= expected_packs,
               f"满足条件 {fully_unlocked}，服务端目标 {expected_packs}")
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="unlock-all", mode="online", slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result=result,
        target_user=_target_payload(client),
    ))


# ===========================================================================
# send-mail（在线）
# ===========================================================================
def _parse_mail_items(specs: list[str]) -> list[dict]:
    items: list[dict] = []
    for spec in specs or []:
        parts = [p.strip() for p in str(spec).split(":")]
        if len(parts) not in (2, 3):
            raise EditorError(f"--item 格式应为 TYPE:ID:COUNT（如 3:0:500），收到: {spec!r}", EXIT_USAGE)
        try:
            itype = int(parts[0])
            iid = int(parts[1])
            cnt = int(parts[2]) if len(parts) == 3 else 1
        except ValueError as exc:
            raise EditorError(f"--item 的 TYPE/ID/COUNT 必须是整数: {spec!r}", EXIT_USAGE) from exc
        itype = _check_unit_interval(itype, "附件 Type", 1, MAX_ITEM_TYPE)
        iid = _check_unit_interval(iid, "附件 Id", 0, MAX_ITEM_ID)
        cnt = _check_unit_interval(cnt, "附件 Count", 1, MAX_ITEM_COUNT)
        items.append({"Type": itype, "Id": iid, "Count": cnt})
    if not items:
        raise EditorError("send-mail 至少需要一个 --item TYPE:ID:COUNT 附件（如 --item 3:0:500）。", EXIT_USAGE)
    return items


def cmd_send_mail(opts: Options, args: argparse.Namespace) -> int:
    items = _parse_mail_items(getattr(args, "items", []) or [])
    if opts.mode == "offline":
        raise EditorError(
            "离线模式不支持 send-mail：邮件索引、过期时间与附件结算涉及服务端领域逻辑，直接写库风险高。"
            "请启动服务端后使用在线模式发送邮件。",
            EXIT_UNSUPPORTED,
        )
    title = str(getattr(args, "title", "") or "").strip()
    message = str(getattr(args, "message", "") or "").strip()
    sender = str(getattr(args, "sender", "") or "").strip()
    client = _online_login(opts)
    _announce_target(opts, client)
    before_data = _online_fetch_data(client, enforce_slot=opts.slot)
    before = before_data.summary
    plan = {"title": title, "message": message, "sender": sender, "items": items}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: 向当前激活槽位发送邮件「{title or '(自动标题)'}」，附件: "
                   + ", ".join(f"Type={it['Type']} Id={it['Id']} x{it['Count']}" for it in items))
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "send-mail", "mode": "online",
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将向槽位 {_slot_title(before['slot'])} 发送邮件「{title or '(自动标题)'}」（{len(items)} 项附件）。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)
    warnings: list[str] = []
    backup = None
    body = {"items": items}
    if title:
        body["title"] = title
    if message:
        body["message"] = message
    if sender:
        body["sender"] = sender
    try:
        backup = _online_backup(
            client, "存档修改器自动备份·发送邮件",
            f"操作：send-mail；目标：{_slot_title(before['slot'])}；标题：{title or '(自动)'}；{len(items)} 项附件",
        )
        result = client.send_mail(body)
        after_data = _online_fetch_data(client)
        if after_data.active_id != before_data.active_id:
            raise EditorError("写入后激活槽位发生变化，读回验证失败。", EXIT_VERIFY)
        after = after_data.summary
        checks: list[dict] = []
        direct_only = bool(result.get("direct_only"))
        unread = result.get("unread")
        _check(checks, "服务端返回成功", bool(result.get("ok")), "ok=true")
        if unread is not None:
            _check(checks, "读回未领取邮件数", after["counts"]["mails"] == _int(unread),
                   f"服务端 unread={unread}，读回 mails={after['counts']['mails']}")
        if not direct_only:
            _check(checks, "邮件数量增加", after["counts"]["mails"] >= before["counts"]["mails"] + 1,
                   f"{before['counts']['mails']} -> {after['counts']['mails']}")
        if direct_only:
            _warn(opts, warnings, "该附件类型由服务端直接发放至大厅装扮库，不产生邮箱邮件（direct_only=true）。")
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="send-mail", mode="online", slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings, result=result,
        target_user=_target_payload(client),
    ))


# ===========================================================================
# switch / rename / protect
# ===========================================================================
def _slot_op_before(opts: Options, target_id: int) -> tuple[object, dict, dict, dict | None]:
    """为槽位操作读取上下文：返回 (client_or_none, before, summary_raw, slots)。"""
    if opts.mode == "offline":
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            accounts = _offline_accounts(db.conn)
            if not any(_int(a.get("id")) == target_id for a in accounts):
                raise EditorError(f"存档槽位不存在: {target_id}", EXIT_USAGE)
            before = _offline_summary(db.conn, target_id, db_path=opts.db_path)
        return None, before, {}, None
    client = _online_login(opts)
    _announce_target(opts, client)
    slots = client.list_slots()
    row = _find_slot_row(slots, target_id)
    if row is None:
            raise EditorError(
                f"目标用户 {_user_label(client.target or {})} 下不存在槽位: {target_id}（或该槽位不属于此用户）。",
                EXIT_USAGE,
            )
    summary_raw = client.summary()
    before = _online_fetch_slot_summary(client, target_id, slots=slots, summary_raw=summary_raw)
    return client, before, summary_raw, slots


def _offline_slot_write(opts: Options, target_id: int, before: dict, *,
                        backup_label: str, backup_note: str, operation: str,
                        mutate, after_detail: str, verify) -> dict:
    """离线槽位写入公共流程（switch/rename/protect 共用）；返回 {backup, after, checks}。"""
    warnings: list[str] = []
    with OfflineDB(opts.db_path, write=True) as db:
        assert db.conn is not None
        warnings.extend(_offline_write_guards(opts))
        db.begin_write()
        backup = None
        try:
            backup = _make_offline_backup(
                opts.db_path, opts.backup_dir,
                name=backup_label, note=backup_note, operation=operation,
                target_desc=_slot_title(before["slot"]), summary={"active_slot": before["slot"]},
            )
            mutate(db.conn)
            db.commit()
        except Exception:
            db.rollback()
            raise
    try:
        with OfflineDB(opts.db_path, write=False) as db:
            assert db.conn is not None
            after = _offline_summary(db.conn, target_id, db_path=opts.db_path)
            checks: list[dict] = []
            verify(db.conn, after, checks)
    except EditorError as exc:
        raise _attach_backup(exc, backup)
    return {"backup": backup, "after": after, "checks": checks, "warnings": warnings}


def cmd_switch(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "switch")
    target_id = _require_slot_int(args.slot_id)
    client, before, _summary_raw, _slots = _slot_op_before(opts, target_id)
    if before["slot"].get("is_active"):
        raise EditorError(f"槽位 {_slot_title(before['slot'])} 已是当前激活槽位，无需切换。", EXIT_USAGE)
    plan = {"slot_id": target_id, "from_active": before["slot"].get("is_active"), "to_slot": before["slot"]}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: 将槽位 {_slot_title(before['slot'])} 切换为当前激活槽位（切换后请重启游戏客户端以加载新存档）。")
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行切换、未创建备份。")
        return _emit(opts, {"ok": True, "command": "switch", "mode": opts.mode,
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将把槽位 {_slot_title(before['slot'])} 切换为当前激活槽位。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)

    if opts.mode == "offline":
        def _mutate(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO meta(key,value) VALUES('current_account',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(target_id),),
            )

        def _verify(conn: sqlite3.Connection, after: dict, checks: list[dict]) -> None:
            active = _offline_active_id(conn)
            _check(checks, "读回当前激活槽位", active == target_id, f"期望 {target_id}，实际 {active}")
            _check(checks, "读回槽位激活标记", bool(after["slot"].get("is_active")), "is_active=true")

        res = _offline_slot_write(
            opts, target_id, before,
            backup_label="存档修改器自动备份·切换槽位",
            backup_note=f"操作：switch；目标：{_slot_title(before['slot'])}",
            operation="switch", mutate=_mutate, after_detail="", verify=_verify,
        )
        after, backup, checks, warnings = res["after"], res["backup"], res["checks"], res["warnings"]
    else:
        warnings = []
        backup = None
        result = None
        try:
            backup = _online_backup(client, "存档修改器自动备份·切换槽位",
                                    f"操作：switch；目标：{_slot_title(before['slot'])}")
            result = client.switch_slot(target_id)
            after = _online_fetch_slot_summary(client, target_id)
            checks = []
            _check(checks, "读回当前激活槽位", _int(after["slot"]["id"]) == target_id,
                   f"期望 {target_id}，实际 {after['slot']['id']}")
            _check(checks, "读回槽位激活标记", bool(after["slot"].get("is_active")), "is_active=true")
            remote_slot = result.get("slot") if isinstance(result.get("slot"), dict) else {}
            if remote_slot.get("game_running"):
                _warn(opts, warnings, "检测到游戏正在运行；切换槽位后请重启游戏客户端以加载新存档。")
        except EditorError as exc:
            raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="switch", mode=opts.mode, slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings,
        target_user=_target_payload(client) if opts.mode == "online" else None,
    ))


def cmd_rename(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "rename")
    target_id = _require_slot_int(args.slot_id)
    new_name = _validate_slot_name(args.name)
    client, before, _summary_raw, _slots = _slot_op_before(opts, target_id)
    old_name = str(before["slot"].get("slot_name") or "")
    if old_name == new_name:
        raise EditorError(f"槽位名称未发生变化（仍为「{new_name}」），无需写入。", EXIT_USAGE)
    plan = {"slot_id": target_id, "old_name": old_name, "new_name": new_name}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: 将槽位 id={target_id} 的名称由「{old_name}」改为「{new_name}」。")
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "rename", "mode": opts.mode,
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将把槽位 id={target_id} 的名称由「{old_name}」改为「{new_name}」。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)

    if opts.mode == "offline":
        def _mutate(conn: sqlite3.Connection) -> None:
            conn.execute("UPDATE account SET slot_name=? WHERE id=?", (new_name, target_id))

        def _verify(conn: sqlite3.Connection, after: dict, checks: list[dict]) -> None:
            _check(checks, "读回槽位名称", after["slot"]["slot_name"] == new_name,
                   f"期望 {new_name!r}，实际 {after['slot']['slot_name']!r}")

        res = _offline_slot_write(
            opts, target_id, before,
            backup_label="存档修改器自动备份·重命名槽位",
            backup_note=f"操作：rename；槽位 id={target_id}；{old_name!r} -> {new_name!r}",
            operation="rename", mutate=_mutate, after_detail="", verify=_verify,
        )
        after, backup, checks, warnings = res["after"], res["backup"], res["checks"], res["warnings"]
    else:
        warnings = []
        backup = None
        try:
            backup = _online_backup(client, "存档修改器自动备份·重命名槽位",
                                    f"操作：rename；槽位 id={target_id}；{old_name!r} -> {new_name!r}")
            result = client.rename_slot(target_id, new_name)
            after = _online_fetch_slot_summary(client, target_id)
            checks = []
            _check(checks, "读回槽位名称", after["slot"]["slot_name"] == new_name,
                   f"期望 {new_name!r}，实际 {after['slot']['slot_name']!r}")
            remote_slot = result.get("slot") if isinstance(result.get("slot"), dict) else {}
            _check(checks, "服务端确认新名称", str(remote_slot.get("slot_name") or "") == new_name,
                   f"slot_name={remote_slot.get('slot_name')!r}")
        except EditorError as exc:
            raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="rename", mode=opts.mode, slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings,
        result={"slot_id": target_id, "old_name": old_name, "new_name": new_name},
        target_user=_target_payload(client) if opts.mode == "online" else None,
    ))


def cmd_protect(opts: Options, args: argparse.Namespace) -> int:
    _no_slot_option(opts, "protect")
    target_id = _require_slot_int(args.slot_id)
    want = str(args.state) == "on"
    client, before, _summary_raw, _slots = _slot_op_before(opts, target_id)
    if bool(before["slot"].get("is_protected")) == want:
        raise EditorError(
            f"槽位 {_slot_title(before['slot'])} 已处于{'开启' if want else '关闭'}保护状态，无需写入。",
            EXIT_USAGE,
        )
    plan = {"slot_id": target_id, "protected": want, "from": bool(before["slot"].get("is_protected"))}
    if not opts.json:
        _print_summary_block(opts, "目标槽位变更前摘要:", before)
        _say(opts, f"计划: {'开启' if want else '解除'}槽位 {_slot_title(before['slot'])} 的保护锁。")
    if opts.dry_run:
        if not opts.json:
            _say(opts, "（演练模式）未执行写入、未创建备份。")
        return _emit(opts, {"ok": True, "command": "protect", "mode": opts.mode,
                            "dry_run": True, "slot": before["slot"], "before": before, "plan": plan})
    if not _confirm(opts, f"将{'开启' if want else '解除'}槽位 {_slot_title(before['slot'])} 的保护锁。"):
        raise EditorError("已取消操作，未做任何修改。", EXIT_CONFIRM)

    if opts.mode == "offline":
        def _mutate(conn: sqlite3.Connection) -> None:
            conn.execute("UPDATE account SET is_protected=? WHERE id=?", (1 if want else 0, target_id))

        def _verify(conn: sqlite3.Connection, after: dict, checks: list[dict]) -> None:
            _check(checks, "读回保护状态", bool(after["slot"].get("is_protected")) == want,
                   f"期望 {want}，实际 {after['slot'].get('is_protected')}")

        res = _offline_slot_write(
            opts, target_id, before,
            backup_label="存档修改器自动备份·槽位保护",
            backup_note=f"操作：protect；槽位 id={target_id}；protected={want}",
            operation="protect", mutate=_mutate, after_detail="", verify=_verify,
        )
        after, backup, checks, warnings = res["after"], res["backup"], res["checks"], res["warnings"]
    else:
        warnings = []
        backup = None
        try:
            backup = _online_backup(client, "存档修改器自动备份·槽位保护",
                                    f"操作：protect；槽位 id={target_id}；protected={want}")
            result = client.protect_slot(target_id, want)
            after = _online_fetch_slot_summary(client, target_id)
            checks = []
            _check(checks, "读回保护状态", bool(after["slot"].get("is_protected")) == want,
                   f"期望 {want}，实际 {after['slot'].get('is_protected')}")
            remote_slot = result.get("slot") if isinstance(result.get("slot"), dict) else {}
            _check(checks, "服务端确认保护状态", bool(remote_slot.get("is_protected")) == want,
                   f"is_protected={remote_slot.get('is_protected')}")
        except EditorError as exc:
            raise _attach_backup(exc, backup)
    _print_success_footer(opts, backup, checks, after)
    return _emit(opts, _finish_payload(
        command="protect", mode=opts.mode, slot=after["slot"], before=before, after=after,
        backup=backup, checks=checks, warnings=warnings,
        result={"slot_id": target_id, "protected": want},
        target_user=_target_payload(client) if opts.mode == "online" else None,
    ))


# ===========================================================================
# 分发与入口
# ===========================================================================
def cmd_users(opts: Options, args: argparse.Namespace) -> int:
    """列出 auth 用户及其存档绑定（在线）。不解析默认目标，仅展示，供 --user 选择。"""
    _no_slot_option(opts, "users")
    if opts.mode == "offline":
        raise EditorError(
            "users 仅在线可用：离线模式没有 auth_user 会话映射，请直接按 --slot <存档槽位ID> 操作"
            "（先运行 `save_editor.py --offline list` 查看槽位）。",
            EXIT_UNSUPPORTED,
        )
    client = _online_login(opts, resolve_target=False)
    raw_users = client.list_users()
    users = []
    me = _online_user_view(client.user) if client.user else {}
    for raw in raw_users:
        if not isinstance(raw, dict):
            continue
        view = _online_user_view(raw)
        view["valid_save"] = _user_has_valid_save(view)
        view["is_current_admin"] = bool(me and view["id"] == _int(me.get("id")))
        users.append(view)
    players = [u for u in users if u["role"] != "admin" and u["valid_save"]]
    if not opts.json:
        _say(opts, "auth 用户与存档绑定（/admin/users）:")
        for u in users:
            tags = []
            if u["is_current_admin"]:
                tags.append("当前登录管理员")
            if not u["valid_save"]:
                tags.append("无有效存档")
            _say(
                opts,
                f"  auth_user_id={u['id']} | 用户名={u['username']} | 角色={u['role']} | "
                f"account_id={u['account_id']} | owner_index={u['owner_index']} | 槽位数={u['slot_count']} | "
                f"角色数={u['char_count']} | 金币={u['gold']} | 钻石={u['diamonds']}"
                + (f" [{'/'.join(tags)}]" if tags else ""),
            )
        if len(players) == 1:
            _say(opts, f"未指定 --user 时的默认目标: {players[0]['username']}（唯一玩家账号；"
                       "若要操作管理员自己的存档，请显式传 --user admin）")
        elif not players:
            _say(opts, "未指定 --user 时的默认目标: 当前管理员自己（未发现其他有效玩家账号）")
        else:
            _say(opts, "未指定 --user 时不会自动选择（存在多个玩家账号）；请使用 --user <用户名> 或 "
                       "--target-user-id <ID> 明确指定。")
    return _emit(
        opts,
        {
            "ok": True,
            "command": "users",
            "mode": "online",
            "users": users,
            "current_admin": me or None,
            "default_target_auto": players[0]["username"] if len(players) == 1 else None,
            "note": (
                "未指定 --user 时：唯一玩家自动选中；无玩家则管理员自己；多个玩家必须显式指定。"
                "默认不会修改管理员自己的存档。"
            ),
        },
    )


_COMMANDS = {
    "list": cmd_list,
    "users": cmd_users,
    "show": cmd_show,
    "backup": cmd_backup,
    "backups": cmd_backups,
    "restore": cmd_restore,
    "set-currency": cmd_set_currency,
    "set-level": cmd_set_level,
    "grant-item": cmd_grant_item,
    "unlock-all": cmd_unlock_all,
    "send-mail": cmd_send_mail,
    "switch": cmd_switch,
    "rename": cmd_rename,
    "protect": cmd_protect,
}


def _dispatch(opts: Options, args: argparse.Namespace) -> int:
    command = getattr(args, "command", None)
    if not command or command not in _COMMANDS:
        raise EditorError("缺少子命令；运行 `save_editor.py --help` 查看用法。", EXIT_USAGE)
    if opts.mode == "offline" and (opts.user is not None or opts.target_user_id is not None):
        raise EditorError(
            "--user / --target-user-id 仅用于在线模式（解析 auth 用户）；离线模式请改用 --slot <槽位ID>"
            "（可先运行 `save_editor.py --offline list` 查看全部槽位）。",
            EXIT_USAGE,
        )
    return _COMMANDS[command](opts, args)


def _report_error(opts: Options | None, args: argparse.Namespace | None, exc: EditorError,
                  argv: list[str] | None = None) -> int:
    json_mode = bool(opts.json) if opts is not None else ("--json" in (argv or sys.argv[1:]))
    command = getattr(args, "command", None) if args is not None else None
    mode = opts.mode if opts is not None else ("offline" if "--offline" in (argv or sys.argv[1:]) else "online")
    payload = {
        "ok": False,
        "command": command,
        "mode": mode,
        "error": exc.message,
        "exit_code": exc.exit_code,
    }
    if exc.details:
        payload["details"] = exc.details
        backup = exc.details.get("backup") if isinstance(exc.details, dict) else None
        if backup:
            payload["backup"] = backup
    if json_mode:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"错误：{exc.message}", file=sys.stderr)
        details = exc.details if isinstance(exc.details, dict) else {}
        backup = details.get("backup") if isinstance(details, dict) else None
        if backup:
            print(
                f"已创建备份（当前存档可恢复）: {backup.get('id')}（{backup.get('kind')}）。"
                f"可在确认后运行 restore {backup.get('id')} --yes 还原；详见 docs/SAVE_EDITOR.md。",
                file=sys.stderr,
            )
        for item in details.get("checks") or []:
            if isinstance(item, dict) and item.get("ok") is False:
                print(f"  未通过校验: {item.get('name')}（{item.get('detail')}）", file=sys.stderr)
        if details.get("auto_rolled_back"):
            print("  已自动回滚到本次还原前的状态。", file=sys.stderr)
    return int(exc.exit_code)


def main(argv: list[str] | None = None) -> int:
    """CLI 入口；返回进程退出码（0..9，定义见模块 docstring）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    opts: Options | None = None
    try:
        opts = Options(args)
        return _dispatch(opts, args)
    except EditorError as exc:
        return _report_error(opts, args, exc, argv)
    except KeyboardInterrupt:
        return _report_error(opts, args, EditorError("已中断，未确认的修改不会写入。", EXIT_CONFIRM), argv)
    except BrokenPipeError:
        return EXIT_ERROR
    except SystemExit:
        raise
    except Exception as exc:  # 未预期异常：默认不泄漏 traceback，可用环境变量打开调试
        if os.environ.get(ENV_DEBUG):
            import traceback

            traceback.print_exc()
        return _report_error(
            opts, args,
            EditorError(f"未预期的内部错误：{type(exc).__name__}: {exc}", EXIT_ERROR),
            argv,
        )


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""原版游戏更新跟随统一入口（BrownDust2 本地私服）——只读探测 + 兼容性守卫 + 可回滚状态机。

定位
====
本脚本是 `check_official_update.py`（只读版本探测）与 `sync_official_hotfix.py`（热更同步器）
之上的**安全编排层**，不替代也不修改它们，更不会自动适配新版客户端代码。

严格边界（务必阅读 docs/AUTO_UPDATE.md）
----------------------------------------
1. 当前适配基线：PC 2.41.13。上游项目已声明停止维护未来版本；本工具**不会**为新 DLL 重新
   反编译、重写 IL 补丁、改协议/领域代码或重新生成补丁。DLL 变化或大版本变化时只做一件事：
   阻断（退出码 3）并写出兼容性报告，明确列出“可自动同步”与“需人工”的清单。
2. 热更同步只镜像**本机官服缓存/BD2Trace 抓包**（client/state/official、Gamfs_BrownDust II
   缓存、official-* 抓包）；本工具与上游同步脚本都不从官服 CDN 下载资源。要跟上官服热更，
   需先用官服模式启动一次让官服完成下载，再切回 private。
3. 本工具只备份/回滚 4 个关键配置与清单文件（见 CRITICAL_FILES），**永不备份、永不恢复**
   server/state/** 用户存档、client/state/** 缓存、analysis/**、BundleCache、CDN 镜像与注册表键。
4. apply 默认不重启、不停止任何服务（不传 --restart-server）。只有显式 `--restart-server`
   才会把该参数透传给现有 sync 脚本（由它按自身语义决定是否重启 443 上的自建服务）。

统一命令
========
    python server/tools/update_from_official.py status
    python server/tools/update_from_official.py check [--offline] [--save-report]
    python server/tools/update_from_official.py apply [--dry-run] [--force] [--sync-cache]
                                                     [--skip-templates] [--restart-server]
                                                     [--offline] [--allow-offline]
    python server/tools/update_from_official.py rollback [--backup <id|路径>] [--dry-run]
    python server/tools/update_from_official.py doctor [--online]

    通用参数：--json（stdout 仅输出 JSON）、--dry-run（apply/rollback 不写任何文件）、
    --root <项目根>、--game-dir <游戏目录>、--report-dir <报告目录>、--backup-dir <备份目录>。
    通用参数既可放在子命令前也可放在子命令后；命令专属参数放在子命令之后。

退出码
======
    0  OK / no-op / apply 与 rollback 成功 / doctor 无失败项 / status 本地兼容
    1  一般错误：参数错误、IO/备份失败、sync 失败（apply 会自动回滚关键状态）、doctor 有失败项
    2  check 发现可用热更（仅 check 使用；apply --dry-run 成功演练固定返回 0）
    3  兼容性守卫阻断：DLL 变化/缺失/未知哈希、本地版本不一致、官服客户端版本变化、
       或上游 sync 自带守卫返回 3。apply 此路径不会套用旧补丁。
    4  离线/远端不可用：已降级为“离线，使用本地快照”。check 离线返回 4；apply 未加
       --allow-offline 时返回 4 且不做任何修改。

apply 状态机（默认增量路径）
===========================
    [本地守卫] -> [远端探测] -> [sync --check 只读预检]
        -> 无待同步且远端无热更 => no-op（不备份、不改状态）
        -> 有待同步/远端有热更 => [备份关键状态] -> [调用 sync 实际同步] -> [复检+指纹+报告]
        -> 预检/同步返回 3 => 生成兼容性报告，阻断（已有备份则自动回滚并校验），退出 3
        -> 同步非零/超时   => 自动回滚关键状态并校验，退出 1
    离线（探测失败）且未加 --allow-offline：退出 4，不备份、不同步。
    离线 + --allow-offline：仍执行本地 DLL 守卫 + 上游 sync 自带守卫，基于本地缓存同步，
    报告会标注 remote_verified=false。--force / --sync-cache 会跳过 no-op 预检短路，直接备份后同步。

rollback
========
    恢复最近（或 --backup 指定）的本工具备份：server.json、live_ops.json、_sync_state.json、
    manifest.json；备份时原本不存在的文件会被移除。只做文件级回滚，不停止服务、不还原大体积
    热更缓存/analysis/BundleCache/CDN 镜像/HKCU 注册表键。用户存档 server/state/** 永不触碰。

报告与指纹（默认 <root>/server/logs/update_from_official/，可用 --report-dir 覆盖）
====================================================================================
    latest_report.json       最近一次 apply/check --save-report/rollback 的完整报告
    history/<run>_<cmd>.json 历史完整报告；<run>_compat.json 为对应兼容性报告
    compat_report.json       最近一次兼容性报告（明确区分 auto_sync_capable / manual_required）
    fingerprints.jsonl       跨版本回归指纹追加日志（fingerprint_id + DLL/manifest/版本摘要）

AI / 维护者导航
===============
    Options / ProjectPaths / build_paths        CLI 选项与路径解析（临时目录测试可完全隔离）
    load_local_state / _dll_status              本地版本、DLL 哈希与同步状态读取（纯只读）
    evaluate_compatibility                      兼容性守卫（本地 + 可选远端），产出阻断原因与人工清单
    build_fingerprint                           跨版本回归指纹（fingerprint_id 仅由本地状态决定）
    create_backup / restore_backup / list_backups  关键状态备份、白名单校验与回滚恢复
    probe_remote / build_sync_command           复用现有只读探测脚本与 sync 脚本（subprocess 注入可 mock）
    cmd_status / cmd_check / cmd_apply / cmd_rollback / cmd_doctor  五个统一命令
    render_report / main / build_parser         中文人类输出、JSON 输出与 CLI

测试：server/tests/unit/test_update_from_official.py（全离线、临时目录、runner 注入 mock）。
文档：docs/AUTO_UPDATE.md。本模块只依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

# ---------------------------------------------------------------------------
# 常量与退出码
# ---------------------------------------------------------------------------
TOOL_NAME = "update_from_official"
TOOL_VERSION = "1.0.0"
REPORT_SCHEMA_VERSION = 1
BACKUP_SCHEMA_VERSION = 1
BACKUP_KIND = "bd2_update_critical_state_backup"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_UPDATE_AVAILABLE = 2
EXIT_INCOMPATIBLE = 3
EXIT_OFFLINE = 4

EXIT_CODE_MEANINGS = {
    EXIT_OK: "成功/无需操作",
    EXIT_ERROR: "一般错误（参数/IO/同步失败/体检失败）",
    EXIT_UPDATE_AVAILABLE: "check 发现可用热更",
    EXIT_INCOMPATIBLE: "兼容性守卫阻断（不能套用旧补丁/热更）",
    EXIT_OFFLINE: "离线或远端不可用，已降级为本地快照",
}

DEFAULT_PROBE_TIMEOUT = 20.0
DEFAULT_SYNC_TIMEOUT = 1800.0
SYNC_OUTPUT_LIMIT = 8000
DLL_RELPATH = os.path.join("BrownDust II_Data", "Managed", "Assembly-CSharp.dll")

#: apply/rollback 备份白名单（相对项目根，使用正斜杠）。严禁把 server/state/** 加入此列表。
CRITICAL_FILES = (
    "server/config/server.json",
    "server/config/live_ops.json",
    "server/gamedata/_sync_state.json",
    "client/manifest.json",
)

#: 显式声明“永不备份/回滚”的范围，供报告、文档与测试核对。
NEVER_BACKED_UP = (
    "server/state/**（用户存档/数据库/users.json，永不备份或恢复）",
    "client/state/**（本地缓存、BundleCache、Data/t、SoundData 等）",
    "client/profiles/**（客户端配置/注册表导出/PlayerPrefs）",
    "analysis/**（解密后的配置表 db 与 export jsonl）",
    "server/gamedata/<版本>/**（common-dbdata.bin/.info 等热更产物）",
    "CDN 镜像目录（server.json cdn.root_dir 指向的位置）与官方缓存",
    "HKCU\\Software\\Gamfs\\BrownDust II 注册表键（由上游同步脚本按需写入）",
)

AUTO_SYNC_AREAS = [
    {
        "area": "配置表 GameData（解密 Data/t → analysis/db + export JSONL → 重新打包 common-dbdata）",
        "handled_by": "sync_official_hotfix.py::_sync_gamedata",
        "auto": True,
        "precondition": "DLL 守卫通过；本机官服缓存 client/state/official/Data/t 已是新版；protobuf 契约可解码",
    },
    {
        "area": "Addressables Bundle 镜像到 CDN 目录（HD/SD catalog 元数据 + 硬链/复制）",
        "handled_by": "sync_official_hotfix.py::_sync_addressables",
        "auto": True,
        "precondition": "客户端 DLL 兼容且未被“官服缓存陈旧”守卫阻断；本机官服缓存/StreamingAssets 可用",
    },
    {
        "area": "自建服客户端 BundleCache 预填与硬链去重",
        "handled_by": "sync_official_hotfix.py::_sync_private_bundle_cache",
        "auto": True,
        "precondition": "存在官服缓存或 CDN 镜像中的 bundle 数据",
    },
    {
        "area": "SoundData 热更文件同步",
        "handled_by": "sync_official_hotfix.py::_sync_sounddata",
        "auto": True,
        "precondition": "本机官服缓存 client/state/official/SoundData 存在",
    },
    {
        "area": "自建服客户端 Data/t、Addressables 元数据与 PlayerPrefs 版本键",
        "handled_by": "sync_official_hotfix.py::_sync_private_client_state",
        "auto": True,
        "precondition": "仅版本键/元数据；private 模式活跃时上游脚本可能同时写 HKCU 注册表",
    },
    {
        "area": "运营模板（白名单端点）与 live_ops.json 重建",
        "handled_by": "sync_official_templates.py::sync_from_official_trace（由 sync 调用）",
        "auto": True,
        "precondition": "存在新的 official-* BD2Trace 抓包且端点在白名单内；上游会经 baseline 自动快照（include_db=False，仅 live_ops/server.json 等配置，不含用户库）",
    },
    {
        "area": "server.json 版本号与 _sync_state.json 同步状态",
        "handled_by": "sync_official_hotfix.py::main",
        "auto": True,
        "precondition": "上游同步成功落盘；本工具仅做备份/回滚与指纹记录",
    },
]

MANUAL_REQUIRED_AREAS = [
    {
        "area": "下载新版官服客户端 / 热更资源",
        "auto": False,
        "why": "check_official_update.py 只查询版本号；sync_official_hotfix.py 不发网络下载请求，只镜像本机官服缓存与抓包。",
        "action": "用官方启动器/官服模式启动一次，等客户端与热更下载完成并关闭，再切回 private。",
    },
    {
        "area": "Assembly-CSharp.dll 反编译与 IL 补丁链",
        "auto": False,
        "why": "client/patches/patch_only_neon.ps1、patch_iap.ps1、patch_login_bypass.ps1 与 dnlib 补丁按 2.41.13 的方法/IL 偏移构建；新 DLL 需要重新定位与重写。",
        "action": "人工反编译新版 DLL、定位补丁点、更新补丁脚本；用 client/apply_private.ps1 重建并实机验证登录/商店/Neon。",
    },
    {
        "area": "客户端基准清单与版本号",
        "auto": False,
        "why": "client/manifest.json 的 files[].sha256、current_patched、patched_hashes 与 server.json market.client_version 是守卫判断基准，必须由适配者确认后更新。",
        "action": "完成代码适配并重建补丁后再更新 manifest 哈希与版本；不要用新版 DLL 哈希直接覆盖旧基准来绕过守卫。",
    },
    {
        "area": "协议契约、端点与字段",
        "auto": False,
        "why": "extract_client_contracts.py / extract_tcp_schema.py / audit_contracts.py 等是人工运行的辅助工具，不在热更同步管线内；新端点/新字段仍需路由与领域实现。",
        "action": "从新客户端/抓包重新提取契约，人工审核差异并更新 data/protocol、server/routes 与 server/domain。",
    },
    {
        "area": "服务端业务逻辑、新玩法与新枚举",
        "auto": False,
        "why": "热更只更新数据表/资源；新表语义、新系统路由、奖励/进度/活动规则需要写代码并通过测试。",
        "action": "按版本变更逐项实现并在隔离环境运行回归与实机冒烟。",
    },
    {
        "area": "运营模板白名单与脱敏规则",
        "auto": False,
        "why": "sync_official_templates.py 只处理 ALLOWED_ENDPOINTS 白名单；新增运营端点或字段变化需人工补白名单/脱敏规则与测试。",
        "action": "核对 PURE_OPS_ENDPOINTS / SANITIZED_OPS_ENDPOINTS 并补充同步与脱敏测试。",
    },
    {
        "area": "BepInEx / 客户端插件 / 启动器兼容性",
        "auto": False,
        "why": "热更同步管线不会重建 BepInEx、BD2HostRewrite、BD2Trace、BD2Launcher 或资源注入器。",
        "action": "核对新客户端 Unity/BepInEx 兼容性，重新构建并验证插件与启动器。",
    },
    {
        "area": "完整回归与实机验证",
        "auto": False,
        "why": "自动化测试无法替代新版本实机登录、UI、商店、战斗等行为验证；上游已声明停止维护未来版本。",
        "action": "在隔离环境按 docs/engineering/TEST_MATRIX.md 执行回归，实机冒烟后再投入使用。",
    },
]


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_reconfigure_stdio()


class UpdateError(Exception):
    """可预期的业务错误（备份/回滚/路径校验等），消息面向中文用户。"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().upper()


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _read_json(path: str) -> tuple[Any, str]:
    """读取 JSON；返回 (对象, 错误字符串)。缺失/非法均不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), ""
    except FileNotFoundError:
        return None, "not_found"
    except Exception as exc:  # noqa: BLE001 - 读诊断需要捕获任意解析/IO 错误
        return None, f"{type(exc).__name__}: {exc}"


def _atomic_write_bytes(path: str, data: bytes) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{secrets.token_hex(2)}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _atomic_write_json(path: str, obj: Any) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_bytes(path, text.encode("utf-8"))


def _tail(text: str, limit: int = SYNC_OUTPUT_LIMIT) -> str:
    text = str(text or "")
    if limit <= 0 or len(text) <= limit:
        return text
    return "…（前文已截断）\n" + text[-limit:]


def _first_line(text: str, limit: int = 320) -> str:
    for line in str(text or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _nearest_existing_dir(path: str) -> str:
    cur = os.path.abspath(path)
    while True:
        if os.path.isdir(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return ""
        cur = parent


def _parse_semver(v: str) -> tuple[int, ...]:
    raw = str(v or "").strip().lstrip("vV")
    if not raw:
        return ()
    for sep in ("-", "+"):
        if sep in raw:
            raw = raw.split(sep, 1)[0]
    nums: list[int] = []
    for part in raw.split("."):
        digits = ""
        for ch in part.strip():
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            break
        nums.append(int(digits))
    return tuple(nums)


def _version_compare(a: str, b: str) -> Optional[int]:
    """语义化版本比较；任一方无法解析时返回 None（调用方按“未知”处理）。"""
    pa = _parse_semver(a)
    pb = _parse_semver(b)
    if not pa or not pb:
        return None
    n = max(len(pa), len(pb))
    pa = pa + (0,) * (n - len(pa))
    pb = pb + (0,) * (n - len(pb))
    return (pa > pb) - (pa < pb)


def _is_assembly_dll_path(path: str) -> bool:
    return str(path or "").replace("/", "\\").lower().endswith("assembly-csharp.dll")


def _resolve_cdn_root_path(paths: "ProjectPaths", raw: str) -> str:
    """与 sync_official_hotfix._resolve_cdn_root 对齐：相对路径按 server 目录解析。"""
    raw = str(raw or "").strip()
    if not raw:
        return ""
    return os.path.abspath(raw if os.path.isabs(raw) else os.path.join(paths.server_dir, raw))


# ---------------------------------------------------------------------------
# 路径与选项
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ProjectPaths:
    """一次命令使用的全部路径。测试通过 --root/--report-dir/--backup-dir 完全隔离。"""

    root: str
    game_dir: str
    game_dir_source: str
    report_dir: str
    backup_dir: str

    @property
    def server_dir(self) -> str:
        return os.path.join(self.root, "server")

    @property
    def tools_dir(self) -> str:
        return os.path.join(self.root, "server", "tools")

    @property
    def server_json(self) -> str:
        return os.path.join(self.root, "server", "config", "server.json")

    @property
    def live_ops_json(self) -> str:
        return os.path.join(self.root, "server", "config", "live_ops.json")

    @property
    def sync_state_json(self) -> str:
        return os.path.join(self.root, "server", "gamedata", "_sync_state.json")

    @property
    def manifest_json(self) -> str:
        return os.path.join(self.root, "client", "manifest.json")

    @property
    def launcher_config_json(self) -> str:
        return os.path.join(self.root, "launcher", "config.json")

    @property
    def version_file(self) -> str:
        return os.path.join(self.root, "VERSION")

    @property
    def check_script(self) -> str:
        return os.path.join(self.root, "server", "tools", "check_official_update.py")

    @property
    def sync_script(self) -> str:
        return os.path.join(self.root, "server", "tools", "sync_official_hotfix.py")

    @property
    def dll_path(self) -> str:
        return os.path.join(self.game_dir, DLL_RELPATH) if self.game_dir else ""


@dataclass
class Options:
    """命令选项。handler 直接接收该对象，便于测试构造。"""

    json_output: bool = False
    dry_run: bool = False
    root: str = ""
    game_dir: str = ""
    report_dir: str = ""
    backup_dir: str = ""
    base_url: str = ""
    timeout: float = DEFAULT_PROBE_TIMEOUT
    sync_timeout: float = DEFAULT_SYNC_TIMEOUT
    offline: bool = False
    allow_offline: bool = False
    force: bool = False
    sync_cache: bool = False
    skip_templates: bool = False
    restart_server: bool = False
    save_report: bool = False
    backup: str = ""
    online: bool = False


@dataclass
class CommandResult:
    """注入式 runner 的返回契约；测试用假 runner 构造它即可，无需启动子进程。"""

    returncode: int
    stdout: str = ""
    stderr: str = ""


Runner = Callable[[list[str], dict[str, str], float], CommandResult]


def _default_root() -> str:
    return os.environ.get("BD2_UPDATE_ROOT", "").strip() or os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )


def _resolve_game_dir(root: str, explicit: str = "") -> tuple[str, str]:
    """解析游戏目录，顺序：显式参数 → BD2_GAME_DIR(有效) → launcher/config.json(有效)
    → client/manifest.json(有效) → BD2_GAME_DIR(原样) → manifest.game_dir(原样) → 空。

    该顺序修正常见错配：manifest 里可能残留旧盘符目录，而 launcher/config.json 指向真实目录。
    解析结果会通过 --game-dir 传给 check 脚本、通过 BD2_GAME_DIR 传给 sync 子进程，保证守卫
    检查的是同一个 DLL。"""
    if explicit:
        return os.path.abspath(explicit), "cli --game-dir"
    env_dir = (os.environ.get("BD2_GAME_DIR") or "").strip()
    if env_dir and os.path.isdir(env_dir):
        return os.path.abspath(env_dir), "env BD2_GAME_DIR"
    lcfg, _ = _read_json(os.path.join(root, "launcher", "config.json"))
    lcfg_dir = str((lcfg or {}).get("game_dir") or "").strip() if isinstance(lcfg, dict) else ""
    if lcfg_dir and os.path.isdir(lcfg_dir):
        return os.path.abspath(lcfg_dir), "launcher/config.json"
    mf, _ = _read_json(os.path.join(root, "client", "manifest.json"))
    mf_dir = str((mf or {}).get("game_dir") or "").strip() if isinstance(mf, dict) else ""
    if mf_dir and os.path.isdir(mf_dir):
        return os.path.abspath(mf_dir), "client/manifest.json"
    if env_dir:
        return os.path.abspath(env_dir), "env BD2_GAME_DIR (missing)"
    if mf_dir:
        return os.path.abspath(mf_dir), "client/manifest.json (missing)"
    return "", "not_found"


def build_paths(
    *,
    root: str = "",
    game_dir: str = "",
    report_dir: str = "",
    backup_dir: str = "",
) -> ProjectPaths:
    r = os.path.abspath(root or _default_root())
    gd, gd_src = _resolve_game_dir(r, game_dir)
    rd = report_dir or os.environ.get("BD2_UPDATE_REPORT_DIR", "").strip() or os.path.join(
        r, "server", "logs", "update_from_official"
    )
    bd = backup_dir or os.environ.get("BD2_UPDATE_BACKUP_DIR", "").strip() or os.path.join(
        r, "backups", "update_from_official"
    )
    if not os.path.isabs(rd):
        rd = os.path.join(r, rd)
    if not os.path.isabs(bd):
        bd = os.path.join(r, bd)
    return ProjectPaths(
        root=r,
        game_dir=gd,
        game_dir_source=gd_src,
        report_dir=os.path.abspath(rd),
        backup_dir=os.path.abspath(bd),
    )


def _subprocess_env(paths: ProjectPaths) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("PYTHONUTF8", "1")
    if paths.game_dir and os.path.isdir(paths.game_dir):
        # 关键：让上游 sync 脚本与 check 脚本检查同一个游戏目录里的 DLL。
        env["BD2_GAME_DIR"] = paths.game_dir
    return env


def run_subprocess(cmd: list[str], env: Optional[dict[str, str]] = None, timeout: float = 60.0) -> CommandResult:
    """默认 runner。超时/启动失败以异常抛出，由调用方转成错误报告。"""
    cp = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=float(timeout),
        stdin=subprocess.DEVNULL,
    )
    return CommandResult(int(cp.returncode), cp.stdout or "", cp.stderr or "")


# ---------------------------------------------------------------------------
# 本地状态与兼容性守卫
# ---------------------------------------------------------------------------
def _dll_status(local: dict) -> dict:
    mf = local.get("manifest") or {}
    dll = local.get("dll") or {}
    off = str(mf.get("official_dll_hash8") or "").upper()
    pat = str(mf.get("patched_hash8") or "").upper()
    actual = str(dll.get("hash8") or "").upper()
    if not dll.get("present"):
        status = "missing"
    elif not (off or pat):
        status = "unknown"
    elif actual and actual == off:
        status = "official"
    elif pat and actual == pat:
        status = "patched"
    else:
        status = "changed"
    return {
        "status": status,
        "actual_sha256": str(dll.get("sha256") or ""),
        "actual_hash8": actual,
        "expected_official_sha256": str(mf.get("official_dll_sha256") or ""),
        "expected_official_hash8": off,
        "expected_patched_hash8": pat,
        "allowed_hash8": sorted({h for h in (off, pat) if h}),
        "path": str(dll.get("path") or ""),
    }


def load_local_state(paths: ProjectPaths) -> dict:
    """只读收集本地版本、DLL 哈希、sync_state 与配置。缺失项以 exists=False/valid=False 表示。"""
    app_version = ""
    try:
        with open(paths.version_file, "r", encoding="utf-8-sig") as f:
            app_version = f.read().strip()
    except OSError:
        app_version = ""

    mf_raw, mf_err = _read_json(paths.manifest_json)
    mf_exists = os.path.isfile(paths.manifest_json)
    mf_valid = isinstance(mf_raw, dict)
    mf = mf_raw if mf_valid else {}
    manifest = {
        "path": paths.manifest_json,
        "exists": mf_exists,
        "valid": mf_valid,
        "error": mf_err,
        "client_version": "",
        "official_dll_sha256": "",
        "official_dll_hash8": "",
        "patched_hash8": "",
        "game_dir_field": "",
        "sha256_file": _sha256_file(paths.manifest_json) if mf_exists else "",
    }
    if mf_valid:
        manifest["client_version"] = str(mf.get("client_version") or "").strip()
        manifest["game_dir_field"] = str(mf.get("game_dir") or "").strip()
        for entry in mf.get("files") or []:
            if isinstance(entry, dict) and _is_assembly_dll_path(str(entry.get("path") or "")):
                sha = str(entry.get("sha256") or "").strip().upper()
                manifest["official_dll_sha256"] = sha
                manifest["official_dll_hash8"] = sha[:8]
                break
        manifest["patched_hash8"] = str(mf.get("current_patched") or "").strip().upper()[:8]

    srv_raw, srv_err = _read_json(paths.server_json)
    srv_exists = os.path.isfile(paths.server_json)
    srv_valid = isinstance(srv_raw, dict)
    srv = srv_raw if srv_valid else {}
    server = {
        "path": paths.server_json,
        "exists": srv_exists,
        "valid": srv_valid,
        "error": srv_err,
        "client_version": "",
        "bundle_version": "",
        "gamedata_version": "",
        "resolution": "",
        "cdn_root_dir": "",
        "sha256_file": _sha256_file(paths.server_json) if srv_exists else "",
    }
    if srv_valid:
        market = srv.get("market") if isinstance(srv.get("market"), dict) else {}
        cdn = srv.get("cdn") if isinstance(srv.get("cdn"), dict) else {}
        server["client_version"] = str(market.get("client_version") or "").strip()
        server["bundle_version"] = str(cdn.get("version") or "").strip()
        server["gamedata_version"] = str(cdn.get("gamedata_version") or "").strip()
        server["resolution"] = str(cdn.get("resolution") or "").strip()
        server["cdn_root_dir"] = str(cdn.get("root_dir") or "").strip()

    ss_raw, ss_err = _read_json(paths.sync_state_json)
    ss_exists = os.path.isfile(paths.sync_state_json)
    ss_valid = isinstance(ss_raw, dict)
    ss = ss_raw if ss_valid else {}
    sync_state = {
        "path": paths.sync_state_json,
        "exists": ss_exists,
        "valid": ss_valid,
        "error": ss_err,
        "updated_at": "",
        "client_version": "",
        "bundle_version": "",
        "gamedata_version": "",
        "catalog_hash": "",
        "trace_session": "",
        "templates_trace_session": "",
    }
    if ss_valid:
        for k in (
            "updated_at",
            "client_version",
            "bundle_version",
            "gamedata_version",
            "catalog_hash",
            "trace_session",
            "templates_trace_session",
        ):
            sync_state[k] = str(ss.get(k) or "")

    dll_path = paths.dll_path
    dll_present = bool(dll_path and os.path.isfile(dll_path))
    dll_size = 0
    dll_sha = ""
    if dll_present:
        try:
            dll_size = os.path.getsize(dll_path)
            dll_sha = _sha256_file(dll_path)
        except OSError:
            dll_sha = ""
    dll = {
        "path": dll_path,
        "present": dll_present,
        "size": dll_size,
        "sha256": dll_sha,
        "hash8": dll_sha[:8].upper() if dll_sha else "",
    }

    return {
        "app_version": app_version,
        "root": paths.root,
        "game_dir": paths.game_dir,
        "game_dir_source": paths.game_dir_source,
        "game_dir_exists": bool(paths.game_dir and os.path.isdir(paths.game_dir)),
        "manifest": manifest,
        "server": server,
        "sync_state": sync_state,
        "dll": dll,
    }


def _next_steps_for_compat(compat: dict) -> list[str]:
    codes = [str(r.get("code") or "") for r in compat.get("reasons") or []]
    steps: list[str] = []

    def add(msg: str) -> None:
        if msg not in steps:
            steps.append(msg)

    if not codes:
        add("无需处理；可运行 check 获取官服版本对比，或运行 apply 执行热更同步。")
        return steps
    if any(c in codes for c in ("dll_changed", "dll_missing", "dll_baseline_missing", "game_dir_missing", "manifest_missing", "manifest_invalid")):
        add("停止使用旧补丁/旧协议继续运行；确认游戏目录（--game-dir、BD2_GAME_DIR 或 launcher/config.json）与客户端版本。")
        add("如客户端已被官方更新：需人工完成新版反编译/补丁/协议/领域适配，本工具不会自动适配新代码；详见 docs/AUTO_UPDATE.md。")
        add("如只是 2.41.13 客户端被第三方整合包改写：先关闭游戏，用 client/restore_original.ps1 校验/恢复原版与补丁后再重试。")
    if any(c in codes for c in ("remote_client_newer", "remote_client_mismatch", "remote_client_version_missing")):
        add("官服客户端版本已变化：旧的 DLL 补丁与协议契约不可直接套用；等待或实施新版代码适配后再运行 apply。")
        add("适配流程：官服模式更新客户端 → 反编译定位补丁点 → 更新 client/patches 与 client/manifest.json → 更新协议/领域逻辑 → 回归与实机验证 → 再 apply。")
        add("兼容性报告会列出仍可自动同步的资源/配置表与必须人工的代码项；不要用覆盖哈希的方式绕过守卫。")
    if any(c in codes for c in ("local_version_mismatch", "manifest_version_missing", "server_version_missing")):
        add("对齐 client/manifest.json client_version 与 server/config/server.json market.client_version；不一致说明处于半更新状态。")
    if any(c in codes for c in ("upstream_dll_guard", "official_cache_outdated", "official_trace_client_version_mismatch", "upstream_guard_blocked")):
        add("先用官服模式启动一次，让客户端/热更下载完成并关闭，再切回 private；若客户端已升级，按人工适配流程处理。")
        add("查看现有同步脚本的完整输出：python server/tools/sync_official_hotfix.py --check")
    if any(c in codes for c in ("server_config_missing", "server_config_invalid")):
        add("修复或恢复 server/config/server.json（可从项目备份/发行包取回），再重新运行 doctor/check。")
    return steps


def evaluate_compatibility(local: dict, remote_probe: Optional[dict] = None, *, offline: bool = False) -> dict:
    """兼容性守卫核心：只依据 DLL 哈希、本地版本声明与（可选）远端客户端版本判定。

    不修改任何文件；返回结构化 reasons（阻断项）、warnings、dll、versions 与人工/自动清单。"""
    mf = local.get("manifest") or {}
    srv = local.get("server") or {}
    reasons: list[dict] = []
    warnings: list[dict] = []

    def block(code: str, message: str) -> None:
        reasons.append({"code": code, "severity": "block", "message": message})

    # --- 清单 ---
    if not mf.get("exists"):
        block("manifest_missing", "缺少 client/manifest.json，无法确认客户端代码基准。")
    elif not mf.get("valid"):
        block("manifest_invalid", f"client/manifest.json 解析失败：{mf.get('error') or '未知错误'}")
    else:
        if not mf.get("client_version"):
            block("manifest_version_missing", "client/manifest.json 缺少 client_version，无法确定适配基线。")
        if not (mf.get("official_dll_hash8") or mf.get("patched_hash8")):
            block("dll_baseline_missing", "manifest 未记录官方 DLL 或 current_patched 哈希；未知 DLL 一律按不兼容处理。")

    # --- 服务端配置 ---
    if not srv.get("exists"):
        block("server_config_missing", "缺少 server/config/server.json，无法读取本地同步版本。")
    elif not srv.get("valid"):
        block("server_config_invalid", f"server/config/server.json 解析失败：{srv.get('error') or '未知错误'}")
    elif not srv.get("client_version"):
        block("server_version_missing", "server.json 缺少 market.client_version。")

    if (
        mf.get("valid")
        and srv.get("valid")
        and mf.get("client_version")
        and srv.get("client_version")
        and mf["client_version"] != srv["client_version"]
    ):
        block(
            "local_version_mismatch",
            f"manifest.client_version={mf['client_version']} 与 server.json market.client_version={srv['client_version']} 不一致，疑似半更新状态。",
        )

    # --- DLL ---
    dst = _dll_status(local)
    if not local.get("game_dir"):
        block("game_dir_missing", "未能解析游戏目录；请通过 --game-dir、BD2_GAME_DIR 或 launcher/config.json 指定。")
    elif dst["status"] == "missing":
        block("dll_missing", f"未找到 Assembly-CSharp.dll（{dst['path']}）；未知 DLL 状态一律阻断，不做热更。")
    elif dst["status"] == "changed":
        block(
            "dll_changed",
            "Assembly-CSharp.dll 哈希已变化：实际="
            + (dst["actual_hash8"] or "?")
            + "，期望 官方="
            + (dst["expected_official_hash8"] or "未配置")
            + " / 当前补丁="
            + (dst["expected_patched_hash8"] or "未配置")
            + "。旧补丁/旧协议不可直接套用新客户端。",
        )

    # --- 远端客户端版本 ---
    remote_checked = bool(remote_probe and remote_probe.get("available"))
    remote_client = ""
    if remote_checked:
        rr = remote_probe.get("remote") or {}
        remote_client = str(rr.get("client_version") or "").strip()
        local_ver = str(mf.get("client_version") or srv.get("client_version") or "")
        if not remote_client:
            block("remote_client_version_missing", "官服版本探测成功但未返回客户端版本，无法确认代码基线。")
        elif local_ver:
            cmp = _version_compare(remote_client, local_ver)
            if cmp is not None and cmp > 0:
                block(
                    "remote_client_newer",
                    f"官服客户端已升至 {remote_client}，当前自建服适配基线为 {local_ver}；旧 DLL 补丁与协议不可直接沿用。",
                )
            elif cmp is not None and cmp < 0:
                block(
                    "remote_client_mismatch",
                    f"官服返回客户端版本 {remote_client} 与本地适配基线 {local_ver} 不一致（本地更新？），需人工确认。",
                )
    elif offline or remote_probe is not None:
        warnings.append(
            {
                "code": "remote_unverified",
                "severity": "warn",
                "message": (
                    "离线，使用本地快照；未验证官服远端客户端版本（本地 DLL 守卫已独立校验）。"
                    if offline
                    else "官服版本探测不可用，未验证远端客户端版本；仅依据本地 DLL 守卫。"
                ),
                "error": str((remote_probe or {}).get("error") or ""),
            }
        )

    versions = {
        "manifest_client_version": str(mf.get("client_version") or ""),
        "server_client_version": str(srv.get("client_version") or ""),
        "remote_client_version": remote_client,
        "local_consistent": bool(
            mf.get("client_version") and srv.get("client_version") and mf["client_version"] == srv["client_version"]
        ),
    }
    return {
        "status": "compatible" if not reasons else "incompatible",
        "reasons": reasons,
        "warnings": warnings,
        "dll": dst,
        "versions": versions,
        "remote_checked": remote_checked,
        "baseline": {
            "supported_client_version": str(mf.get("client_version") or srv.get("client_version") or ""),
            "upstream_note": "上游已宣布停止维护未来版本，当前适配基线为 PC 2.41.13；本工具不自动适配新代码。",
        },
        "auto_sync_capable": [dict(x) for x in AUTO_SYNC_AREAS],
        "manual_required": [dict(x) for x in MANUAL_REQUIRED_AREAS],
        "next_steps": _next_steps_for_compat({"reasons": reasons}),
    }


def build_fingerprint(local: dict, remote: Optional[dict] = None) -> dict:
    """跨版本回归指纹。fingerprint_id 仅由本地版本/DLL/清单/同步状态决定（回滚后应恢复原 id）。"""
    mf = local.get("manifest") or {}
    srv = local.get("server") or {}
    ss = local.get("sync_state") or {}
    dll = local.get("dll") or {}
    st = _dll_status(local)
    remote_snapshot: dict[str, str] = {}
    if remote and remote.get("available"):
        rr = remote.get("remote") or {}
        remote_snapshot = {
            "client_version": str(rr.get("client_version") or ""),
            "bundle_version": str(rr.get("bundle_version") or ""),
            "gamedata_version": str(rr.get("gamedata_version") or ""),
        }
    fp: dict[str, Any] = {
        "schema_version": 1,
        "captured_at": now_iso(),
        "app_version": str(local.get("app_version") or ""),
        "dll": {
            "path": str(dll.get("path") or ""),
            "present": bool(dll.get("present")),
            "sha256": str(dll.get("sha256") or ""),
            "hash8": str(dll.get("hash8") or ""),
            "size": int(dll.get("size") or 0),
            "expected_official_sha256": str(mf.get("official_dll_sha256") or ""),
            "expected_official_hash8": str(mf.get("official_dll_hash8") or ""),
            "expected_patched_hash8": str(mf.get("patched_hash8") or ""),
            "status": st["status"],
        },
        "client": {
            "manifest_version": str(mf.get("client_version") or ""),
            "server_version": str(srv.get("client_version") or ""),
            "remote_version": remote_snapshot.get("client_version", ""),
            "baseline": str(mf.get("client_version") or srv.get("client_version") or ""),
        },
        "manifest": {"path": str(mf.get("path") or ""), "sha256": str(mf.get("sha256_file") or "")},
        "server_config": {
            "path": str(srv.get("path") or ""),
            "sha256": str(srv.get("sha256_file") or ""),
            "bundle_version": str(srv.get("bundle_version") or ""),
            "gamedata_version": str(srv.get("gamedata_version") or ""),
            "resolution": str(srv.get("resolution") or ""),
            "cdn_root_dir": str(srv.get("cdn_root_dir") or ""),
        },
        "sync_state": {
            "path": str(ss.get("path") or ""),
            "present": bool(ss.get("exists")),
            "valid": bool(ss.get("valid")),
            "updated_at": str(ss.get("updated_at") or ""),
            "client_version": str(ss.get("client_version") or ""),
            "bundle_version": str(ss.get("bundle_version") or ""),
            "gamedata_version": str(ss.get("gamedata_version") or ""),
            "catalog_hash": str(ss.get("catalog_hash") or ""),
            "trace_session": str(ss.get("trace_session") or ""),
        },
        "remote_snapshot": remote_snapshot,
    }
    basis = {
        "dll_sha256": fp["dll"]["sha256"],
        "expected_official_sha256": fp["dll"]["expected_official_sha256"],
        "expected_patched_hash8": fp["dll"]["expected_patched_hash8"],
        "manifest_sha256": fp["manifest"]["sha256"],
        "manifest_client_version": fp["client"]["manifest_version"],
        "server_client_version": fp["client"]["server_version"],
        "server_config_sha256": fp["server_config"]["sha256"],
        "server_bundle_version": fp["server_config"]["bundle_version"],
        "server_gamedata_version": fp["server_config"]["gamedata_version"],
        "sync_state_present": fp["sync_state"]["present"],
        "sync_state_bundle_version": fp["sync_state"]["bundle_version"],
        "sync_state_gamedata_version": fp["sync_state"]["gamedata_version"],
        "sync_state_catalog_hash": fp["sync_state"]["catalog_hash"],
    }
    fp["digest_basis"] = basis
    canonical = json.dumps(basis, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    fp["fingerprint_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return fp


# ---------------------------------------------------------------------------
# 备份与回滚（只操作白名单内的关键状态文件）
# ---------------------------------------------------------------------------
def _target_for_rel(root: str, rel: str) -> str:
    rel_norm = rel.replace("\\", "/")
    if rel_norm not in CRITICAL_FILES:
        raise UpdateError(f"路径不在备份/回滚白名单内，已拒绝：{rel!r}")
    return os.path.join(os.path.abspath(root), *rel_norm.split("/"))


def create_backup(paths: ProjectPaths, *, reason: str = "apply", backup_id: Optional[str] = None) -> dict:
    """把 CRITICAL_FILES 中存在的文件复制到 <backup_dir>/<id>/files/，不存在的记录 existed=False。

    只读取白名单文件；不遍历、不复制 server/state、client/state、analysis、BundleCache 等。"""
    bid = backup_id or new_run_id()
    bdir = os.path.join(paths.backup_dir, bid)
    if os.path.exists(bdir):
        raise UpdateError(f"备份目录已存在：{bdir}")
    files_dir = os.path.join(bdir, "files")
    os.makedirs(files_dir, exist_ok=False)
    entries: list[dict] = []
    try:
        for rel in CRITICAL_FILES:
            target = _target_for_rel(paths.root, rel)
            existed = os.path.isfile(target)
            entry: dict[str, Any] = {
                "relpath": rel,
                "existed": existed,
                "sha256": "",
                "size": 0,
                "backup_relpath": "",
            }
            if existed:
                data = _read_bytes(target)
                sha = _sha256_bytes(data)
                dst = os.path.join(files_dir, *rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(data)
                entry.update({"sha256": sha, "size": len(data), "backup_relpath": "files/" + rel})
            entries.append(entry)
        manifest = {
            "schema_version": BACKUP_SCHEMA_VERSION,
            "kind": BACKUP_KIND,
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "backup_id": bid,
            "created_at": now_iso(),
            "project_root": os.path.abspath(paths.root),
            "reason": reason,
            "restore_allowlist": list(CRITICAL_FILES),
            "entries": entries,
            "not_backed_up": list(NEVER_BACKED_UP),
        }
        _atomic_write_json(os.path.join(bdir, "manifest.json"), manifest)
    except Exception:
        shutil.rmtree(bdir, ignore_errors=True)
        raise
    return {
        "id": bid,
        "dir": bdir,
        "manifest_path": os.path.join(bdir, "manifest.json"),
        "created_at": manifest["created_at"],
        "reason": reason,
        "files": [
            {"relpath": e["relpath"], "existed": e["existed"], "sha256": e["sha256"], "size": e["size"]}
            for e in entries
        ],
        "allowlist": list(CRITICAL_FILES),
        "not_backed_up": list(NEVER_BACKED_UP),
    }


def list_backups(backup_dir: str) -> list[dict]:
    """列出备份目录下的备份条目（最近的在前）；无效目录以 valid=False 返回。只读。"""
    out: list[dict] = []
    if not os.path.isdir(backup_dir):
        return out
    try:
        names = os.listdir(backup_dir)
    except OSError:
        return out
    for name in names:
        d = os.path.join(backup_dir, name)
        if not os.path.isdir(d):
            continue
        data, err = _read_json(os.path.join(d, "manifest.json"))
        if isinstance(data, dict) and data.get("tool") == TOOL_NAME and data.get("kind") == BACKUP_KIND:
            out.append(
                {
                    "id": str(data.get("backup_id") or name),
                    "dir": d,
                    "created_at": str(data.get("created_at") or ""),
                    "reason": str(data.get("reason") or ""),
                    "valid": True,
                    "entries": len(data.get("entries") or []),
                }
            )
        else:
            out.append(
                {
                    "id": name,
                    "dir": d,
                    "created_at": "",
                    "reason": "",
                    "valid": False,
                    "error": err or "不是本工具的备份清单",
                    "entries": 0,
                }
            )
    out.sort(key=lambda x: (x.get("created_at") or "", x.get("id") or ""), reverse=True)
    return out


def locate_backup(backup_dir: str, ref: str = "") -> str:
    ref = str(ref or "").strip()
    if ref:
        if os.path.isabs(ref) or "/" in ref or "\\" in ref:
            bdir = os.path.abspath(ref)
        else:
            if os.path.basename(ref) != ref or ref in (".", ".."):
                raise UpdateError(f"非法备份 id：{ref!r}")
            bdir = os.path.join(os.path.abspath(backup_dir), ref)
        if not os.path.isdir(bdir):
            raise UpdateError(f"备份不存在：{ref}")
        if not os.path.isfile(os.path.join(bdir, "manifest.json")):
            raise UpdateError(f"备份目录缺少 manifest.json：{bdir}")
        return bdir
    valid = [b for b in list_backups(backup_dir) if b["valid"]]
    if not valid:
        raise UpdateError(f"未找到可用的本工具备份（备份目录：{backup_dir}）")
    return valid[0]["dir"]


def restore_backup(paths: ProjectPaths, backup_ref: str = "", *, dry_run: bool = False) -> dict:
    """只恢复本工具备份清单白名单内的文件；先整体预校验再写入，最后逐项复核哈希/JSON。

    安全约束：清单必须由本工具生成；每个条目必须在 CRITICAL_FILES 内；备份文件必须位于备份
    目录内且哈希匹配；server/state 等用户存档永远不会被读写。"""
    bdir = locate_backup(paths.backup_dir, backup_ref)
    mpath = os.path.join(bdir, "manifest.json")
    manifest, err = _read_json(mpath)
    if not isinstance(manifest, dict):
        raise UpdateError(f"备份清单无法解析：{mpath}（{err or '非 JSON 对象'}）")
    if manifest.get("tool") != TOOL_NAME or manifest.get("kind") != BACKUP_KIND:
        raise UpdateError("不是本工具生成的备份清单，拒绝回滚。")
    if int(manifest.get("schema_version") or 0) != BACKUP_SCHEMA_VERSION:
        raise UpdateError(f"不支持的备份清单版本：{manifest.get('schema_version')!r}")
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise UpdateError("备份清单缺少 entries，拒绝回滚。")

    bdir_abs = os.path.abspath(bdir)
    seen: set[str] = set()
    plan: list[dict] = []
    for e in entries:
        if not isinstance(e, dict):
            raise UpdateError("备份清单条目格式错误（非对象）。")
        rel = str(e.get("relpath") or "").replace("\\", "/")
        if rel not in CRITICAL_FILES:
            raise UpdateError(
                f"备份条目不在白名单内，拒绝回滚：{rel!r}（用户存档 server/state/** 等永不回滚）。"
            )
        if rel in seen:
            raise UpdateError(f"备份清单存在重复条目：{rel}")
        seen.add(rel)
        target = _target_for_rel(paths.root, rel)
        existed = bool(e.get("existed"))
        item = {
            "relpath": rel,
            "target": target,
            "existed": existed,
            "sha256": str(e.get("sha256") or "").upper(),
            "size": int(e.get("size") or 0),
            "source": "",
        }
        if existed:
            backup_rel = str(e.get("backup_relpath") or "").replace("\\", "/")
            if not backup_rel or os.path.isabs(backup_rel):
                raise UpdateError(f"备份条目缺少合法 backup_relpath：{rel}")
            src = os.path.abspath(os.path.join(bdir_abs, *backup_rel.split("/")))
            try:
                common = os.path.commonpath([bdir_abs, src])
            except ValueError as exc:
                raise UpdateError(f"备份文件路径越界：{backup_rel}") from exc
            if os.path.normcase(common) != os.path.normcase(bdir_abs):
                raise UpdateError(f"备份文件路径越界：{backup_rel}")
            if not os.path.isfile(src):
                raise UpdateError(f"备份文件缺失：{rel} → {backup_rel}")
            data = _read_bytes(src)
            actual = _sha256_bytes(data)
            if actual != item["sha256"] or (item["size"] and len(data) != item["size"]):
                raise UpdateError(
                    f"备份文件校验失败（可能损坏）：{rel} 期望={item['sha256'][:12]}… 实际={actual[:12]}…"
                )
            if rel.endswith(".json"):
                try:
                    json.loads(data.decode("utf-8-sig"))
                except Exception as exc:  # noqa: BLE001
                    raise UpdateError(f"备份 JSON 无法解析：{rel}（{exc}）") from exc
            item["source"] = src
        plan.append(item)

    restored: list[str] = []
    removed: list[str] = []
    if not dry_run:
        # 1) 写入/移除
        for item in plan:
            target = item["target"]
            try:
                if item["existed"]:
                    data = _read_bytes(item["source"])
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    tmp = f"{target}.rollback.tmp.{os.getpid()}.{secrets.token_hex(2)}"
                    try:
                        with open(tmp, "wb") as f:
                            f.write(data)
                        os.replace(tmp, target)
                    finally:
                        if os.path.exists(tmp):
                            try:
                                os.remove(tmp)
                            except OSError:
                                pass
                else:
                    if os.path.isfile(target):
                        os.remove(target)
            except OSError as exc:
                raise UpdateError(f"写入回滚目标失败：{item['relpath']}：{exc}（可能已部分恢复，请检查）") from exc
        # 2) 复核
        for item in plan:
            target = item["target"]
            if item["existed"]:
                actual = _sha256_file(target) if os.path.isfile(target) else ""
                if actual != item["sha256"]:
                    raise UpdateError(f"回滚后哈希校验失败：{item['relpath']}（可能被占用或被其他进程修改）")
                if item["relpath"].endswith(".json"):
                    try:
                        json.loads(_read_bytes(target).decode("utf-8-sig"))
                    except Exception as exc:  # noqa: BLE001
                        raise UpdateError(f"回滚后 JSON 校验失败：{item['relpath']}（{exc}）") from exc
                restored.append(item["relpath"])
            else:
                if os.path.exists(target):
                    raise UpdateError(f"回滚后文件仍然存在，应为备份前不存在的状态：{item['relpath']}")
                removed.append(item["relpath"])
    else:
        for item in plan:
            (restored if item["existed"] else removed).append(item["relpath"])

    return {
        "backup_id": str(manifest.get("backup_id") or os.path.basename(bdir_abs)),
        "backup_dir": bdir_abs,
        "created_at": str(manifest.get("created_at") or ""),
        "dry_run": bool(dry_run),
        "restored": restored,
        "removed": removed,
        "verified": not dry_run,
        "entries": [
            {"relpath": i["relpath"], "existed": i["existed"], "sha256": i["sha256"], "size": i["size"]}
            for i in plan
        ],
        "not_in_backup": [r for r in CRITICAL_FILES if r not in seen],
        "user_saves_touched": False,
        "note": "仅恢复本工具备份白名单内的配置/清单；server/state/** 用户存档与热更缓存、analysis、BundleCache、CDN 镜像、注册表键不在回滚范围。",
    }


# ---------------------------------------------------------------------------
# 探测与上游脚本封装
# ---------------------------------------------------------------------------
def build_probe_command(paths: ProjectPaths, game_dir: str = "", base_url: str = "") -> list[str]:
    cmd = [sys.executable, paths.check_script, "--json"]
    if game_dir:
        cmd += ["--game-dir", game_dir]
    if base_url:
        cmd += ["--base-url", base_url]
    return cmd


def build_sync_command(
    paths: ProjectPaths,
    *,
    check_only: bool = False,
    force: bool = False,
    sync_cache: bool = False,
    skip_templates: bool = False,
    restart_server: bool = False,
) -> list[str]:
    cmd = [sys.executable, paths.sync_script]
    if check_only:
        cmd.append("--check")
    if force:
        cmd.append("--force")
    if sync_cache:
        cmd.append("--sync-cache")
    if skip_templates:
        cmd.append("--skip-templates")
    if restart_server:
        cmd.append("--restart-server")
    return cmd


def parse_sync_check_pending(stdout: str) -> bool:
    """解析 sync_official_hotfix.py --check 的只读输出，判断是否有待同步内容。

    注意：上游脚本 --check 在“无更新”和“有更新”时都返回 0（只有阶段错误返回 1、守卫返回 3），
    因此必须解析其输出标记。这是已知的上游限制，已在 docs/AUTO_UPDATE.md 中记录。"""
    text = str(stdout or "")
    if "发现可用热更" in text:
        return True
    for marker in ("[GameData] 待同步", "[BundleCDN] 待同步", "[SoundData] 待同步", "[Templates] 待同步"):
        if marker in text:
            return True
    return False


def probe_remote(paths: ProjectPaths, opts: Options, runner: Optional[Runner] = None) -> dict:
    """复用 check_official_update.py 做只读远端探测；失败时返回 available=False（供离线降级）。"""
    checked_at = now_iso()
    if opts.offline:
        return {
            "available": False,
            "offline": True,
            "requested_offline": True,
            "source": "offline_flag",
            "checked_at": checked_at,
            "error": "已指定 --offline，未进行网络探测",
            "snapshot_note": "离线，使用本地快照",
        }
    run = runner or run_subprocess
    cmd = build_probe_command(paths, paths.game_dir, opts.base_url)
    try:
        res = run(cmd, _subprocess_env(paths), float(opts.timeout))
    except Exception as exc:  # noqa: BLE001 - 超时/网络/进程错误均降级
        return {
            "available": False,
            "offline": True,
            "requested_offline": False,
            "source": "probe_error",
            "checked_at": checked_at,
            "command": cmd,
            "error": f"官服版本探测失败：{type(exc).__name__}: {exc}",
            "snapshot_note": "离线，使用本地快照",
        }
    stdout = str(res.stdout or "")
    payload: Any = None
    try:
        payload = json.loads(stdout.strip())
    except Exception:
        start, end = stdout.find("{"), stdout.rfind("}")
        if start != -1 and end > start:
            try:
                payload = json.loads(stdout[start : end + 1])
            except Exception:
                payload = None
    if int(res.returncode) != 0 or not isinstance(payload, dict) or payload.get("status") == "error":
        if isinstance(payload, dict) and payload.get("error"):
            err = str(payload.get("error"))
        else:
            err = _first_line(res.stderr or stdout) or "未知错误"
        return {
            "available": False,
            "offline": True,
            "requested_offline": False,
            "source": "probe_error",
            "checked_at": checked_at,
            "command": cmd,
            "returncode": int(res.returncode),
            "error": f"官服版本探测失败（exit={res.returncode}）：{err}",
            "stdout_tail": _tail(stdout, 2000),
            "stderr_tail": _tail(str(res.stderr or ""), 2000),
            "snapshot_note": "离线，使用本地快照",
        }
    remote = payload.get("remote") if isinstance(payload.get("remote"), dict) else {}
    local_probe = payload.get("local") if isinstance(payload.get("local"), dict) else {}
    flags = payload.get("flags") if isinstance(payload.get("flags"), dict) else {}
    return {
        "available": True,
        "offline": False,
        "requested_offline": False,
        "source": "check_official_update.py",
        "checked_at": checked_at,
        "command": cmd,
        "script_status": str(payload.get("status") or ""),
        "local": local_probe,
        "remote": remote,
        "flags": flags,
        "raw": payload,
    }


def compute_hotfix_availability(local: dict, remote: Optional[dict]) -> dict:
    """根据本地 server.json 与远端探测结果计算是否有更高热更版本（与上游 check 的 > 比较一致）。"""
    srv = local.get("server") or {}
    rr = (remote or {}).get("remote") or {} if (remote or {}).get("available") else {}
    rb = str(rr.get("bundle_version") or "")
    rg = str(rr.get("gamedata_version") or "")
    lb = str(srv.get("bundle_version") or "")
    lg = str(srv.get("gamedata_version") or "")
    has_b = bool(rb and lb and rb > lb)
    has_g = bool(rg and lg and rg > lg)
    warnings: list[dict] = []
    if (remote or {}).get("available") and not rb and not rg:
        warnings.append(
            {
                "code": "remote_hotfix_version_missing",
                "severity": "warn",
                "message": "官服探测未返回 bundle/gamedata 版本，无法判断热更；仅确认客户端版本一致。",
            }
        )
    return {
        "remote_client_version": str(rr.get("client_version") or ""),
        "remote_bundle_version": rb,
        "remote_gamedata_version": rg,
        "local_bundle_version": lb,
        "local_gamedata_version": lg,
        "has_bundle_update": has_b,
        "has_gamedata_update": has_g,
        "has_hotfix_update": has_b or has_g,
        "warnings": warnings,
    }


def _run_sync(
    paths: ProjectPaths,
    cmd: list[str],
    runner: Runner,
    timeout: float,
    label: str,
) -> dict:
    started = time.monotonic()
    is_check = "--check" in cmd
    try:
        res = runner(cmd, _subprocess_env(paths), float(timeout))
        rc: Optional[int] = int(res.returncode)
        out = str(res.stdout or "")
        err = str(res.stderr or "")
        rec: dict[str, Any] = {
            "label": label,
            "command": list(cmd),
            "returncode": rc,
            "duration_seconds": round(time.monotonic() - started, 3),
            "stdout_tail": _tail(out),
            "stderr_tail": _tail(err),
            "error": "",
        }
        if is_check:
            rec["would_sync"] = bool(rc == 0 and parse_sync_check_pending(out))
            # 只有上游明确输出“无需同步/已是最新”时，才承认 no-op 预检；
            # 若输出不可识别（例如上游文案变化），apply 会按保守策略继续备份并调用同步验证。
            rec["noop_confirmed"] = bool(
                rc == 0 and not rec["would_sync"] and ("无需同步" in out or "已是最新" in out)
            )
    except Exception as exc:  # noqa: BLE001 - 超时/启动失败需要转为可回滚错误
        rec = {
            "label": label,
            "command": list(cmd),
            "returncode": None,
            "duration_seconds": round(time.monotonic() - started, 3),
            "stdout_tail": "",
            "stderr_tail": "",
            "error": f"{type(exc).__name__}: {exc}",
        }
        if is_check:
            rec["would_sync"] = False
            rec["noop_confirmed"] = False
    return rec


def _apply_upstream_guard_block(report: dict, compat: dict, output_tail: str) -> dict:
    """把上游 sync 返回 3 的情况并入兼容性报告 reasons（区分抓包版本变化/缓存陈旧/DLL/其他）。"""
    text = str(output_tail or "")
    if "最近官服抓包显示客户端版本已升至" in text:
        code = "official_trace_client_version_mismatch"
        msg = "现有 sync 脚本检测到最近官服抓包中的客户端版本已高于当前适配版本（自带守卫返回 3）。请先更新客户端/热更并完成代码适配。"
    elif ("catalog_alpha.json" in text) or ("官服缓存" in text) or ("旧版配置表" in text) or ("Cache Outdated" in text):
        code = "official_cache_outdated"
        msg = "本机官服热更缓存不完整或早于当前客户端（sync 自带缓存新鲜度守卫返回 3）。请先在官服模式启动一次完成下载，再切回自建服。"
    elif ("Assembly-CSharp.dll" in text) or ("DLL" in text):
        code = "upstream_dll_guard"
        msg = "现有 sync 脚本的 DLL 守卫返回 3（DLL 与基线不符）。旧补丁不可直接套用新客户端。"
    else:
        code = "upstream_guard_blocked"
        msg = "现有 sync_official_hotfix.py 的兼容性守卫返回 3，已拒绝继续同步。"
    reason = {
        "code": code,
        "severity": "block",
        "message": msg,
        "source": "sync_official_hotfix.py",
        "output_tail": _tail(text, 4000),
    }
    compat.setdefault("reasons", []).append(reason)
    compat["status"] = "incompatible"
    compat["upstream_guard"] = {"returncode": 3, "code": code, "output_tail": _tail(text, 4000)}
    compat["next_steps"] = _next_steps_for_compat(compat)
    report["next_steps"] = compat["next_steps"]
    return compat


# ---------------------------------------------------------------------------
# 报告、兼容性报告与快照
# ---------------------------------------------------------------------------
def new_report(command: str, paths: ProjectPaths, *, dry_run: bool = False) -> dict:
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "command": command,
        "dry_run": bool(dry_run),
        "run_id": new_run_id(),
        "generated_at": now_iso(),
        "root": paths.root,
        "game_dir": paths.game_dir,
        "game_dir_source": paths.game_dir_source,
        "result": "",
        "exit_code": EXIT_OK,
        "summary": "",
        "log": [],
        "warnings": [],
        "next_steps": [],
        "local": None,
        "fingerprint": None,
        "compatibility": None,
        "remote": None,
        "snapshot": None,
        "hotfix": None,
        "plan": None,
        "backup": None,
        "sync": None,
        "rollback": None,
        "auto_rollback": None,
        "checks": None,
        "backups": None,
        "reports": None,
        "online_checked": None,
        "report_paths": None,
    }


def _make_log(report: dict, emit: Optional[Callable[[str], None]]):
    def log(msg: str) -> None:
        report.setdefault("log", []).append(str(msg))
        if emit is not None:
            try:
                emit(str(msg))
            except Exception:  # noqa: BLE001 - 输出失败不影响状态机
                pass

    return log


def build_compat_doc(report: dict) -> dict:
    comp = report.get("compatibility") or {}
    fp = report.get("fingerprint") or {}
    return {
        "schema_version": 1,
        "kind": "compatibility_report",
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "generated_at": report.get("generated_at"),
        "run_id": report.get("run_id"),
        "command": report.get("command"),
        "result": report.get("result"),
        "exit_code": report.get("exit_code"),
        "summary": report.get("summary"),
        "blocked": bool(comp.get("reasons")),
        "dll": comp.get("dll") or fp.get("dll"),
        "versions": comp.get("versions"),
        "reasons": comp.get("reasons") or [],
        "warnings": comp.get("warnings") or report.get("warnings") or [],
        "auto_sync_capable": [dict(x) for x in AUTO_SYNC_AREAS],
        "manual_required": [dict(x) for x in MANUAL_REQUIRED_AREAS],
        "notes": [
            "auto_sync_capable 仅在客户端 DLL 与基线一致、官服缓存/抓包已就绪时由现有同步脚本处理；本工具不下载官服资源。",
            "manual_required 不会被本工具自动重写；不得用旧补丁直接套用新版客户端，也不要用覆盖哈希的方式绕过守卫。",
            "热更配置表/资源与客户端代码是两类变更：前者可自动镜像，后者必须人工反编译、改补丁、补协议与领域逻辑并回归。",
        ],
        "fingerprint": fp,
        "next_steps": report.get("next_steps") or [],
    }


def write_report(paths: ProjectPaths, report: dict, *, compat: bool = False) -> dict:
    """写出 latest/history/compat/fingerprints。任何写入失败由调用方处理。"""
    os.makedirs(paths.report_dir, exist_ok=True)
    history_dir = os.path.join(paths.report_dir, "history")
    os.makedirs(history_dir, exist_ok=True)
    rid = str(report.get("run_id") or new_run_id())
    command = str(report.get("command") or "unknown")
    latest_path = os.path.join(paths.report_dir, "latest_report.json")
    history_path = os.path.join(history_dir, f"{rid}_{command}.json")
    fp_path = os.path.join(paths.report_dir, "fingerprints.jsonl")
    rpaths: dict[str, str] = {
        "report_dir": paths.report_dir,
        "latest": latest_path,
        "history": history_path,
        "fingerprints": fp_path,
    }
    if compat:
        rpaths["compat"] = os.path.join(paths.report_dir, "compat_report.json")
        rpaths["compat_history"] = os.path.join(history_dir, f"{rid}_compat.json")
    report["report_paths"] = rpaths

    _atomic_write_json(latest_path, report)
    _atomic_write_json(history_path, report)
    if compat:
        doc = build_compat_doc(report)
        _atomic_write_json(rpaths["compat"], doc)
        _atomic_write_json(rpaths["compat_history"], doc)

    fp = report.get("fingerprint") or {}
    dll = fp.get("dll") or {}
    client = fp.get("client") or {}
    server_cfg = fp.get("server_config") or {}
    sync_state = fp.get("sync_state") or {}
    remote_snap = fp.get("remote_snapshot") or {}
    line = {
        "schema_version": 1,
        "recorded_at": now_iso(),
        "run_id": rid,
        "command": command,
        "result": report.get("result"),
        "exit_code": report.get("exit_code"),
        "fingerprint_id": fp.get("fingerprint_id") or "",
        "app_version": fp.get("app_version") or "",
        "dll_hash8": dll.get("hash8") or "",
        "dll_status": dll.get("status") or "",
        "client_version": client.get("manifest_version") or client.get("server_version") or "",
        "bundle_version": server_cfg.get("bundle_version") or "",
        "gamedata_version": server_cfg.get("gamedata_version") or "",
        "sync_state_present": bool(sync_state.get("present")),
        "sync_state_updated_at": sync_state.get("updated_at") or "",
        "remote_client_version": remote_snap.get("client_version") or "",
        "remote_bundle_version": remote_snap.get("bundle_version") or "",
        "remote_gamedata_version": remote_snap.get("gamedata_version") or "",
    }
    with open(fp_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    return rpaths


def _write_report_safe(paths: ProjectPaths, report: dict, *, compat: bool, emit=None) -> None:
    try:
        write_report(paths, report, compat=compat)
    except Exception as exc:  # noqa: BLE001 - 报告失败不能掩盖已完成的回滚/同步状态
        report["report_error"] = f"{type(exc).__name__}: {exc}"
        if emit is not None:
            try:
                emit(f"[warn] 写入报告失败：{exc}")
            except Exception:
                pass


def _extract_snapshot_from_report(data: dict) -> Optional[dict]:
    fp = data.get("fingerprint") if isinstance(data.get("fingerprint"), dict) else {}
    remote = fp.get("remote_snapshot") if isinstance(fp.get("remote_snapshot"), dict) else {}
    if not remote:
        rem = data.get("remote") if isinstance(data.get("remote"), dict) else {}
        if rem.get("available") and isinstance(rem.get("remote"), dict):
            remote = rem.get("remote") or {}
    client = str(remote.get("client_version") or "")
    bundle = str(remote.get("bundle_version") or "")
    gamedata = str(remote.get("gamedata_version") or "")
    if not (client or bundle or gamedata):
        return None
    return {
        "generated_at": str(data.get("generated_at") or ""),
        "last_online_check_at": str(data.get("generated_at") or ""),
        "command": str(data.get("command") or ""),
        "result": str(data.get("result") or ""),
        "remote_client_version": client,
        "remote_bundle_version": bundle,
        "remote_gamedata_version": gamedata,
        "fingerprint_id": str(fp.get("fingerprint_id") or ""),
        "dll_hash8": str((fp.get("dll") or {}).get("hash8") or ""),
    }


def load_snapshot(paths: ProjectPaths) -> dict:
    """离线时展示最近一次包含远端版本的本地报告快照（只读；不联网）。"""
    snap: dict[str, Any] = {
        "source": "none",
        "path": os.path.join(paths.report_dir, "latest_report.json"),
        "generated_at": "",
        "last_online_check_at": "",
        "command": "",
        "result": "",
        "remote_client_version": "",
        "remote_bundle_version": "",
        "remote_gamedata_version": "",
        "fingerprint_id": "",
        "dll_hash8": "",
        "note": "离线，使用本地快照",
    }
    candidates: list[str] = []
    lp = os.path.join(paths.report_dir, "latest_report.json")
    if os.path.isfile(lp):
        candidates.append(lp)
    hist = os.path.join(paths.report_dir, "history")
    if os.path.isdir(hist):
        try:
            files = [
                os.path.join(hist, f)
                for f in os.listdir(hist)
                if f.endswith(".json") and "_compat" not in f
            ]
            files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            candidates.extend(files[:30])
        except OSError:
            pass
    latest_data: Optional[dict] = None
    for idx, path in enumerate(candidates):
        data, _ = _read_json(path)
        if not isinstance(data, dict):
            continue
        if idx == 0:
            latest_data = data
        extracted = _extract_snapshot_from_report(data)
        if extracted:
            snap.update(extracted)
            snap["source"] = "latest_report.json" if idx == 0 else "history"
            snap["path"] = path
            snap["last_report_at"] = str((latest_data or data).get("generated_at") or "")
            snap["note"] = "离线，使用本地快照（非实时；来源为最近一次包含远端版本记录的报告）。"
            return snap
    if latest_data is not None:
        snap.update(
            {
                "generated_at": str(latest_data.get("generated_at") or ""),
                "last_report_at": str(latest_data.get("generated_at") or ""),
                "command": str(latest_data.get("command") or ""),
                "result": str(latest_data.get("result") or ""),
                "source": "latest_report_without_remote",
                "note": "离线，使用本地快照：历史报告中没有远端版本记录，仅能展示本地状态。",
            }
        )
    else:
        snap["note"] = "离线，使用本地快照：尚无历史报告，仅能展示本地状态。"
    return snap


def _snapshot_bits(snap: dict) -> str:
    if not snap:
        return ""
    client = snap.get("remote_client_version") or ""
    bundle = snap.get("remote_bundle_version") or ""
    gamedata = snap.get("remote_gamedata_version") or ""
    if not (client or bundle or gamedata):
        return ""
    when = snap.get("last_online_check_at") or snap.get("generated_at") or "?"
    return f"（最近远端快照 @ {when}: client={client or '?'}, bundle={bundle or '?'}, gamedata={gamedata or '?'}）"


# ---------------------------------------------------------------------------
# 命令实现
# ---------------------------------------------------------------------------
def cmd_status(paths: ProjectPaths, opts: Optional[Options] = None, *, emit=None) -> tuple[int, dict]:
    """只读：本地版本、DLL 守卫、最近远端快照、备份与报告索引。不联网、不写文件。"""
    opts = opts or Options()
    report = new_report("status", paths, dry_run=opts.dry_run)
    try:
        local = load_local_state(paths)
        report["local"] = local
        compat = evaluate_compatibility(local, None, offline=False)
        report["compatibility"] = compat
        report["fingerprint"] = build_fingerprint(local, None)
        report["snapshot"] = load_snapshot(paths)
        backups = list_backups(paths.backup_dir)
        valid = [b for b in backups if b["valid"]]
        report["backups"] = {
            "dir": paths.backup_dir,
            "count": len(valid),
            "invalid": len(backups) - len(valid),
            "latest": (
                {
                    "id": valid[0]["id"],
                    "created_at": valid[0]["created_at"],
                    "reason": valid[0]["reason"],
                    "entries": valid[0]["entries"],
                }
                if valid
                else None
            ),
        }
        latest = os.path.join(paths.report_dir, "latest_report.json")
        compat_path = os.path.join(paths.report_dir, "compat_report.json")
        fp_path = os.path.join(paths.report_dir, "fingerprints.jsonl")
        report["reports"] = {
            "dir": paths.report_dir,
            "latest": latest if os.path.isfile(latest) else "",
            "compat_report": compat_path if os.path.isfile(compat_path) else "",
            "fingerprints": fp_path if os.path.isfile(fp_path) else "",
        }
        if compat["status"] == "compatible":
            report["result"] = "ok"
            report["exit_code"] = EXIT_OK
            report["summary"] = "本地状态兼容：DLL 命中基线与补丁哈希，manifest 与 server.json 版本一致。"
            report["next_steps"] = ["运行 check 探测官服是否有热更；运行 apply 进行同步（默认在线校验，先备份）。"]
        else:
            report["result"] = "blocked"
            report["exit_code"] = EXIT_INCOMPATIBLE
            report["summary"] = "本地兼容性守卫阻断：" + str((compat["reasons"][0] or {}).get("message") or "未知原因")
            report["next_steps"] = _next_steps_for_compat(compat)
        return report["exit_code"], report
    except Exception as exc:  # noqa: BLE001
        report["result"] = "error"
        report["exit_code"] = EXIT_ERROR
        report["summary"] = f"读取本地状态失败：{type(exc).__name__}: {exc}"
        return EXIT_ERROR, report


def _finish_check_or_apply_block(
    report: dict,
    compat: dict,
    *,
    prefix: str,
) -> int:
    report["compatibility"] = compat
    report["result"] = "blocked"
    report["exit_code"] = EXIT_INCOMPATIBLE
    reason = (compat.get("reasons") or [{}])[0].get("message") or "未知原因"
    report["summary"] = prefix + str(reason)
    report["next_steps"] = _next_steps_for_compat(compat)
    return EXIT_INCOMPATIBLE


def cmd_check(
    paths: ProjectPaths,
    opts: Optional[Options] = None,
    *,
    runner: Optional[Runner] = None,
    emit=None,
) -> tuple[int, dict]:
    """只读探测：check_official_update.py（版本）+ 本地 DLL/版本守卫。默认不写任何文件；
    --save-report 时才写报告/兼容性报告/指纹。离线时降级并返回 4。"""
    opts = opts or Options()
    run = runner or run_subprocess
    report = new_report("check", paths, dry_run=opts.dry_run)
    log = _make_log(report, emit)
    try:
        local = load_local_state(paths)
        report["local"] = local
        local_compat = evaluate_compatibility(local, None, offline=False)
        report["fingerprint"] = build_fingerprint(local, None)
        if local_compat["status"] != "compatible":
            report["compatibility"] = local_compat
            report["remote"] = {"available": False, "skipped": True, "reason": "本地守卫已阻断，未进行官服探测"}
            code = _finish_check_or_apply_block(report, local_compat, prefix="兼容性守卫阻断（本地）：")
            if opts.save_report and not opts.dry_run:
                _write_report_safe(paths, report, compat=True, emit=emit)
            return code, report

        log("[check] 探测官服版本（只读，匿名公开接口）...")
        remote = probe_remote(paths, opts, run)
        report["remote"] = remote
        offline_mode = not remote.get("available")
        compat = evaluate_compatibility(local, remote, offline=offline_mode)
        report["compatibility"] = compat
        report["fingerprint"] = build_fingerprint(local, remote)
        hotfix = compute_hotfix_availability(local, remote)
        report["hotfix"] = hotfix
        for w in hotfix.get("warnings") or []:
            report["warnings"].append(w)

        if offline_mode:
            report["snapshot"] = load_snapshot(paths)
            report["result"] = "offline"
            report["exit_code"] = EXIT_OFFLINE
            snap = report["snapshot"]
            report["summary"] = (
                "离线，使用本地快照：无法连接官服版本接口，远端版本未知；本地守卫结果为兼容。"
                + _snapshot_bits(snap)
            )
            report["next_steps"] = [
                "恢复网络后重新运行 check；离线时只显示本地快照与本地守卫结果。",
                "待网络恢复后运行 apply（默认在线校验）；离线同步需显式 --allow-offline，且不会验证远端版本。",
            ]
            report["warnings"].append(
                {
                    "code": "offline_degraded",
                    "severity": "warn",
                    "message": "离线，使用本地快照",
                    "error": str(remote.get("error") or ""),
                    "snapshot_source": snap.get("source"),
                }
            )
            if opts.save_report and not opts.dry_run:
                _write_report_safe(paths, report, compat=True, emit=emit)
            return EXIT_OFFLINE, report

        if compat["status"] != "compatible":
            code = _finish_check_or_apply_block(report, compat, prefix="兼容性守卫阻断（远端）：")
            if opts.save_report and not opts.dry_run:
                _write_report_safe(paths, report, compat=True, emit=emit)
            return code, report

        if hotfix["has_hotfix_update"]:
            report["result"] = "hotfix_available"
            report["exit_code"] = EXIT_UPDATE_AVAILABLE
            parts: list[str] = []
            if hotfix["has_bundle_update"]:
                parts.append(f"bundle {hotfix['local_bundle_version']} -> {hotfix['remote_bundle_version']}")
            if hotfix["has_gamedata_update"]:
                parts.append(f"gamedata {hotfix['local_gamedata_version']} -> {hotfix['remote_gamedata_version']}")
            report["summary"] = "发现官服热更（客户端版本一致，DLL 守卫通过）：" + "，".join(parts) + "。可运行 apply 自动同步。"
            report["next_steps"] = [
                "运行 python server/tools/update_from_official.py apply（会先备份、只读预检，再调用现有 sync_official_hotfix.py）。",
                "同步只读取本机官服缓存/BD2Trace；若 apply 预检未发现待同步内容，请先在官服模式启动一次完成下载，再切回自建服。",
            ]
        else:
            report["result"] = "up_to_date"
            report["exit_code"] = EXIT_OK
            report["summary"] = "本地已是最新：客户端版本一致、DLL 守卫通过、官服未返回更高热更版本。"
            report["next_steps"] = ["无需操作。官服发布新版本后可重新运行 check/apply。"]
        if opts.save_report and not opts.dry_run:
            _write_report_safe(paths, report, compat=True, emit=emit)
        return report["exit_code"], report
    except Exception as exc:  # noqa: BLE001
        report["result"] = "error"
        report["exit_code"] = EXIT_ERROR
        report["summary"] = f"check 未预期错误：{type(exc).__name__}: {exc}"
        return EXIT_ERROR, report


def cmd_apply(
    paths: ProjectPaths,
    opts: Optional[Options] = None,
    *,
    runner: Optional[Runner] = None,
    emit=None,
) -> tuple[int, dict]:
    """安全 apply 状态机（详见模块 docstring 与 docs/AUTO_UPDATE.md）。"""
    opts = opts or Options()
    run = runner or run_subprocess
    report = new_report("apply", paths, dry_run=opts.dry_run)
    log = _make_log(report, emit)

    def finish(code: int, result: str, summary: str, *, compat: bool = True) -> tuple[int, dict]:
        report["result"] = result
        report["exit_code"] = code
        report["summary"] = summary
        if not opts.dry_run:
            _write_report_safe(paths, report, compat=compat, emit=emit)
        return code, report

    try:
        # 0) 本地状态与本地守卫（不联网）
        local = load_local_state(paths)
        report["local"] = local
        before_fp = build_fingerprint(local, None)
        report["fingerprint"] = before_fp
        before_id = before_fp["fingerprint_id"]
        local_compat = evaluate_compatibility(local, None, offline=False)
        if local_compat["status"] != "compatible":
            log("[apply] 本地兼容性守卫阻断：未探测远端、未备份、未修改任何文件。")
            report["remote"] = {"available": False, "skipped": True, "reason": "本地守卫已阻断，未进行官服探测"}
            _finish_check_or_apply_block(report, local_compat, prefix="兼容性守卫阻断：")
            return finish(EXIT_INCOMPATIBLE, "blocked", report["summary"])

        # 1) 远端探测
        log("[apply] 探测官服版本（只读）...")
        remote = probe_remote(paths, opts, run)
        report["remote"] = remote
        offline_mode = not remote.get("available")

        if offline_mode and not opts.allow_offline:
            compat = evaluate_compatibility(local, remote, offline=True)
            report["compatibility"] = compat
            report["fingerprint"] = build_fingerprint(local, None)
            report["snapshot"] = load_snapshot(paths)
            log("[apply] 离线降级：未加 --allow-offline，拒绝修改任何状态。")
            report["next_steps"] = [
                "恢复网络后重试 apply。",
                "若确认本机官服缓存与 2.41.13 基线一致，可显式运行 apply --allow-offline（仍执行本地 DLL 守卫与 sync 自带守卫，但不会验证远端版本）。",
                "离线查看本地状态：status / doctor；已有历史远端快照见报告 snapshot。",
            ]
            report["warnings"].append(
                {
                    "code": "offline_refused",
                    "severity": "warn",
                    "message": "离线，使用本地快照；apply 未做任何修改。",
                    "error": str(remote.get("error") or ""),
                }
            )
            return finish(
                EXIT_OFFLINE,
                "offline",
                "离线，使用本地快照：无法确认官服版本，apply 未执行任何修改（未备份、未同步）。" + _snapshot_bits(report["snapshot"]),
            )

        compat = evaluate_compatibility(local, remote, offline=offline_mode)
        report["compatibility"] = compat
        report["fingerprint"] = build_fingerprint(local, remote if remote.get("available") else None)
        if compat["status"] != "compatible":
            log("[apply] 兼容性守卫阻断：未备份、未修改任何文件。")
            _finish_check_or_apply_block(report, compat, prefix="兼容性守卫阻断：")
            return finish(EXIT_INCOMPATIBLE, "blocked", report["summary"])

        if offline_mode:
            report["snapshot"] = load_snapshot(paths)
            report["warnings"].append(
                {
                    "code": "offline_allowed",
                    "severity": "warn",
                    "message": "离线降级（--allow-offline）：使用本地快照，未验证官服远端客户端版本；依赖本地 DLL 守卫与 sync 自带守卫。",
                }
            )
            log("[apply] 离线降级（--allow-offline）：继续使用本地快照与本地守卫。")

        hotfix = compute_hotfix_availability(local, remote)
        report["hotfix"] = hotfix
        for w in hotfix.get("warnings") or []:
            report["warnings"].append(w)
        remote_has_hotfix = bool(hotfix["has_hotfix_update"])
        sync_info: dict[str, Any] = {"preflight": None, "apply": None, "plan": None}
        report["sync"] = sync_info

        # 2) 只读预检（增量默认；--force/--sync-cache 跳过 no-op 短路）
        use_preflight = not (opts.force or opts.sync_cache)
        preflight_pending: Optional[bool] = None
        preflight_confirmed_noop = False
        if use_preflight:
            pre_cmd = build_sync_command(paths, check_only=True, skip_templates=opts.skip_templates)
            log(f"[apply] 只读预检：{' '.join(pre_cmd)}")
            pre = _run_sync(paths, pre_cmd, run, opts.sync_timeout, "preflight")
            sync_info["preflight"] = pre
            if pre.get("returncode") == 3:
                compat = _apply_upstream_guard_block(report, compat, str(pre.get("stdout_tail") or ""))
                report["compatibility"] = compat
                log("[apply] 上游 sync 预检返回 3：兼容性守卫阻断，未备份、未修改。")
                _finish_check_or_apply_block(report, compat, prefix="兼容性守卫阻断（上游 sync 返回 3）：")
                return finish(EXIT_INCOMPATIBLE, "blocked", report["summary"])
            if pre.get("returncode") != 0:
                detail = pre.get("error") or _first_line(str(pre.get("stdout_tail") or "") or str(pre.get("stderr_tail") or ""))
                report["next_steps"] = [
                    "直接运行现有脚本查看完整输出：python server/tools/sync_official_hotfix.py --check",
                    "修复同步环境/缓存后重试；本工具此时未备份、未修改任何状态。",
                ]
                log(f"[apply] 只读预检失败（returncode={pre.get('returncode')}）：{detail}")
                return finish(
                    EXIT_ERROR,
                    "error",
                    f"同步预检失败（returncode={pre.get('returncode')}），未备份、未修改：{detail or '未知错误'}",
                )
            preflight_pending = bool(pre.get("would_sync"))
            preflight_confirmed_noop = bool(pre.get("noop_confirmed"))
        else:
            log("[apply] 检测到 --force/--sync-cache：跳过 no-op 短路，将先备份再直接同步。")

        # 3) dry-run：只输出计划，不写任何文件
        if opts.dry_run:
            plan_cmd = build_sync_command(
                paths,
                force=opts.force,
                sync_cache=opts.sync_cache,
                skip_templates=opts.skip_templates,
                restart_server=opts.restart_server,
            )
            would_sync = (
                True
                if not use_preflight
                else bool(preflight_pending or remote_has_hotfix or not preflight_confirmed_noop)
            )
            report["plan"] = {
                "would_sync": would_sync,
                "would_backup": would_sync,
                "sync_command": plan_cmd,
                "preflight_pending": preflight_pending,
                "remote_has_hotfix": remote_has_hotfix,
                "force": bool(opts.force),
                "sync_cache": bool(opts.sync_cache),
            }
            sync_info["plan"] = plan_cmd
            if would_sync:
                summary = "演练完成：未写入任何文件；检测到待同步内容或强制同步参数，实际 apply 将先备份关键状态，再调用现有热更同步。"
            else:
                summary = "演练完成：未写入任何文件；预检未发现待同步内容，实际 apply 将直接 no-op（不创建备份）。"
            log("[apply] " + summary)
            return finish(EXIT_OK, "dry_run", summary, compat=False)

        # 4) no-op 短路（仅增量路径，且必须由上游输出明确确认“无需同步”）
        if use_preflight and not preflight_pending and not remote_has_hotfix and preflight_confirmed_noop:
            log("[apply] 预检确认无需同步且远端无热更：no-op（不备份、不修改）。")
            report["fingerprint"] = build_fingerprint(local, remote if remote.get("available") else None)
            report["compatibility"] = compat
            report["next_steps"] = ["无需操作。"]
            return finish(EXIT_OK, "noop", "本地已是最新：预检确认无需同步，未创建备份、未修改任何文件。")

        if use_preflight and not preflight_pending and not remote_has_hotfix and not preflight_confirmed_noop:
            log("[apply] 预检返回 0 但输出无法确认“已是最新/无需同步”（上游文案可能变化）：按保守策略继续备份并调用同步验证。")

        # 5) 备份关键状态（只备份白名单文件）
        log(f"[apply] 创建关键状态备份（id={report['run_id']}）...")
        try:
            backup = create_backup(paths, reason="apply", backup_id=report["run_id"])
        except Exception as exc:  # noqa: BLE001
            report["next_steps"] = [
                "检查备份目录权限/磁盘空间后重试。",
                f"备份目录：{paths.backup_dir}",
            ]
            log(f"[apply] 创建备份失败，已中止：{exc}")
            return finish(EXIT_ERROR, "error", f"创建备份失败，已中止（未调用同步）：{type(exc).__name__}: {exc}")
        report["backup"] = backup
        log(f"[apply] 备份完成：{len(backup['files'])} 个白名单条目 -> {backup['dir']}")

        # 6) 调用现有同步脚本（真正写入）
        apply_cmd = build_sync_command(
            paths,
            force=opts.force,
            sync_cache=opts.sync_cache,
            skip_templates=opts.skip_templates,
            restart_server=opts.restart_server,
        )
        log(f"[apply] 执行同步：{' '.join(apply_cmd)}")
        ap = _run_sync(paths, apply_cmd, run, opts.sync_timeout, "apply")
        sync_info["apply"] = ap

        if ap.get("returncode") == 0:
            post_local = load_local_state(paths)
            report["local"] = post_local
            post_fp = build_fingerprint(post_local, remote if remote.get("available") else None)
            report["fingerprint"] = post_fp
            post_compat = evaluate_compatibility(post_local, remote, offline=offline_mode)
            report["compatibility"] = post_compat
            changed = post_fp["fingerprint_id"] != before_id
            if post_compat["status"] != "compatible":
                report["warnings"].append(
                    {
                        "code": "post_apply_incompatible",
                        "severity": "warn",
                        "message": "同步完成后复检发现兼容性状态异常，请立即运行 doctor/check。",
                        "reasons": [r.get("code") for r in post_compat.get("reasons") or []],
                    }
                )
            if local.get("manifest", {}).get("sha256_file") != post_local.get("manifest", {}).get("sha256_file"):
                report["warnings"].append(
                    {
                        "code": "manifest_changed_during_sync",
                        "severity": "warn",
                        "message": "client/manifest.json 在同步期间发生变化；请核对外部进程修改。",
                    }
                )
            sc = post_fp["server_config"]
            if changed:
                report["next_steps"] = [
                    "如自建服务端正在运行，请重启以加载新配置/数据表（本工具默认不重启服务）：powershell -NoProfile -ExecutionPolicy Bypass -File server/server_ctrl.ps1 -Action restart",
                    "需要撤销时运行 update_from_official.py rollback（仅恢复白名单配置/清单，不恢复大体积缓存）。",
                    "仍建议按项目文档运行回归测试并在实机验证。",
                ]
                return finish(
                    EXIT_OK,
                    "applied",
                    f"同步完成：bundle={sc.get('bundle_version') or '?'}，gamedata={sc.get('gamedata_version') or '?'}；备份 id={backup['id']}。",
                )
            if remote_has_hotfix and preflight_pending is False:
                report["next_steps"] = [
                    "先在官服模式启动一次，让官服完成热更下载，关闭后再切回自建服并重试 apply。",
                    "仍无变化时运行 python server/tools/sync_official_hotfix.py --check 查看具体缺失项。",
                ]
                return finish(
                    EXIT_OK,
                    "noop",
                    "未产生改动：官服版本显示有热更，但本机官服缓存/抓包中没有可同步内容。",
                )
            report["next_steps"] = ["无需操作；如预期有更新，请检查本机官服缓存是否已下载新热更。"]
            return finish(EXIT_OK, "noop", "同步脚本执行成功，但未检测到状态变化（no-op）；备份保留在备份目录。")

        # 7) 失败路径：自动回滚关键状态并复核
        rc = ap.get("returncode")
        log(f"[apply] 同步失败（returncode={rc}），自动回滚关键状态文件...")
        try:
            rb = restore_backup(paths, backup["id"])
            report["auto_rollback"] = rb
        except Exception as exc:  # noqa: BLE001
            report["auto_rollback"] = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "backup_id": backup["id"],
                "verified": False,
                "note": "自动回滚失败，请立即人工检查备份与当前配置。",
            }
        post_local = load_local_state(paths)
        report["local"] = post_local
        report["fingerprint"] = build_fingerprint(post_local, remote if remote.get("available") else None)
        rollback_ok = bool((report.get("auto_rollback") or {}).get("verified"))
        if rc == 3:
            compat = _apply_upstream_guard_block(report, compat, str(ap.get("stdout_tail") or ap.get("stderr_tail") or ""))
            report["compatibility"] = compat
            report["next_steps"] = _next_steps_for_compat(compat)
            report["summary"] = (
                "兼容性守卫阻断（上游 sync 返回 3）："
                + str(compat["reasons"][-1].get("message") or "")
                + ("；关键状态已自动回滚并校验。" if rollback_ok else "；自动回滚未完全成功，请立即人工检查。")
            )
            return finish(EXIT_INCOMPATIBLE, "blocked", report["summary"])
        detail = ap.get("error") or _first_line(str(ap.get("stdout_tail") or "") or str(ap.get("stderr_tail") or "")) or "未知错误"
        report["next_steps"] = [
            "查看报告中的 sync.stdout_tail / sync.stderr_tail 与备份 id。",
            "确认服务端/游戏未运行造成的文件占用后重试；或运行 update_from_official.py rollback 手动回滚。",
            f"备份目录：{backup['dir']}",
        ]
        report["summary"] = (
            f"同步失败（returncode={rc}）：{detail}；"
            + ("已自动回滚关键状态并校验。" if rollback_ok else "自动回滚未完全成功，请立即检查备份与状态。")
        )
        return finish(EXIT_ERROR, "error", report["summary"])
    except Exception as exc:  # noqa: BLE001
        report["result"] = "error"
        report["exit_code"] = EXIT_ERROR
        report["summary"] = f"apply 未预期错误：{type(exc).__name__}: {exc}"
        if not opts.dry_run:
            _write_report_safe(paths, report, compat=False, emit=emit)
        return EXIT_ERROR, report


def cmd_rollback(paths: ProjectPaths, opts: Optional[Options] = None, *, emit=None) -> tuple[int, dict]:
    """回滚最近（或 --backup 指定）的本工具备份；仅白名单配置/清单；不触碰用户存档。"""
    opts = opts or Options()
    report = new_report("rollback", paths, dry_run=opts.dry_run)
    log = _make_log(report, emit)
    try:
        local = load_local_state(paths)
        report["local"] = local
        report["fingerprint"] = build_fingerprint(local, None)
        report["compatibility"] = evaluate_compatibility(local, None, offline=False)
        log(f"[rollback] 定位备份（--backup={opts.backup or 'latest'}）...")
        try:
            rb = restore_backup(paths, opts.backup or "", dry_run=opts.dry_run)
        except UpdateError as exc:
            report["result"] = "error"
            report["exit_code"] = EXIT_ERROR
            report["summary"] = f"回滚失败：{exc}"
            report["next_steps"] = [
                "预校验失败时不会改动任何文件；若在写入阶段失败，可能已恢复部分文件，请按报告核对目标文件。",
                f"备份目录：{paths.backup_dir}；可运行 status 查看可用备份。",
            ]
            if not opts.dry_run:
                _write_report_safe(paths, report, compat=True, emit=emit)
            return EXIT_ERROR, report
        report["rollback"] = rb
        post_local = load_local_state(paths)
        report["local"] = post_local
        report["fingerprint"] = build_fingerprint(post_local, None)
        report["compatibility"] = evaluate_compatibility(post_local, None, offline=False)
        report["next_steps"] = [
            "若自建服务端或游戏正在运行，请重启/重新切换以加载旧配置（本工具不停止、不重启服务）。",
            "回滚范围仅限关键配置/清单：热更缓存、analysis、BundleCache、CDN 镜像与 HKCU 注册表键不会回滚；需要还原用户存档/配置请用上游 baseline 快照，缓存/资源请重新同步或使用发行包备份。",
        ]
        if opts.dry_run:
            summary = (
                f"演练完成（未写入任何文件）：将回滚到备份 {rb['backup_id']}，"
                f"恢复 {len(rb['restored'])} 个文件、移除 {len(rb['removed'])} 个备份前不存在的文件。"
            )
            log("[rollback] " + summary)
            return finish_rollback(report, EXIT_OK, "dry_run", summary, paths, opts, emit)
        summary = (
            f"回滚完成：已从备份 {rb['backup_id']} 恢复 {len(rb['restored'])} 个文件、"
            f"移除 {len(rb['removed'])} 个备份前不存在的文件；回滚后哈希/JSON 校验通过，用户存档未被触碰。"
        )
        log("[rollback] " + summary)
        return finish_rollback(report, EXIT_OK, "rolled_back", summary, paths, opts, emit)
    except Exception as exc:  # noqa: BLE001
        report["result"] = "error"
        report["exit_code"] = EXIT_ERROR
        report["summary"] = f"rollback 未预期错误：{type(exc).__name__}: {exc}"
        if not opts.dry_run:
            _write_report_safe(paths, report, compat=True, emit=emit)
        return EXIT_ERROR, report


def finish_rollback(
    report: dict,
    code: int,
    result: str,
    summary: str,
    paths: ProjectPaths,
    opts: Options,
    emit,
) -> tuple[int, dict]:
    report["result"] = result
    report["exit_code"] = code
    report["summary"] = summary
    if not opts.dry_run:
        _write_report_safe(paths, report, compat=True, emit=emit)
    return code, report


def _doctor_next_steps(checks: list[dict]) -> list[str]:
    fail_ids = {c["id"] for c in checks if c["status"] == "fail"}
    steps: list[str] = []
    if fail_ids & {"client_dll", "manifest", "version_consistency"}:
        steps.append(
            "客户端 DLL/清单异常：不要运行 apply（兼容性守卫会返回 3）；确认游戏目录与客户端版本，"
            "必要时用 client/restore_original.ps1 校验/恢复；若客户端已升级，按人工适配流程处理。"
        )
    if "cdn_root" in fail_ids:
        steps.append("修正 server.json 中 cdn.root_dir 指向可用磁盘/目录（或准备对应盘符）后再 apply。")
    if "game_dir" in fail_ids:
        steps.append("通过 --game-dir 或设置 BD2_GAME_DIR / launcher/config.json 指定正确游戏目录。")
    if "pipeline_scripts" in fail_ids:
        steps.append("确认 server/tools 下的更新脚本完整（不要删除 check_official_update.py / sync_official_hotfix.py）。")
    if fail_ids & {"server_config", "sync_state"}:
        steps.append("修复 server/config/server.json 或删除损坏的 _sync_state.json 后重试。")
    if fail_ids & {"backup_dir", "report_dir"}:
        steps.append("检查备份/报告目录权限与磁盘空间后重试。")
    if "network" in fail_ids:
        steps.append("官服客户端已更新：停止使用旧补丁，按 docs/AUTO_UPDATE.md 的人工适配流程处理；apply 将被兼容性守卫拒绝（退出码 3）。")
    if not steps:
        steps.append("环境基本可用：可运行 check 探测官服版本，或 apply 执行同步（先备份）。")
    return steps


def cmd_doctor(
    paths: ProjectPaths,
    opts: Optional[Options] = None,
    *,
    runner: Optional[Runner] = None,
    emit=None,
) -> tuple[int, dict]:
    """只读环境体检；默认不联网，--online 才探测官服。有失败项返回 1，否则 0（警告不算失败）。"""
    opts = opts or Options()
    run = runner or run_subprocess
    report = new_report("doctor", paths, dry_run=opts.dry_run)
    report["online_checked"] = bool(opts.online)
    checks: list[dict] = []

    def add(cid: str, status: str, message: str, detail: Optional[dict] = None) -> None:
        item: dict[str, Any] = {"id": cid, "status": status, "message": message}
        if detail:
            item["detail"] = detail
        checks.append(item)

    try:
        local = load_local_state(paths)
        report["local"] = local

        if sys.version_info >= (3, 10):
            add("python_version", "pass", f"Python {platform.python_version()}（要求 3.10+）")
        else:
            add("python_version", "fail", f"Python {platform.python_version()} 过低（要求 3.10+）")

        missing_scripts = [p for p in (paths.check_script, paths.sync_script) if not os.path.isfile(p)]
        if missing_scripts:
            add("pipeline_scripts", "fail", "缺少更新管线脚本：" + "、".join(missing_scripts))
        else:
            add("pipeline_scripts", "pass", "check_official_update.py 与 sync_official_hotfix.py 均存在")

        if os.path.isfile(paths.version_file):
            add("app_version", "pass", f"自建服版本：{local.get('app_version') or '?'}")
        else:
            add("app_version", "warn", f"缺少 VERSION 文件：{paths.version_file}")

        mf = local["manifest"]
        if not mf["exists"]:
            add("manifest", "fail", f"缺少客户端基准清单：{mf['path']}")
        elif not mf["valid"]:
            add("manifest", "fail", f"manifest.json 解析失败：{mf['error']}")
        elif not mf["official_dll_hash8"]:
            add("manifest", "fail", "manifest.json 未记录 Assembly-CSharp.dll 的官方 sha256 基准。")
        elif not mf["patched_hash8"]:
            add(
                "manifest",
                "warn",
                f"manifest.json 未配置 current_patched；仅接受官方原版 DLL（官方基准 {mf['official_dll_hash8']}）。",
            )
        else:
            add(
                "manifest",
                "pass",
                f"manifest：client_version={mf['client_version'] or '?'}，官方 DLL={mf['official_dll_hash8']}，当前补丁={mf['patched_hash8']}",
            )

        srv = local["server"]
        if not srv["exists"]:
            add("server_config", "fail", f"缺少服务端配置：{srv['path']}")
        elif not srv["valid"]:
            add("server_config", "fail", f"server.json 解析失败：{srv['error']}")
        elif not (srv["client_version"] and srv["bundle_version"] and srv["gamedata_version"]):
            add("server_config", "fail", "server.json 缺少 market.client_version / cdn.version / cdn.gamedata_version。")
        else:
            add(
                "server_config",
                "pass",
                f"server.json：client={srv['client_version']}，bundle={srv['bundle_version']}，gamedata={srv['gamedata_version']}",
            )

        if mf["valid"] and srv["valid"] and mf["client_version"] and srv["client_version"]:
            if mf["client_version"] == srv["client_version"]:
                add("version_consistency", "pass", f"manifest 与 server.json 客户端版本一致：{mf['client_version']}")
            else:
                add(
                    "version_consistency",
                    "fail",
                    f"manifest.client_version={mf['client_version']} 与 server.json market.client_version={srv['client_version']} 不一致。",
                )
        else:
            add("version_consistency", "warn", "manifest/server.json 信息不完整，无法核对版本一致性。")

        if local.get("game_dir") and os.path.isdir(local["game_dir"]):
            add("game_dir", "pass", f"游戏目录（来源：{local.get('game_dir_source')}）：{local['game_dir']}")
        else:
            add(
                "game_dir",
                "fail",
                f"游戏目录不可用（来源：{local.get('game_dir_source')}）：{local.get('game_dir') or '未解析'}；可用 --game-dir 或 BD2_GAME_DIR 指定。",
            )

        dst = _dll_status(local)
        if dst["status"] == "patched":
            add("client_dll", "pass", f"Assembly-CSharp.dll 为当前补丁版 {dst['actual_hash8']}（与 current_patched 一致）。")
        elif dst["status"] == "official":
            add(
                "client_dll",
                "pass",
                f"Assembly-CSharp.dll 为官方原版 {dst['actual_hash8']}（与 manifest 一致；可运行 client/apply_private.ps1 打补丁）。",
            )
        elif dst["status"] == "changed":
            add(
                "client_dll",
                "fail",
                f"Assembly-CSharp.dll 已变化：实际 {dst['actual_hash8']}，期望 官方={dst['expected_official_hash8'] or '未配置'} / 补丁={dst['expected_patched_hash8'] or '未配置'}；apply 将返回 3。",
            )
        elif dst["status"] == "missing":
            add("client_dll", "fail", f"未找到 Assembly-CSharp.dll：{dst['path'] or '（无路径）'}；apply 将返回 3。")
        else:
            add("client_dll", "fail", "manifest 缺少 DLL 基准哈希，无法校验；apply 将返回 3。")

        ss = local["sync_state"]
        if not ss["exists"]:
            add("sync_state", "warn", f"尚未建立热更同步基线（{ss['path']} 不存在）；首次 apply 时会创建。")
        elif not ss["valid"]:
            add("sync_state", "fail", f"_sync_state.json 解析失败：{ss['error']}")
        else:
            diffs: list[str] = []
            if ss.get("bundle_version") and srv.get("bundle_version") and ss["bundle_version"] != srv["bundle_version"]:
                diffs.append(f"bundle {ss['bundle_version']} != server {srv['bundle_version']}")
            if ss.get("gamedata_version") and srv.get("gamedata_version") and ss["gamedata_version"] != srv["gamedata_version"]:
                diffs.append(f"gamedata {ss['gamedata_version']} != server {srv['gamedata_version']}")
            if diffs:
                add("sync_state", "warn", "同步状态与 server.json 版本不一致：" + "；".join(diffs) + "（可运行 apply 重新同步）。")
            else:
                add(
                    "sync_state",
                    "pass",
                    f"同步状态可用（updated_at={ss['updated_at'] or '?'}，bundle={ss['bundle_version'] or '?'}，gamedata={ss['gamedata_version'] or '?'}）。",
                )

        off_t = os.path.join(paths.root, "client", "state", "official", "Data", "t")
        off_addr = os.path.join(paths.root, "client", "state", "official", "com.unity.addressables")
        if os.path.isdir(off_t) and os.path.isdir(off_addr):
            add("official_cache", "pass", "本机官服缓存存在（client/state/official：Data/t 与 com.unity.addressables）。")
        else:
            missing_cache = [
                name
                for name, ok in (
                    ("client/state/official/Data/t", os.path.isdir(off_t)),
                    ("client/state/official/com.unity.addressables", os.path.isdir(off_addr)),
                )
                if not ok
            ]
            add(
                "official_cache",
                "warn",
                "官服缓存不完整，热更同步可能无内容可同步：" + "、".join(missing_cache) + "；请先在官服模式启动一次完成下载。",
            )

        cdn_root_raw = srv.get("cdn_root_dir") or ""
        cdn_root = _resolve_cdn_root_path(paths, cdn_root_raw)
        if not cdn_root:
            add("cdn_root", "warn", "server.json 未配置 cdn.root_dir，热更 Bundle 镜像目标未知。")
        else:
            root_abs = cdn_root
            drive, _ = os.path.splitdrive(root_abs)
            drive_root = (drive + os.sep) if drive else ""
            if drive_root and not os.path.isdir(drive_root):
                add(
                    "cdn_root",
                    "fail",
                    f"热更 Bundle 镜像根目录不可用：{cdn_root_raw}（解析为 {root_abs}，盘符 {drive} 不存在）；apply 在 BundleCDN 阶段会失败并自动回滚。请修正 server.json cdn.root_dir 或准备该盘。",
                )
            elif os.path.isdir(root_abs):
                add("cdn_root", "pass", f"热更 Bundle 镜像根目录存在：{root_abs}" + (f"（server.json 配置：{cdn_root_raw}）" if cdn_root_raw != root_abs else ""))
            else:
                add("cdn_root", "warn", f"热更 Bundle 镜像根目录尚不存在（首次同步会创建，需父路径可写）：{root_abs}")

        for cid, label, d in (("backup_dir", "备份目录", paths.backup_dir), ("report_dir", "报告目录", paths.report_dir)):
            if os.path.isdir(d):
                add(cid, "pass", f"{label}可用：{d}")
            else:
                anc = _nearest_existing_dir(d)
                if anc and os.access(anc, os.W_OK):
                    add(cid, "pass", f"{label}尚未创建，将在首次写入时创建：{d}")
                else:
                    add(cid, "fail", f"{label}不可写：{d}（最近的已存在目录：{anc or '无'}）")

        backups = list_backups(paths.backup_dir)
        valid_backups = [b for b in backups if b["valid"]]
        if not backups:
            add("backup_integrity", "warn", f"尚无备份（{paths.backup_dir}）；首次 apply 时自动创建。")
        elif valid_backups:
            add(
                "backup_integrity",
                "pass",
                f"备份数量 {len(valid_backups)}，最近备份：{valid_backups[0]['id']}（{valid_backups[0]['created_at'] or '?'}）。",
            )
        else:
            add("backup_integrity", "fail", "备份目录存在但没有任何有效备份清单。")

        add("user_save_isolation", "pass", "备份/回滚白名单仅含 4 个配置/清单文件，不包含 server/state/** 用户存档；回滚不会触碰存档。")

        remote: Optional[dict] = None
        if opts.online:
            remote = probe_remote(paths, opts, run)
            report["remote"] = remote
            if remote.get("available"):
                rr = remote.get("remote") or {}
                rc = str(rr.get("client_version") or "")
                local_ver = str(mf.get("client_version") or srv.get("client_version") or "")
                cmp = _version_compare(rc, local_ver) if (rc and local_ver) else None
                if rc and local_ver and cmp == 0:
                    add(
                        "network",
                        "pass",
                        f"官服探测成功：client={rc}，bundle={rr.get('bundle_version') or '?'}，gamedata={rr.get('gamedata_version') or '?'}。",
                    )
                elif cmp is not None and cmp > 0:
                    add("network", "fail", f"官服客户端已升至 {rc}（本地适配 {local_ver}）；apply 将返回 3。")
                elif cmp is not None and cmp < 0:
                    add("network", "warn", f"官服客户端版本 {rc} 低于本地基线 {local_ver}，请人工确认。")
                elif not rc:
                    add("network", "warn", "官服探测成功但未返回客户端版本。")
                else:
                    add("network", "pass", f"官服探测成功（client={rc or '?'}）。")
            else:
                add("network", "warn", "官服版本接口不可达（离线降级）：" + _first_line(str(remote.get("error") or "网络不可用")))
        else:
            add("network", "skip", "未联网体检（默认离线；加 --online 可探测官服版本）。")

        compat = evaluate_compatibility(local, remote, offline=not bool(remote and remote.get("available")))
        report["compatibility"] = compat
        report["fingerprint"] = build_fingerprint(local, remote if (remote and remote.get("available")) else None)
        report["checks"] = checks
        fail_n = sum(1 for c in checks if c["status"] == "fail")
        warn_n = sum(1 for c in checks if c["status"] == "warn")
        pass_n = sum(1 for c in checks if c["status"] == "pass")
        skip_n = sum(1 for c in checks if c["status"] == "skip")
        report["result"] = "healthy" if fail_n == 0 else "unhealthy"
        report["exit_code"] = EXIT_OK if fail_n == 0 else EXIT_ERROR
        report["summary"] = (
            f"体检完成：通过 {pass_n}，警告 {warn_n}，失败 {fail_n}，跳过 {skip_n}。"
            + (" 未发现阻断项。" if fail_n == 0 else " 存在阻断/失败项，apply 可能失败或被守卫拒绝。")
        )
        report["next_steps"] = _doctor_next_steps(checks)
        return report["exit_code"], report
    except Exception as exc:  # noqa: BLE001
        report["result"] = "error"
        report["exit_code"] = EXIT_ERROR
        report["summary"] = f"doctor 未预期错误：{type(exc).__name__}: {exc}"
        report["checks"] = checks
        return EXIT_ERROR, report


# ---------------------------------------------------------------------------
# 中文人类输出
# ---------------------------------------------------------------------------
def _render_compat(compat: Optional[dict]) -> list[str]:
    if not compat:
        return ["兼容性: 未知"]
    if compat.get("status") == "compatible":
        return ["兼容性: 通过（DLL 与版本基线一致）"]
    lines = ["兼容性: 阻断"]
    for r in compat.get("reasons") or []:
        lines.append(f"  - [{r.get('code')}] {r.get('message')}")
    return lines


def _render_next_steps(report: dict) -> list[str]:
    steps = report.get("next_steps") or []
    if not steps:
        return []
    out = ["下一步:"]
    out.extend(f"  - {s}" for s in steps)
    return out


def render_report(report: dict) -> str:
    """把报告渲染为中文人类可读文本；--json 模式不会调用此函数。"""
    cmd = str(report.get("command") or "")
    titles = {
        "status": "本地状态",
        "check": "官服版本检查",
        "apply": "热更同步",
        "rollback": "回滚",
        "doctor": "环境体检",
    }
    lines: list[str] = [f"=== BD2 原版更新跟随 / {titles.get(cmd, cmd)}（{cmd}） ==="]
    lines.append(f"结果: {report.get('result')}  (exit={report.get('exit_code')})")
    if report.get("summary"):
        lines.append(str(report["summary"]))
    fp = report.get("fingerprint") or {}
    compat = report.get("compatibility") or {}
    local = report.get("local") or {}
    mf = local.get("manifest") or {}
    srv = local.get("server") or {}
    ss = local.get("sync_state") or {}
    dst = compat.get("dll") or fp.get("dll") or {}
    if dst:
        expected = f"官方={dst.get('expected_official_hash8') or '未配置'} / 补丁={dst.get('expected_patched_hash8') or '未配置'}"
        lines.append(
            f"DLL: {dst.get('actual_hash8') or '未找到'} [{dst.get('status') or '?'}] 期望 {expected}"
        )
    if fp:
        lines.append(
            f"客户端: manifest={fp.get('client', {}).get('manifest_version') or '?'} / server.json={fp.get('client', {}).get('server_version') or '?'}"
            f" / 官服快照={fp.get('client', {}).get('remote_version') or '无'}"
        )
        sc = fp.get("server_config") or {}
        lines.append(
            f"本地同步: bundle={sc.get('bundle_version') or '?'}，gamedata={sc.get('gamedata_version') or '?'}，"
            f"_sync_state={'存在' if (fp.get('sync_state') or {}).get('present') else '缺失'}"
            f"（updated_at={(fp.get('sync_state') or {}).get('updated_at') or '?'}）"
        )
        lines.append(f"回归指纹: {fp.get('fingerprint_id') or '?'}")
        lines.append(f"游戏目录: {report.get('game_dir') or '未解析'}（来源：{report.get('game_dir_source') or '?'}）")

    if cmd == "status":
        snap = report.get("snapshot") or {}
        if snap.get("remote_client_version") or snap.get("remote_bundle_version"):
            lines.append(
                f"最近远端快照（本地记录，非实时）: @ {snap.get('last_online_check_at') or snap.get('generated_at')} "
                f"client={snap.get('remote_client_version') or '?'} bundle={snap.get('remote_bundle_version') or '?'} gamedata={snap.get('remote_gamedata_version') or '?'}"
            )
        else:
            lines.append("最近远端快照: 无（运行 check 后可生成）")
        lines.extend(_render_compat(compat))
        bk = report.get("backups") or {}
        if bk.get("latest"):
            lines.append(f"最近备份: {bk['latest']['id']}（{bk['latest']['created_at'] or '?'}，{bk['latest']['entries']} 个条目）；共 {bk.get('count', 0)} 个有效备份")
        else:
            lines.append(f"备份: 暂无（{bk.get('dir') or ''}）")
        rp = report.get("reports") or {}
        lines.append(f"报告目录: {rp.get('dir') or ''}（latest={'有' if rp.get('latest') else '无'}，compat={'有' if rp.get('compat_report') else '无'}）")

    elif cmd == "check":
        remote = report.get("remote") or {}
        if remote.get("available"):
            rr = remote.get("remote") or {}
            lines.append(
                f"官服远端: client={rr.get('client_version') or '?'} bundle={rr.get('bundle_version') or '?'} gamedata={rr.get('gamedata_version') or '?'}"
                f"（maintenance={rr.get('maintenance_type')}，connect={rr.get('connect_type')}）"
            )
        else:
            lines.append("官服远端: 不可用（" + str(remote.get("error") or remote.get("reason") or "离线") + "）")
        lines.extend(_render_compat(compat))
        snap = report.get("snapshot") or {}
        if snap:
            lines.append(f"本地快照: {snap.get('note') or ''}")
            if snap.get("remote_client_version") or snap.get("remote_bundle_version"):
                lines.append(
                    f"  快照版本: client={snap.get('remote_client_version') or '?'} bundle={snap.get('remote_bundle_version') or '?'} gamedata={snap.get('remote_gamedata_version') or '?'}"
                )
        hf = report.get("hotfix") or {}
        if hf and remote.get("available"):
            lines.append(
                f"热更判断: bundle={'有更新' if hf.get('has_bundle_update') else '无'}，gamedata={'有更新' if hf.get('has_gamedata_update') else '无'}"
            )

    elif cmd == "apply":
        lines.extend(_render_compat(compat))
        sync = report.get("sync") or {}
        pre = sync.get("preflight")
        if pre:
            lines.append(
                f"预检 sync --check: returncode={pre.get('returncode')}，would_sync={pre.get('would_sync')}"
                + (f"，错误={pre.get('error')}" if pre.get("error") else "")
            )
        ap = sync.get("apply")
        if ap:
            lines.append(f"同步执行: returncode={ap.get('returncode')}，耗时={ap.get('duration_seconds')}s" + (f"，错误={ap.get('error')}" if ap.get("error") else ""))
            tail = (ap.get("stdout_tail") or "").strip()
            if tail:
                lines.append("同步输出（尾部）:")
                tail_lines = tail.splitlines()
                for ln in tail_lines[-20:]:
                    lines.append("  " + ln)
            err_tail = (ap.get("stderr_tail") or "").strip()
            if err_tail:
                lines.append("同步 stderr（尾部）:")
                for ln in err_tail.splitlines()[-10:]:
                    lines.append("  " + ln)
        if report.get("plan"):
            pl = report["plan"]
            lines.append(
                f"演练计划: would_sync={pl.get('would_sync')}，would_backup={pl.get('would_backup')}，"
                f"同步命令={' '.join(pl.get('sync_command') or [])}"
            )
        bk = report.get("backup")
        if bk:
            files = "、".join(f"{f['relpath']}{'(存在)' if f['existed'] else '(新建)'}" for f in bk.get("files") or [])
            lines.append(f"备份: {bk.get('id')} -> {bk.get('dir')}；{files}")
        rb = report.get("auto_rollback")
        if rb:
            if rb.get("verified"):
                lines.append(
                    f"自动回滚: 成功并校验（恢复 {len(rb.get('restored') or [])} 个，移除 {len(rb.get('removed') or [])} 个）"
                )
            else:
                lines.append(f"自动回滚: 未完全成功（{rb.get('error') or '未知'}）；请立即检查备份 {rb.get('backup_id')}")

    elif cmd == "rollback":
        rb = report.get("rollback") or {}
        if rb:
            lines.append(f"备份: {rb.get('backup_id')}（{rb.get('backup_dir')}，created_at={rb.get('created_at') or '?'}）")
            lines.append(f"恢复: {', '.join(rb.get('restored') or []) or '无'}")
            lines.append(f"移除（备份前不存在）: {', '.join(rb.get('removed') or []) or '无'}")
            if not rb.get("dry_run"):
                lines.append("校验: " + ("通过（哈希与 JSON 复核）" if rb.get("verified") else "未通过"))
            lines.append("用户存档: 未触碰（server/state/** 不在备份/回滚白名单）")
        lines.extend(_render_compat(compat))

    elif cmd == "doctor":
        icons = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
        for c in report.get("checks") or []:
            lines.append(f"  [{icons.get(c.get('status'), '?')}] {c.get('id')}: {c.get('message')}")
        rp = report.get("remote")
        if report.get("online_checked") and isinstance(rp, dict) and not rp.get("available"):
            lines.append("  （--online 探测失败，已按离线降级处理）")

    warnings = report.get("warnings") or []
    if warnings:
        lines.append("提示:")
        for w in warnings:
            lines.append(f"  - [{w.get('code')}] {w.get('message')}" + (f"：{w.get('error')}" if w.get("error") else ""))

    lines.extend(_render_next_steps(report))
    rp2 = report.get("report_paths") or {}
    if rp2:
        lines.append("报告文件:")
        if rp2.get("latest"):
            lines.append(f"  - 最新: {rp2['latest']}")
        if rp2.get("compat"):
            lines.append(f"  - 兼容性报告: {rp2['compat']}")
        if rp2.get("fingerprints"):
            lines.append(f"  - 指纹日志: {rp2['fingerprints']}")
    if report.get("report_error"):
        lines.append(f"[warn] 报告写入失败: {report['report_error']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
class _ArgumentParser(argparse.ArgumentParser):
    """参数错误统一退出码 1（避免与 check 的“有更新”退出码 2 混淆）。"""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: 参数错误: {message}\n")


def _add_common_options(p: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    def _d(value: Any) -> Any:
        return argparse.SUPPRESS if suppress else value

    p.add_argument("--json", dest="json_output", action="store_true", default=_d(False), help="输出机器可读 JSON（stdout 仅 JSON）")
    p.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=_d(False),
        help="演练模式：不写任何文件（apply 只读预检；rollback 只校验；check/status/doctor 本身只读）",
    )
    p.add_argument("--root", default=_d(""), help="项目根目录（默认：脚本所在项目，或 BD2_UPDATE_ROOT）")
    p.add_argument("--game-dir", default=_d(""), help="游戏目录（覆盖 BD2_GAME_DIR / launcher/config.json / manifest）")
    p.add_argument("--report-dir", default=_d(""), help="报告目录（默认：<root>/server/logs/update_from_official，或 BD2_UPDATE_REPORT_DIR）")
    p.add_argument("--backup-dir", default=_d(""), help="备份目录（默认：<root>/backups/update_from_official，或 BD2_UPDATE_BACKUP_DIR）")


def build_parser() -> argparse.ArgumentParser:
    ap = _ArgumentParser(
        prog="update_from_official.py",
        description="BrownDust2 原版更新跟随统一入口：只读探测 + 兼容性守卫 + 可回滚热更同步（当前基线 PC 2.41.13）。",
        epilog=(
            "退出码: 0 成功/无需操作 | 1 一般错误 | 2 check 发现可用热更 | 3 兼容性守卫阻断 | 4 离线降级。\n"
            "示例:\n"
            "  python server/tools/update_from_official.py status\n"
            "  python server/tools/update_from_official.py check --json\n"
            "  python server/tools/update_from_official.py apply --dry-run\n"
            "  python server/tools/update_from_official.py apply\n"
            "  python server/tools/update_from_official.py rollback\n"
            "  python server/tools/update_from_official.py doctor --online\n"
            "详细边界与排障见 docs/AUTO_UPDATE.md。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {TOOL_VERSION}")
    _add_common_options(ap)
    sub = ap.add_subparsers(dest="command", metavar="{status,check,apply,rollback,doctor}", required=True)

    sp = sub.add_parser("status", help="显示本地版本、DLL 守卫、最近快照、备份与报告（只读、不联网）")
    _add_common_options(sp, suppress=True)

    sp = sub.add_parser("check", help="探测官服版本并与本地基线对比（只读；离线自动降级；发现热更退出 2）")
    _add_common_options(sp, suppress=True)
    sp.add_argument("--base-url", default="", help="官服版本接口覆盖（默认 https://mt.bd2.pmang.cloud，或 BD2_OFFICIAL_CHECK_URL）")
    sp.add_argument("--timeout", type=float, default=DEFAULT_PROBE_TIMEOUT, help=f"官服探测超时秒数（默认 {DEFAULT_PROBE_TIMEOUT:g}）")
    sp.add_argument("--offline", action="store_true", help="不联网，仅使用本地快照（check 返回 4）")
    sp.add_argument("--save-report", action="store_true", help="把本次检查报告/兼容性报告/指纹写入报告目录（默认不写）")

    sp = sub.add_parser("apply", help="安全同步热更：守卫 → 预检 → 备份 → 调用现有 sync → 校验/报告（失败自动回滚）")
    _add_common_options(sp, suppress=True)
    sp.add_argument("--base-url", default="", help="官服版本接口覆盖（默认 https://mt.bd2.pmang.cloud，或 BD2_OFFICIAL_CHECK_URL）")
    sp.add_argument("--timeout", type=float, default=DEFAULT_PROBE_TIMEOUT, help=f"官服探测超时秒数（默认 {DEFAULT_PROBE_TIMEOUT:g}）")
    sp.add_argument("--sync-timeout", type=float, default=DEFAULT_SYNC_TIMEOUT, help=f"同步子进程超时秒数（默认 {DEFAULT_SYNC_TIMEOUT:g}）")
    sp.add_argument("--offline", action="store_true", help="不探测官服（需同时 --allow-offline 才会实际同步；否则返回 4）")
    sp.add_argument("--allow-offline", action="store_true", help="离线时继续（仅本地 DLL 守卫 + 上游 sync 守卫；不验证远端版本，报告标注）")
    sp.add_argument("--force", action="store_true", help="透传 --force 给现有 sync（跳过 no-op 预检、强制全量重解包/重打包）")
    sp.add_argument("--sync-cache", action="store_true", help="透传 --sync-cache 给现有 sync（强制重扫并硬链去重 BundleCache）")
    sp.add_argument("--skip-templates", action="store_true", help="透传 --skip-templates 给现有 sync（跳过运营模板同步）")
    sp.add_argument(
        "--restart-server",
        action="store_true",
        help="透传 --restart-server 给现有 sync（默认不重启任何服务；仅当 443 正监听且有 gd/cdn/templates 变更时由现有脚本重启）",
    )

    sp = sub.add_parser("rollback", help="回滚最近/指定备份（仅关键配置/清单；先校验再写入；不触碰用户存档）")
    _add_common_options(sp, suppress=True)
    sp.add_argument("--backup", default="", help="备份 id 或备份目录路径（默认最近的有效备份）")

    sp = sub.add_parser("doctor", help="只读环境体检（默认不联网；--online 才探测官服；有失败项退出 1）")
    _add_common_options(sp, suppress=True)
    sp.add_argument("--online", action="store_true", help="额外探测官服版本（默认不联网）")
    sp.add_argument("--base-url", default="", help="官服版本接口覆盖（仅在 --online 时使用）")
    sp.add_argument("--timeout", type=float, default=DEFAULT_PROBE_TIMEOUT, help=f"官服探测超时秒数（默认 {DEFAULT_PROBE_TIMEOUT:g}）")

    return ap


def options_from_namespace(ns: argparse.Namespace) -> Options:
    def val(name: str, default: Any = False) -> Any:
        return getattr(ns, name, default)

    return Options(
        json_output=bool(val("json_output", False)),
        dry_run=bool(val("dry_run", False)),
        root=str(val("root", "") or ""),
        game_dir=str(val("game_dir", "") or ""),
        report_dir=str(val("report_dir", "") or ""),
        backup_dir=str(val("backup_dir", "") or ""),
        base_url=str(val("base_url", "") or ""),
        timeout=float(val("timeout", DEFAULT_PROBE_TIMEOUT) or DEFAULT_PROBE_TIMEOUT),
        sync_timeout=float(val("sync_timeout", DEFAULT_SYNC_TIMEOUT) or DEFAULT_SYNC_TIMEOUT),
        offline=bool(val("offline", False)),
        allow_offline=bool(val("allow_offline", False)),
        force=bool(val("force", False)),
        sync_cache=bool(val("sync_cache", False)),
        skip_templates=bool(val("skip_templates", False)),
        restart_server=bool(val("restart_server", False)),
        save_report=bool(val("save_report", False)),
        backup=str(val("backup", "") or ""),
        online=bool(val("online", False)),
    )


def main(argv: Optional[list[str]] = None, runner: Optional[Runner] = None) -> int:
    """CLI 入口；runner 可注入（测试传假 runner 即完全离线，不会启动真实子进程）。"""
    args = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    ns = parser.parse_args(args)
    opts = options_from_namespace(ns)
    command = str(getattr(ns, "command", "") or "")
    try:
        paths = build_paths(
            root=opts.root,
            game_dir=opts.game_dir,
            report_dir=opts.report_dir,
            backup_dir=opts.backup_dir,
        )
    except Exception as exc:  # noqa: BLE001
        msg = f"初始化路径失败：{type(exc).__name__}: {exc}"
        if opts.json_output:
            print(
                json.dumps(
                    {
                        "schema_version": REPORT_SCHEMA_VERSION,
                        "tool": TOOL_NAME,
                        "tool_version": TOOL_VERSION,
                        "command": command,
                        "result": "error",
                        "exit_code": EXIT_ERROR,
                        "summary": msg,
                        "generated_at": now_iso(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"[错误] {msg}", file=sys.stderr)
        return EXIT_ERROR

    emit = None if opts.json_output else (lambda msg: print(msg, flush=True))
    run = runner or run_subprocess
    try:
        if command == "status":
            code, report = cmd_status(paths, opts, emit=emit)
        elif command == "check":
            code, report = cmd_check(paths, opts, runner=run, emit=emit)
        elif command == "apply":
            code, report = cmd_apply(paths, opts, runner=run, emit=emit)
        elif command == "rollback":
            code, report = cmd_rollback(paths, opts, emit=emit)
        elif command == "doctor":
            code, report = cmd_doctor(paths, opts, runner=run, emit=emit)
        else:
            raise ValueError(f"未知命令：{command}")
    except Exception as exc:  # noqa: BLE001 - 最外层兜底，保证 JSON 模式输出可解析
        summary = f"未预期错误：{type(exc).__name__}: {exc}"
        if opts.json_output:
            print(
                json.dumps(
                    {
                        "schema_version": REPORT_SCHEMA_VERSION,
                        "tool": TOOL_NAME,
                        "tool_version": TOOL_VERSION,
                        "command": command,
                        "result": "error",
                        "exit_code": EXIT_ERROR,
                        "summary": summary,
                        "generated_at": now_iso(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"[错误] {summary}", file=sys.stderr)
        return EXIT_ERROR

    if opts.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_report(report))
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())

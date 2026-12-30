# -*- coding: utf-8 -*-
"""update_from_official 的完全离线隔离单元测试。

约束：
- 全部使用 tempfile 沙箱，不读取/写入真实仓库的 client/state、server/config、server/state；
- 不启动/停止任何服务，不访问网络：所有 subprocess 均通过 FakeRunner 注入，绝不调用真实
  check_official_update.py / sync_official_hotfix.py；
- 不复制 16GB 资源；热更路径用假 runner 模拟上游 sync 的落盘效果与失败回滚。

运行：
    python -m unittest server.tests.unit.test_update_from_official -v
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

SERVER_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from tools import update_from_official as ufo  # noqa: E402

ORIG_DLL = b"BD2-MOCK-OFFICIAL-DLL-2.41.13"
PATCHED_DLL = b"BD2-MOCK-PATCHED-DLL-2.41.13"
FUTURE_DLL = b"BD2-MOCK-FUTURE-CLIENT-DLL-2.42.0"

BASE_CLIENT_VERSION = "2.41.13"
BASE_BUNDLE = "20261218115003"
BASE_GAMEDATA = "20261218133354"
REMOTE_GAMEDATA = "20261218122354"  # 真实远端当前值：低于本地 gamedata，应视为无热更
NEW_BUNDLE = "20261219000001"
NEW_GAMEDATA = "20261219000002"


def sha_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def sha_json(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


class Fixture:
    """临时项目沙箱：完整模拟 2.41.13 兼容状态的本地文件布局。"""

    def __init__(
        self,
        base: str,
        *,
        dll_bytes: bytes = PATCHED_DLL,
        server_client_version: str = BASE_CLIENT_VERSION,
        with_sync_state: bool = True,
    ):
        self.base = base
        self.root = os.path.join(base, "project")
        self.game_dir = os.path.join(base, "game")
        self.report_dir = os.path.join(base, "reports")
        self.backup_dir = os.path.join(base, "backups")
        for rel in (
            "server/config",
            "server/tools",
            "server/gamedata",
            "server/state",
            "client/state/official/Data/t",
            "client/state/official/com.unity.addressables",
            "client/state/private",
            "server/cdn/StandaloneWindows64",
            "launcher",
        ):
            os.makedirs(self.path(rel), exist_ok=True)
        os.makedirs(os.path.join(self.game_dir, "BrownDust II_Data", "Managed"), exist_ok=True)

        # 占位脚本：存在性检查用；测试中全部由 FakeRunner 拦截，绝不执行真实脚本。
        self.write_bytes("server/tools/check_official_update.py", b"# mock check script (never executed in tests)\n")
        self.write_bytes("server/tools/sync_official_hotfix.py", b"# mock sync script (never executed in tests)\n")
        self.write_bytes("VERSION", b"1.3.21\n")

        self.set_dll(dll_bytes)
        self.write_manifest()
        self.write_server(client_version=server_client_version)
        self.write_json("launcher/config.json", {"game_dir": self.game_dir, "skip_hotfix_sync": False})
        self.write_json("server/config/live_ops.json", {"_comment": "mock live_ops", "notices": {"mode": "template"}})
        self.write_bytes("server/state/bd2.sqlite3", b"MOCK-USER-SAVE-DB-V1")
        self.write_json("server/state/users.json", {"users": [{"owner_index": 32000001}]})
        self.write_bytes("client/state/private/cache.bin", b"PRIVATE-CACHE-V1")
        self.write_bytes("client/state/official/Data/t/mock_db", b"OFFICIAL-DATA")
        self.write_bytes("client/state/official/com.unity.addressables/catalog_alpha.hash", b"mockhash")
        if with_sync_state:
            self.write_sync_state()

    # --- 基础 IO ---
    def path(self, rel: str) -> str:
        return os.path.join(self.root, *rel.replace("\\", "/").split("/"))

    def write_bytes(self, rel: str, data: bytes) -> None:
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def read_bytes(self, rel: str) -> bytes:
        with open(self.path(rel), "rb") as f:
            return f.read()

    def write_json(self, rel: str, obj) -> None:
        self.write_bytes(rel, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def read_json(self, rel: str):
        return json.loads(self.read_bytes(rel).decode("utf-8-sig"))

    # --- 领域文件 ---
    def set_dll(self, data: bytes) -> None:
        dll_path = os.path.join(self.game_dir, "BrownDust II_Data", "Managed", "Assembly-CSharp.dll")
        os.makedirs(os.path.dirname(dll_path), exist_ok=True)
        with open(dll_path, "wb") as f:
            f.write(data)

    def remove_dll(self) -> None:
        os.remove(os.path.join(self.game_dir, "BrownDust II_Data", "Managed", "Assembly-CSharp.dll"))

    def write_manifest(self, *, client_version: str = BASE_CLIENT_VERSION, files=None, current_patched=None, game_dir=None) -> None:
        doc = {
            "client_version": client_version,
            "game_dir": self.game_dir if game_dir is None else game_dir,
            "files": files
            if files is not None
            else [
                {
                    "path": "BrownDust II_Data\\Managed\\Assembly-CSharp.dll",
                    "sha256": sha_hex(ORIG_DLL),
                    "size": len(ORIG_DLL),
                }
            ],
            "current_patched": sha_hex(PATCHED_DLL)[:8] if current_patched is None else current_patched,
        }
        self.write_json("client/manifest.json", doc)

    def write_server(
        self,
        *,
        client_version: str = BASE_CLIENT_VERSION,
        bundle: str = BASE_BUNDLE,
        gamedata: str = BASE_GAMEDATA,
        root_dir: str = "cdn",
    ) -> None:
        self.write_json(
            "server/config/server.json",
            {
                "market": {"type": 6, "client_version": client_version},
                "cdn": {
                    "version": bundle,
                    "version_sd": bundle,
                    "resolution": "HD",
                    "gamedata_version": gamedata,
                    "root_dir": root_dir,
                    "gamedata_root_dir": "gamedata",
                    "mirror_version": bundle,
                },
            },
        )

    def write_sync_state(self, obj=None) -> None:
        if obj is None:
            obj = {
                "updated_at": "2026-12-18 13:33:54",
                "client_version": BASE_CLIENT_VERSION,
                "bundle_version": BASE_BUNDLE,
                "gamedata_version": BASE_GAMEDATA,
                "catalog_hash": "b316c1e6ae5a20a97213eb67686cd122",
                "trace_session": "",
            }
        self.write_json("server/gamedata/_sync_state.json", obj)


class FakeRunner:
    """注入式 subprocess 替身：按脚本 basename 分发，记录命令、环境与超时。"""

    def __init__(self, probe_handler=None, sync_handler=None):
        self.calls: list[dict] = []
        self.probe_handler = probe_handler
        self.sync_handler = sync_handler

    def __call__(self, cmd, env, timeout):
        self.calls.append({"cmd": list(cmd), "env": dict(env), "timeout": timeout})
        script = os.path.basename(str(cmd[1])) if len(cmd) > 1 else ""
        if script == "check_official_update.py":
            if self.probe_handler is None:
                raise AssertionError(f"测试不应调用探测脚本：{cmd}")
            return self.probe_handler(cmd, env, timeout)
        if script == "sync_official_hotfix.py":
            if self.sync_handler is None:
                raise AssertionError(f"测试不应调用同步脚本：{cmd}")
            return self.sync_handler(cmd, env, timeout)
        raise AssertionError(f"未知命令：{cmd}")

    def commands(self, script: str) -> list[dict]:
        return [c for c in self.calls if len(c["cmd"]) > 1 and os.path.basename(str(c["cmd"][1])) == script]


def probe_payload(
    *,
    remote_client: str = BASE_CLIENT_VERSION,
    remote_bundle: str = BASE_BUNDLE,
    remote_gamedata: str = REMOTE_GAMEDATA,
    status: str = "up_to_date",
    flags: dict | None = None,
) -> dict:
    return {
        "status": status,
        "local": {
            "client_version": BASE_CLIENT_VERSION,
            "bundle_version": BASE_BUNDLE,
            "gamedata_version": BASE_GAMEDATA,
            "dll_hash8": sha_hex(PATCHED_DLL)[:8],
            "manifest_official_hash8": sha_hex(ORIG_DLL)[:8],
            "manifest_patched_hash8": sha_hex(PATCHED_DLL)[:8],
            "dll_mismatch": False,
        },
        "remote": {
            "client_version": remote_client,
            "bundle_version": remote_bundle,
            "gamedata_version": remote_gamedata,
            "maintenance_type": 0,
            "connect_type": 0,
            "download_url": "https://www.browndust2.com/",
        },
        "flags": flags
        or {
            "has_client_update": False,
            "has_bundle_update": False,
            "has_gamedata_update": False,
            "has_hotfix_update": False,
            "local_dll_mismatch": False,
        },
    }


def probe_ok(**kwargs):
    payload = probe_payload(**kwargs)

    def handler(cmd, env, timeout):
        return ufo.CommandResult(0, json.dumps(payload, ensure_ascii=False), "")

    return handler


def probe_raise(exc: Exception | None = None):
    def handler(cmd, env, timeout):
        raise (exc or OSError("simulated network unreachable"))

    return handler


def default_hotfix_mutation(fixture: Fixture) -> None:
    """模拟 sync_official_hotfix.py 成功同步后的落盘效果（server/live_ops/sync_state）。"""
    srv = fixture.read_json("server/config/server.json")
    srv["cdn"]["version"] = NEW_BUNDLE
    srv["cdn"]["version_sd"] = NEW_BUNDLE
    srv["cdn"]["mirror_version"] = NEW_BUNDLE
    srv["cdn"]["gamedata_version"] = NEW_GAMEDATA
    fixture.write_json("server/config/server.json", srv)
    fixture.write_sync_state(
        {
            "updated_at": "2026-12-30 12:00:00",
            "client_version": BASE_CLIENT_VERSION,
            "bundle_version": NEW_BUNDLE,
            "gamedata_version": NEW_GAMEDATA,
            "catalog_hash": "newcataloghash",
            "trace_session": "official-mock",
        }
    )
    live = fixture.read_json("server/config/live_ops.json")
    live["_mock_synced"] = True
    fixture.write_json("server/config/live_ops.json", live)


def make_sync_handler(
    fixture: Fixture,
    *,
    pending: bool = True,
    check_rc: int = 0,
    check_stdout: str | None = None,
    apply_rc: int = 0,
    apply_stdout: str = "[Sync] 同步完成: gamedata=mock, bundle=mock, sound_files=0, templates=unchanged\n",
    apply_stderr: str = "",
    apply_effect: bool = True,
    apply_mutator=None,
    apply_exc: Exception | None = None,
):
    def handler(cmd, env, timeout):
        if "--check" in cmd:
            if check_stdout is not None:
                out = check_stdout
            elif pending:
                out = "[GameData] 待同步: version 20261218133354 -> 20261219000002, 变更/待解包 DB=1/89\n[Sync] --check 模式：发现可用热更（未修改本地文件）\n"
            else:
                out = "[Sync] 官服热更已是最新，无需同步 (client=2.41.13, bundle=20261218115003, gamedata=20261218133354)\n"
            return ufo.CommandResult(check_rc, out, "")
        if apply_exc is not None:
            raise apply_exc
        if apply_mutator is not None:
            apply_mutator(fixture)
        elif apply_effect:
            default_hotfix_mutation(fixture)
        return ufo.CommandResult(apply_rc, apply_stdout, apply_stderr)

    return handler


class UpdaterTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="bd2-updater-test-")
        self.base = self._tmp.name
        self.fx = Fixture(self.base)
        self.paths = self.paths_for(self.fx)

    def tearDown(self):
        self._tmp.cleanup()

    def paths_for(self, fixture: Fixture):
        return ufo.build_paths(
            root=fixture.root,
            game_dir=fixture.game_dir,
            report_dir=fixture.report_dir,
            backup_dir=fixture.backup_dir,
        )

    def opts(self, **kw):
        return self.opts_for(self.fx, **kw)

    def opts_for(self, fixture: Fixture, **kw):
        values = dict(
            root=fixture.root,
            game_dir=fixture.game_dir,
            report_dir=fixture.report_dir,
            backup_dir=fixture.backup_dir,
        )
        values.update(kw)
        return ufo.Options(**values)

    def history_files(self, fixture: Fixture | None = None) -> list[str]:
        fixture = fixture or self.fx
        hist = os.path.join(fixture.report_dir, "history")
        if not os.path.isdir(hist):
            return []
        return sorted(os.listdir(hist))

    def backup_manifest(self, fixture: Fixture, backup_id: str) -> dict:
        with open(os.path.join(fixture.backup_dir, backup_id, "manifest.json"), "r", encoding="utf-8") as f:
            return json.load(f)


class StatusAndGuardTest(UpdaterTestBase):
    def test_status_compatible_is_readonly(self):
        code, report = ufo.cmd_status(self.paths, self.opts())
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "ok")
        self.assertEqual(report["compatibility"]["status"], "compatible")
        self.assertEqual(report["compatibility"]["dll"]["status"], "patched")
        self.assertEqual(report["fingerprint"]["dll"]["hash8"], sha_hex(PATCHED_DLL)[:8])
        self.assertEqual(len(report["fingerprint"]["fingerprint_id"]), 16)
        self.assertEqual(report["snapshot"]["source"], "none")
        self.assertIsNone(report["backups"]["latest"])
        self.assertEqual(report["backups"]["count"], 0)
        self.assertFalse(os.path.exists(self.fx.report_dir), "status 不得创建报告目录")
        self.assertFalse(os.path.exists(self.fx.backup_dir), "status 不得创建备份目录")
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), json.dumps(self.fx.read_json("server/config/server.json"), ensure_ascii=False, indent=2).encode("utf-8") + b"\n")

    def test_status_blocks_on_changed_dll_and_missing_dll(self):
        self.fx.set_dll(FUTURE_DLL)
        code, report = ufo.cmd_status(self.paths, self.opts())
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(report["result"], "blocked")
        self.assertEqual([r["code"] for r in report["compatibility"]["reasons"]], ["dll_changed"])
        self.assertEqual(report["compatibility"]["dll"]["actual_hash8"], sha_hex(FUTURE_DLL)[:8])
        self.assertIn("兼容性守卫阻断", report["summary"])

        self.fx.remove_dll()
        code2, report2 = ufo.cmd_status(self.paths, self.opts())
        self.assertEqual(code2, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual([r["code"] for r in report2["compatibility"]["reasons"]], ["dll_missing"])

    def test_game_dir_resolution_prefers_launcher_over_stale_manifest(self):
        stale = os.path.join(self.base, "gone-game-dir")
        self.fx.write_manifest(game_dir=stale)
        with mock.patch.dict(os.environ, {"BD2_GAME_DIR": ""}, clear=False):
            p = ufo.build_paths(root=self.fx.root, report_dir=self.fx.report_dir, backup_dir=self.fx.backup_dir)
        self.assertEqual(p.game_dir, os.path.abspath(self.fx.game_dir))
        self.assertEqual(p.game_dir_source, "launcher/config.json")

        # 显式 --game-dir 优先于环境变量与 launcher 配置
        other = os.path.join(self.base, "explicit-game")
        with mock.patch.dict(os.environ, {"BD2_GAME_DIR": self.fx.game_dir}, clear=False):
            p2 = ufo.build_paths(root=self.fx.root, game_dir=other, report_dir=self.fx.report_dir, backup_dir=self.fx.backup_dir)
        self.assertEqual(p2.game_dir, os.path.abspath(other))
        self.assertEqual(p2.game_dir_source, "cli --game-dir")

    def test_manifest_server_version_mismatch_blocks(self):
        self.fx.write_server(client_version="2.41.14")
        code, report = ufo.cmd_status(self.paths, self.opts())
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        codes = [r["code"] for r in report["compatibility"]["reasons"]]
        self.assertIn("local_version_mismatch", codes)


class CheckTest(UpdaterTestBase):
    def test_check_up_to_date_is_readonly_and_builds_probe_command(self):
        fake = FakeRunner(probe_handler=probe_ok())
        opts = self.opts(base_url="http://127.0.0.1:9", timeout=1.5)
        code, report = ufo.cmd_check(self.paths, opts, runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "up_to_date")
        self.assertEqual(report["hotfix"]["has_hotfix_update"], False)
        self.assertFalse(os.path.exists(self.fx.report_dir), "check 默认不得写报告")
        self.assertFalse(os.path.exists(self.fx.backup_dir))

        calls = fake.commands("check_official_update.py")
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            calls[0]["cmd"],
            [
                sys.executable,
                self.paths.check_script,
                "--json",
                "--game-dir",
                self.paths.game_dir,
                "--base-url",
                "http://127.0.0.1:9",
            ],
        )
        self.assertEqual(calls[0]["timeout"], 1.5)
        self.assertEqual(calls[0]["env"]["BD2_GAME_DIR"], self.paths.game_dir)
        self.assertEqual(report["fingerprint"]["remote_snapshot"]["client_version"], BASE_CLIENT_VERSION)

    def test_check_hotfix_available_returns_2(self):
        fake = FakeRunner(
            probe_handler=probe_ok(
                remote_bundle=NEW_BUNDLE,
                remote_gamedata=NEW_GAMEDATA,
                status="hotfix_available",
            )
        )
        code, report = ufo.cmd_check(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_UPDATE_AVAILABLE)
        self.assertEqual(report["result"], "hotfix_available")
        self.assertTrue(report["hotfix"]["has_bundle_update"])
        self.assertTrue(report["hotfix"]["has_gamedata_update"])
        self.assertIn("bundle", report["summary"])
        self.assertTrue(any("apply" in s for s in report["next_steps"]))
        self.assertFalse(os.path.exists(self.fx.report_dir))

    def test_check_remote_client_change_blocks_and_saves_compat_report(self):
        fake = FakeRunner(probe_handler=probe_ok(remote_client="2.42.0", status="client_update_available"))
        code, report = ufo.cmd_check(self.paths, self.opts(save_report=True), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(report["result"], "blocked")
        codes = [r["code"] for r in report["compatibility"]["reasons"]]
        self.assertIn("remote_client_newer", codes)
        self.assertEqual(report["compatibility"]["versions"]["remote_client_version"], "2.42.0")
        self.assertEqual(report["compatibility"]["dll"]["status"], "patched", "DLL 未变也要因大版本变化阻断")

        compat_path = os.path.join(self.fx.report_dir, "compat_report.json")
        latest_path = os.path.join(self.fx.report_dir, "latest_report.json")
        self.assertTrue(os.path.isfile(compat_path))
        self.assertTrue(os.path.isfile(latest_path))
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "fingerprints.jsonl")))
        with open(compat_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
        self.assertTrue(doc["blocked"])
        self.assertEqual(doc["kind"], "compatibility_report")
        self.assertTrue(doc["auto_sync_capable"])
        self.assertTrue(doc["manual_required"])
        self.assertTrue(any("反编译" in item["area"] or "IL 补丁" in item["area"] for item in doc["manual_required"]))
        self.assertTrue(doc["next_steps"])
        self.assertEqual(report["report_paths"]["compat"], compat_path)

    def test_check_local_block_skips_network_and_saves_compat(self):
        self.fx.set_dll(FUTURE_DLL)
        fake = FakeRunner()  # 任何调用都会 AssertionError
        code, report = ufo.cmd_check(self.paths, self.opts(save_report=True), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(fake.calls, [], "本地守卫已阻断时不应联网探测")
        self.assertEqual(report["remote"]["skipped"], True)
        self.assertEqual([r["code"] for r in report["compatibility"]["reasons"]], ["dll_changed"])
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "compat_report.json")))
        self.assertFalse(os.path.exists(self.fx.backup_dir))

    def test_check_offline_degrades_to_local_snapshot(self):
        # 1) 先在线保存一份带远端版本的报告，作为后续离线快照来源
        online_fake = FakeRunner(probe_handler=probe_ok())
        code_online, report_online = ufo.cmd_check(self.paths, self.opts(save_report=True), runner=online_fake)
        self.assertEqual(code_online, ufo.EXIT_OK)
        self.assertEqual(report_online["result"], "up_to_date")
        hist_before = self.history_files()
        self.assertEqual(len(hist_before), 2, "一次 check --save-report 产生报告 + 兼容性报告两个历史文件")

        # 2) 显式 --offline：不调用 runner，返回 4，并读取本地快照
        no_runner = FakeRunner()
        code, report = ufo.cmd_check(self.paths, self.opts(offline=True), runner=no_runner)
        self.assertEqual(code, ufo.EXIT_OFFLINE)
        self.assertEqual(report["result"], "offline")
        self.assertEqual(no_runner.calls, [])
        self.assertIn("离线，使用本地快照", report["summary"])
        snap = report["snapshot"]
        self.assertEqual(snap["remote_client_version"], BASE_CLIENT_VERSION)
        self.assertEqual(snap["remote_bundle_version"], BASE_BUNDLE)
        self.assertEqual(snap["remote_gamedata_version"], REMOTE_GAMEDATA)
        self.assertEqual(snap["source"], "latest_report.json")
        self.assertEqual([w["code"] for w in report["warnings"]], ["offline_degraded"])
        self.assertEqual(self.history_files(), hist_before, "离线 check 默认不得写新报告")

        # 3) 网络不可达（未指定 --offline）：同样降级，报告 error 详情
        err_fake = FakeRunner(probe_handler=probe_raise(OSError("simulated network unreachable")))
        code2, report2 = ufo.cmd_check(self.paths, self.opts(), runner=err_fake)
        self.assertEqual(code2, ufo.EXIT_OFFLINE)
        self.assertEqual(report2["result"], "offline")
        self.assertIn("离线，使用本地快照", report2["summary"])
        self.assertEqual(report2["remote"]["available"], False)
        self.assertIn("simulated network unreachable", report2["remote"]["error"])
        self.assertEqual(report2["snapshot"]["remote_client_version"], BASE_CLIENT_VERSION)
        self.assertEqual(len(err_fake.commands("check_official_update.py")), 1)
        self.assertEqual(self.history_files(), hist_before)


class ApplyGuardTest(UpdaterTestBase):
    def test_apply_dll_changed_blocks_exit3_and_writes_compat_report(self):
        self.fx.set_dll(FUTURE_DLL)
        before_server = self.fx.read_bytes("server/config/server.json")
        before_manifest = self.fx.read_bytes("client/manifest.json")
        before_live = self.fx.read_bytes("server/config/live_ops.json")
        before_save = self.fx.read_bytes("server/state/bd2.sqlite3")
        fake = FakeRunner()  # 任何 runner 调用都不应发生
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(report["result"], "blocked")
        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(fake.calls, [], "DLL 变化时不得探测/同步")
        self.assertIsNone(report["backup"])
        self.assertFalse(os.path.exists(self.fx.backup_dir), "阻断时不应创建备份")
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertEqual(self.fx.read_bytes("client/manifest.json"), before_manifest)
        self.assertEqual(self.fx.read_bytes("server/config/live_ops.json"), before_live)
        self.assertEqual(self.fx.read_bytes("server/state/bd2.sqlite3"), before_save)
        self.assertIn("兼容性守卫阻断", report["summary"])

        compat_path = os.path.join(self.fx.report_dir, "compat_report.json")
        latest_path = os.path.join(self.fx.report_dir, "latest_report.json")
        self.assertTrue(os.path.isfile(compat_path), "DLL 变化必须生成兼容性报告")
        self.assertTrue(os.path.isfile(latest_path))
        with open(compat_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
        self.assertTrue(doc["blocked"])
        self.assertEqual(doc["reasons"][0]["code"], "dll_changed")
        self.assertEqual(doc["dll"]["actual_hash8"], sha_hex(FUTURE_DLL)[:8])
        self.assertEqual(doc["dll"]["expected_official_hash8"], sha_hex(ORIG_DLL)[:8])
        self.assertEqual(doc["dll"]["expected_patched_hash8"], sha_hex(PATCHED_DLL)[:8])
        self.assertTrue(doc["auto_sync_capable"])
        self.assertTrue(doc["manual_required"])
        manual_areas = " ".join(item["area"] for item in doc["manual_required"])
        self.assertIn("反编译", manual_areas)
        self.assertIn("IL 补丁链", manual_areas)
        self.assertTrue(doc["next_steps"])
        self.assertTrue(any("不要" in n or "不会自动" in n for n in doc["notes"]))

        # 指纹日志已记录本次阻断（跨版本回归证据）
        fp_log = os.path.join(self.fx.report_dir, "fingerprints.jsonl")
        with open(fp_log, "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["result"], "blocked")
        self.assertEqual(lines[0]["fingerprint_id"], report["fingerprint"]["fingerprint_id"])
        self.assertEqual(lines[0]["dll_status"], "changed")

    def test_apply_unknown_hash_and_missing_dll_block(self):
        self.fx.write_manifest(files=[], current_patched="")
        fake = FakeRunner()
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual([r["code"] for r in report["compatibility"]["reasons"]], ["dll_baseline_missing"])
        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(self.fx.backup_dir))

        self.fx.write_manifest()
        self.fx.remove_dll()
        code2, report2 = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code2, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual([r["code"] for r in report2["compatibility"]["reasons"]], ["dll_missing"])
        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(self.fx.backup_dir))

    def test_apply_local_version_mismatch_blocks(self):
        self.fx.write_server(client_version="2.41.14")
        fake = FakeRunner()
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        codes = [r["code"] for r in report["compatibility"]["reasons"]]
        self.assertIn("local_version_mismatch", codes)
        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(self.fx.backup_dir))

    def test_apply_remote_client_newer_blocks_without_sync(self):
        fake = FakeRunner(probe_handler=probe_ok(remote_client="2.42.0"), sync_handler=None)
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(report["result"], "blocked")
        codes = [r["code"] for r in report["compatibility"]["reasons"]]
        self.assertIn("remote_client_newer", codes)
        self.assertEqual(len(fake.commands("check_official_update.py")), 1)
        self.assertEqual(fake.commands("sync_official_hotfix.py"), [], "远端大版本变化时不得调用 sync")
        self.assertFalse(os.path.exists(self.fx.backup_dir))
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "compat_report.json")))


class ApplyStateMachineTest(UpdaterTestBase):
    def test_apply_noop_when_up_to_date(self):
        before_server = self.fx.read_bytes("server/config/server.json")
        before_sync_state = self.fx.read_bytes("server/gamedata/_sync_state.json")
        before_manifest = self.fx.read_bytes("client/manifest.json")
        before_fp = ufo.build_fingerprint(ufo.load_local_state(self.paths), None)

        fake = FakeRunner(
            probe_handler=probe_ok(),
            sync_handler=make_sync_handler(self.fx, pending=False, apply_effect=False),
        )
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "noop")
        self.assertIsNone(report["backup"])
        self.assertFalse(os.path.exists(self.fx.backup_dir), "no-op 不应创建备份")
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertEqual(self.fx.read_bytes("server/gamedata/_sync_state.json"), before_sync_state)
        self.assertEqual(self.fx.read_bytes("client/manifest.json"), before_manifest)
        self.assertEqual(report["fingerprint"]["fingerprint_id"], before_fp["fingerprint_id"])

        sync_calls = fake.commands("sync_official_hotfix.py")
        self.assertEqual(len(sync_calls), 1)
        self.assertIn("--check", sync_calls[0]["cmd"])
        self.assertEqual(report["sync"]["preflight"]["returncode"], 0)
        self.assertEqual(report["sync"]["preflight"]["would_sync"], False)
        self.assertIsNone(report["sync"]["apply"])
        self.assertEqual(len(fake.commands("check_official_update.py")), 1)
        # 报告已写入（用于离线快照/回归指纹），但状态文件未变
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "latest_report.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "compat_report.json")))
        with open(os.path.join(self.fx.report_dir, "compat_report.json"), "r", encoding="utf-8") as f:
            doc = json.load(f)
        self.assertFalse(doc["blocked"])
        self.assertTrue(doc["fingerprint"]["fingerprint_id"])

    def test_apply_hotfix_backs_up_then_uses_sync(self):
        before_server = self.fx.read_bytes("server/config/server.json")
        before_live = self.fx.read_bytes("server/config/live_ops.json")
        before_manifest = self.fx.read_bytes("client/manifest.json")
        before_cache = self.fx.read_bytes("client/state/private/cache.bin")
        save_before = self.fx.read_bytes("server/state/bd2.sqlite3")
        before_fp = ufo.build_fingerprint(ufo.load_local_state(self.paths), None)

        fake = FakeRunner(
            probe_handler=probe_ok(remote_bundle=NEW_BUNDLE, remote_gamedata=NEW_GAMEDATA, status="hotfix_available"),
            sync_handler=make_sync_handler(self.fx, pending=True),
        )
        opts = self.opts(timeout=2.5, sync_timeout=123.0)
        code, report = ufo.cmd_apply(self.paths, opts, runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "applied")
        self.assertTrue(report["summary"].startswith("同步完成"))
        self.assertIn(NEW_BUNDLE, report["summary"])
        self.assertIn(NEW_GAMEDATA, report["summary"])

        # 1) 探测 / 预检 / 真实同步的命令构造与环境
        probe_calls = fake.commands("check_official_update.py")
        self.assertEqual(len(probe_calls), 1)
        self.assertEqual(
            probe_calls[0]["cmd"],
            [sys.executable, self.paths.check_script, "--json", "--game-dir", self.paths.game_dir],
        )
        self.assertEqual(probe_calls[0]["timeout"], 2.5)
        self.assertEqual(probe_calls[0]["env"]["BD2_GAME_DIR"], self.paths.game_dir)

        sync_calls = fake.commands("sync_official_hotfix.py")
        self.assertEqual(len(sync_calls), 2)
        self.assertIn("--check", sync_calls[0]["cmd"])
        self.assertEqual(sync_calls[1]["cmd"], [sys.executable, self.paths.sync_script], "默认 apply 不得传 --restart-server/--force 等")
        self.assertNotIn("--restart-server", sync_calls[1]["cmd"])
        self.assertEqual(sync_calls[1]["env"]["BD2_GAME_DIR"], self.paths.game_dir)
        self.assertEqual(sync_calls[1]["timeout"], 123.0)
        self.assertEqual(report["sync"]["preflight"]["returncode"], 0)
        self.assertEqual(report["sync"]["preflight"]["would_sync"], True)
        self.assertEqual(report["sync"]["apply"]["returncode"], 0)
        self.assertEqual(report["sync"]["apply"]["command"], [sys.executable, self.paths.sync_script])

        # 2) 备份内容：只含白名单 4 文件，且是同步前内容
        backup_id = report["run_id"]
        self.assertEqual(report["backup"]["id"], backup_id)
        bdir = os.path.join(self.fx.backup_dir, backup_id)
        manifest = self.backup_manifest(self.fx, backup_id)
        self.assertEqual(manifest["tool"], ufo.TOOL_NAME)
        self.assertEqual(manifest["kind"], ufo.BACKUP_KIND)
        self.assertEqual([e["relpath"] for e in manifest["entries"]], list(ufo.CRITICAL_FILES))
        self.assertNotIn("server/state/bd2.sqlite3", [e["relpath"] for e in manifest["entries"]])
        self.assertTrue(all("server/state" not in e["relpath"] for e in manifest["entries"]))
        self.assertTrue(all(not e["relpath"].startswith("client/state") for e in manifest["entries"]))
        with open(os.path.join(bdir, "files", "server", "config", "server.json"), "rb") as f:
            self.assertEqual(f.read(), before_server)
        with open(os.path.join(bdir, "files", "server", "config", "live_ops.json"), "rb") as f:
            self.assertEqual(f.read(), before_live)
        with open(os.path.join(bdir, "files", "client", "manifest.json"), "rb") as f:
            self.assertEqual(f.read(), before_manifest)
        self.assertTrue(os.path.isfile(os.path.join(bdir, "manifest.json")))
        walked = [os.path.relpath(os.path.join(r, n), bdir) for r, _, files in os.walk(bdir) for n in files]
        self.assertFalse(
            any("/state/" in ("/" + p.replace("\\", "/")) for p in walked),
            "备份目录不得包含任何 state/ 目录下的用户存档或缓存",
        )
        self.assertIn("files/server/gamedata/_sync_state.json", [p.replace("\\", "/") for p in walked])

        # 3) 同步后状态：server.json/sync_state 已更新；用户存档与缓存未被本工具触碰
        srv_after = self.fx.read_json("server/config/server.json")
        self.assertEqual(srv_after["cdn"]["version"], NEW_BUNDLE)
        self.assertEqual(srv_after["cdn"]["gamedata_version"], NEW_GAMEDATA)
        ss_after = self.fx.read_json("server/gamedata/_sync_state.json")
        self.assertEqual(ss_after["bundle_version"], NEW_BUNDLE)
        self.assertEqual(self.fx.read_bytes("server/state/bd2.sqlite3"), save_before)
        self.assertEqual(self.fx.read_bytes("client/state/private/cache.bin"), before_cache)

        # 4) 报告/指纹
        self.assertGreater(report["fingerprint"]["fingerprint_id"], "")
        self.assertNotEqual(report["fingerprint"]["fingerprint_id"], before_fp["fingerprint_id"])
        self.assertEqual(report["fingerprint"]["server_config"]["bundle_version"], NEW_BUNDLE)
        self.assertTrue(os.path.isfile(report["report_paths"]["latest"]))
        self.assertTrue(os.path.isfile(report["report_paths"]["compat"]))
        self.assertTrue(os.path.isfile(report["report_paths"]["fingerprints"]))
        self.assertIsNone(report["auto_rollback"])
        with open(report["report_paths"]["compat"], "r", encoding="utf-8") as f:
            compat_doc = json.load(f)
        self.assertFalse(compat_doc["blocked"])
        with open(report["report_paths"]["fingerprints"], "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["result"], "applied")
        self.assertEqual(lines[0]["fingerprint_id"], report["fingerprint"]["fingerprint_id"])
        self.assertEqual(lines[0]["bundle_version"], NEW_BUNDLE)
        self.assertEqual(lines[0]["remote_client_version"], BASE_CLIENT_VERSION)

    def test_apply_passes_optional_flags_and_force_skips_preflight(self):
        fake = FakeRunner(
            probe_handler=probe_ok(),
            sync_handler=make_sync_handler(self.fx, pending=True),
        )
        opts = self.opts(force=True, sync_cache=True, skip_templates=True, restart_server=True, sync_timeout=42.0)
        code, report = ufo.cmd_apply(self.paths, opts, runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "applied")
        self.assertIsNone(report["sync"]["preflight"], "--force 应跳过只读预检 no-op 短路")
        sync_calls = fake.commands("sync_official_hotfix.py")
        self.assertEqual(len(sync_calls), 1)
        self.assertEqual(
            sync_calls[0]["cmd"],
            [
                sys.executable,
                self.paths.sync_script,
                "--force",
                "--sync-cache",
                "--skip-templates",
                "--restart-server",
            ],
        )
        self.assertEqual(sync_calls[0]["timeout"], 42.0)
        self.assertTrue(os.path.isfile(os.path.join(self.fx.backup_dir, report["run_id"], "manifest.json")))

    def test_apply_dry_run_plans_without_writing_anything(self):
        before_server = self.fx.read_bytes("server/config/server.json")
        fake = FakeRunner(
            probe_handler=probe_ok(remote_bundle=NEW_BUNDLE, remote_gamedata=NEW_GAMEDATA, status="hotfix_available"),
            sync_handler=make_sync_handler(self.fx, pending=True),
        )
        code, report = ufo.cmd_apply(self.paths, self.opts(dry_run=True), runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "dry_run")
        self.assertTrue(report["plan"]["would_sync"])
        self.assertTrue(report["plan"]["would_backup"])
        self.assertIn("--check", fake.commands("sync_official_hotfix.py")[0]["cmd"])
        self.assertEqual(len(fake.commands("sync_official_hotfix.py")), 1, "dry-run 只能调用只读 --check")
        self.assertNotIn("--check", report["plan"]["sync_command"])
        self.assertEqual(report["plan"]["sync_command"], [sys.executable, self.paths.sync_script])
        self.assertFalse(os.path.exists(self.fx.report_dir), "dry-run 不得写报告")
        self.assertFalse(os.path.exists(self.fx.backup_dir), "dry-run 不得创建备份")
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)

        # 已是最新时的 dry-run：计划为 no-op
        fake2 = FakeRunner(
            probe_handler=probe_ok(),
            sync_handler=make_sync_handler(self.fx, pending=False, apply_effect=False),
        )
        code2, report2 = ufo.cmd_apply(self.paths, self.opts(dry_run=True), runner=fake2)
        self.assertEqual(code2, ufo.EXIT_OK)
        self.assertEqual(report2["result"], "dry_run")
        self.assertFalse(report2["plan"]["would_sync"])
        self.assertFalse(report2["plan"]["would_backup"])
        self.assertFalse(os.path.exists(self.fx.report_dir))
        self.assertFalse(os.path.exists(self.fx.backup_dir))

    def test_apply_remote_hotfix_without_local_cache_reports_noop_with_backup(self):
        fake = FakeRunner(
            probe_handler=probe_ok(remote_bundle=NEW_BUNDLE, remote_gamedata=NEW_GAMEDATA, status="hotfix_available"),
            sync_handler=make_sync_handler(self.fx, pending=False, apply_effect=False),
        )
        before_server = self.fx.read_bytes("server/config/server.json")
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "noop")
        self.assertIn("本机官服缓存", report["summary"])
        self.assertTrue(any("官服模式" in s for s in report["next_steps"]))
        self.assertIsNotNone(report["backup"], "远端有热更时（即使本地无待同步内容）按策略先备份再调用 sync")
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)

    def test_apply_preflight_error_does_not_backup_or_modify(self):
        fake = FakeRunner(
            probe_handler=probe_ok(),
            sync_handler=make_sync_handler(
                self.fx,
                pending=True,
                check_rc=1,
                check_stdout="[GameData] [!] 同步失败（不阻塞后续资源目录同步）: mock error\n",
            ),
        )
        before_server = self.fx.read_bytes("server/config/server.json")
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_ERROR)
        self.assertEqual(report["result"], "error")
        self.assertIn("同步预检失败", report["summary"])
        self.assertEqual(len(fake.commands("sync_official_hotfix.py")), 1, "预检失败后不得执行真实同步")
        self.assertFalse(os.path.exists(self.fx.backup_dir))
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertIsNone(report["backup"])

    def test_apply_preflight_unrecognized_noop_output_is_conservative(self):
        """上游 --check 返回 0 但输出无法识别时，不能误判 no-op；应备份并调用同步验证。"""
        fake = FakeRunner(
            probe_handler=probe_ok(),
            sync_handler=make_sync_handler(
                self.fx,
                check_rc=0,
                check_stdout="[Sync] upstream output format changed, nothing recognized here\n",
                apply_effect=False,
            ),
        )
        before_server = self.fx.read_bytes("server/config/server.json")
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "noop")
        self.assertEqual(report["sync"]["preflight"]["returncode"], 0)
        self.assertFalse(report["sync"]["preflight"]["would_sync"])
        self.assertFalse(report["sync"]["preflight"]["noop_confirmed"])
        self.assertIsNotNone(report["backup"], "无法识别预检输出时必须保守地先备份")
        self.assertEqual(len(fake.commands("sync_official_hotfix.py")), 2, "必须继续调用真实同步验证")
        self.assertEqual(report["sync"]["apply"]["returncode"], 0)
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertTrue(any("保守策略" in msg for msg in report["log"]))

    def test_apply_upstream_trace_guard_blocks_before_backup(self):
        trace_stdout = (
            "[Sync] [!] 最近官服抓包显示客户端版本已升至 2.42.0"
            "（当前自建服适配=2.41.13），跳过自动热更同步。\n"
        )

        def sync_handler(cmd, env, timeout):
            if "--check" in cmd:
                return ufo.CommandResult(3, trace_stdout, "")
            raise AssertionError("上游守卫返回 3 后不应继续真实同步")

        fake = FakeRunner(probe_handler=probe_ok(), sync_handler=sync_handler)
        before_server = self.fx.read_bytes("server/config/server.json")
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(report["result"], "blocked")
        codes = [r["code"] for r in report["compatibility"]["reasons"]]
        self.assertIn("official_trace_client_version_mismatch", codes)
        self.assertEqual(report["compatibility"]["upstream_guard"]["returncode"], 3)
        self.assertFalse(os.path.exists(self.fx.backup_dir), "预检阶段的上游守卫阻断不应创建备份")
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "compat_report.json")))
        self.assertIsNone(report["sync"]["apply"])

    def test_apply_sync_failure_auto_rolls_back_key_state(self):
        # 备份前不存在 _sync_state.json，用于验证回滚会移除同步新增文件
        os.remove(self.fx.path("server/gamedata/_sync_state.json"))
        before_server = self.fx.read_bytes("server/config/server.json")
        before_live = self.fx.read_bytes("server/config/live_ops.json")
        before_manifest = self.fx.read_bytes("client/manifest.json")
        before_save = self.fx.read_bytes("server/state/bd2.sqlite3")
        before_cache = self.fx.read_bytes("client/state/private/cache.bin")
        before_fp = ufo.build_fingerprint(ufo.load_local_state(self.paths), None)

        fake = FakeRunner(
            probe_handler=probe_ok(remote_bundle=NEW_BUNDLE, remote_gamedata=NEW_GAMEDATA, status="hotfix_available"),
            sync_handler=make_sync_handler(
                self.fx,
                pending=True,
                apply_rc=1,
                apply_stdout="[GameData] 同步完成\n",
                apply_stderr="[BundleCDN] [!] 同步失败: simulated disk full\n",
            ),
        )
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_ERROR)
        self.assertEqual(report["result"], "error")
        self.assertIn("自动回滚", report["summary"])
        rb = report["auto_rollback"]
        self.assertTrue(rb["verified"], "自动回滚必须通过哈希校验")
        self.assertIn("server/config/server.json", rb["restored"])
        self.assertIn("server/config/live_ops.json", rb["restored"])
        self.assertIn("server/gamedata/_sync_state.json", rb["removed"])
        self.assertFalse(rb["user_saves_touched"])
        # 关键状态恢复原样，用户存档/缓存未被触碰
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertEqual(self.fx.read_bytes("server/config/live_ops.json"), before_live)
        self.assertEqual(self.fx.read_bytes("client/manifest.json"), before_manifest)
        self.assertFalse(os.path.exists(self.fx.path("server/gamedata/_sync_state.json")))
        self.assertEqual(self.fx.read_bytes("server/state/bd2.sqlite3"), before_save)
        self.assertEqual(self.fx.read_bytes("client/state/private/cache.bin"), before_cache)
        self.assertEqual(report["fingerprint"]["fingerprint_id"], before_fp["fingerprint_id"])
        self.assertTrue(os.path.isfile(os.path.join(self.fx.backup_dir, report["run_id"], "manifest.json")))
        with open(os.path.join(self.fx.report_dir, "compat_report.json"), "r", encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["result"], "error")

    def test_apply_sync_rc3_after_backup_rolls_back_and_blocks(self):
        before_server = self.fx.read_bytes("server/config/server.json")
        fake = FakeRunner(
            probe_handler=probe_ok(remote_bundle=NEW_BUNDLE, remote_gamedata=NEW_GAMEDATA, status="hotfix_available"),
            sync_handler=make_sync_handler(
                self.fx,
                pending=True,
                apply_rc=3,
                apply_stdout="[Sync] [!] 检测到客户端 Assembly-CSharp.dll 哈希已变更为 DEADBEEF，属于客户端本体更新，跳过自动热更同步。\n",
            ),
        )
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(report["result"], "blocked")
        codes = [r["code"] for r in report["compatibility"]["reasons"]]
        self.assertIn("upstream_dll_guard", codes)
        self.assertTrue(report["auto_rollback"]["verified"])
        self.assertIn("server/config/server.json", report["auto_rollback"]["restored"])
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server, "rc=3 时也要恢复可能的部分写入")
        self.assertIn("自动回滚", report["summary"])
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "compat_report.json")))


class OfflineApplyTest(UpdaterTestBase):
    def test_apply_offline_refuses_without_changes(self):
        before_server = self.fx.read_bytes("server/config/server.json")
        fake = FakeRunner(probe_handler=probe_raise(OSError("simulated offline")))
        code, report = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_OFFLINE)
        self.assertEqual(report["result"], "offline")
        self.assertIn("离线，使用本地快照", report["summary"])
        self.assertEqual(fake.commands("sync_official_hotfix.py"), [], "离线未授权时不得调用 sync")
        self.assertEqual(len(fake.commands("check_official_update.py")), 1)
        self.assertFalse(os.path.exists(self.fx.backup_dir))
        self.assertEqual(self.fx.read_bytes("server/config/server.json"), before_server)
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "latest_report.json")))
        self.assertIn("offline_refused", [w["code"] for w in report["warnings"]])
        self.assertIn("remote_unverified", [w["code"] for w in report["compatibility"]["warnings"]])
        self.assertEqual(report["snapshot"]["note"].split("：")[0].split("（")[0], "离线，使用本地快照")

    def test_apply_allow_offline_uses_local_guard_and_sync(self):
        fake = FakeRunner(sync_handler=make_sync_handler(self.fx, pending=True))
        opts = self.opts(offline=True, allow_offline=True)
        code, report = ufo.cmd_apply(self.paths, opts, runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "applied")
        self.assertEqual(report["remote"]["available"], False)
        self.assertEqual(report["remote"]["requested_offline"], True)
        self.assertEqual(fake.commands("check_official_update.py"), [], "--offline 不应触发探测")
        sync_calls = fake.commands("sync_official_hotfix.py")
        self.assertEqual(len(sync_calls), 2)
        self.assertIn("offline_allowed", [w["code"] for w in report["warnings"]])
        self.assertIsNotNone(report["snapshot"])
        self.assertEqual(report["fingerprint"]["remote_snapshot"], {})
        self.assertIsNotNone(report["backup"])
        self.assertTrue(os.path.isfile(os.path.join(self.fx.report_dir, "compat_report.json")))
        # 离线 allow 下仍做了本地 DLL 守卫：如果 DLL 变了，即便 --allow-offline 也必须阻断
        self.fx.set_dll(FUTURE_DLL)
        fake2 = FakeRunner()  # 不应被调用
        code2, report2 = ufo.cmd_apply(self.paths, self.opts(offline=True, allow_offline=True), runner=fake2)
        self.assertEqual(code2, ufo.EXIT_INCOMPATIBLE)
        self.assertEqual(fake2.calls, [])
        self.assertEqual([r["code"] for r in report2["compatibility"]["reasons"]], ["dll_changed"])


class RollbackTest(UpdaterTestBase):
    def test_rollback_restores_only_tool_backup_and_keeps_user_saves(self):
        f = self.fx
        before_server = f.read_bytes("server/config/server.json")
        before_live = f.read_bytes("server/config/live_ops.json")
        before_manifest = f.read_bytes("client/manifest.json")
        before_save = f.read_bytes("server/state/bd2.sqlite3")
        # 备份前不存在 _sync_state.json（下面 apply 会由 sync 新建，回滚时应被移除）
        os.remove(f.path("server/gamedata/_sync_state.json"))
        before_fp = ufo.build_fingerprint(ufo.load_local_state(self.paths), None)

        # 1) 通过真实 apply 状态机（mock sync）建立一个备份，并让 sync 修改白名单文件 + 新建 _sync_state
        fake = FakeRunner(
            probe_handler=probe_ok(remote_bundle=NEW_BUNDLE, remote_gamedata=NEW_GAMEDATA, status="hotfix_available"),
            sync_handler=make_sync_handler(f, pending=True),
        )
        code_apply, report_apply = ufo.cmd_apply(self.paths, self.opts(), runner=fake)
        self.assertEqual(code_apply, ufo.EXIT_OK)
        self.assertEqual(report_apply["result"], "applied")
        self.assertTrue(os.path.exists(f.path("server/gamedata/_sync_state.json")))
        self.assertNotEqual(f.read_bytes("server/config/server.json"), before_server)

        # 用户存档与客户端缓存在 apply 后被外部/用户改变：回滚绝不能覆盖它们
        user_save_after = b"USER-SAVE-MODIFIED-AFTER-APPLY"
        cache_after = b"PRIVATE-CACHE-MODIFIED-AFTER-APPLY"
        f.write_bytes("server/state/bd2.sqlite3", user_save_after)
        f.write_bytes("client/state/private/cache.bin", cache_after)

        # 2) 回滚
        code, report = ufo.cmd_rollback(self.paths, self.opts())
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "rolled_back")
        rb = report["rollback"]
        self.assertTrue(rb["verified"])
        self.assertFalse(rb["dry_run"])
        self.assertFalse(rb["user_saves_touched"])
        self.assertEqual(rb["backup_id"], report_apply["run_id"])
        self.assertEqual(set(rb["restored"]), {"server/config/server.json", "server/config/live_ops.json", "client/manifest.json"})
        self.assertEqual(rb["removed"], ["server/gamedata/_sync_state.json"])

        # 白名单文件全部恢复；同步新增文件被移除
        self.assertEqual(f.read_bytes("server/config/server.json"), before_server)
        self.assertEqual(f.read_bytes("server/config/live_ops.json"), before_live)
        self.assertEqual(f.read_bytes("client/manifest.json"), before_manifest)
        self.assertFalse(os.path.exists(f.path("server/gamedata/_sync_state.json")))
        self.assertEqual(report["fingerprint"]["fingerprint_id"], before_fp["fingerprint_id"])

        # 用户存档 / 客户端缓存保持“回滚前”的最新内容，不被旧备份覆盖
        self.assertEqual(f.read_bytes("server/state/bd2.sqlite3"), user_save_after)
        self.assertEqual(f.read_bytes("client/state/private/cache.bin"), cache_after)
        self.assertNotEqual(user_save_after, before_save)

        # 备份清单不包含任何用户存档/缓存
        manifest = self.backup_manifest(f, report_apply["run_id"])
        self.assertEqual([e["relpath"] for e in manifest["entries"]], list(ufo.CRITICAL_FILES))
        self.assertTrue(any("server/state/**" in n for n in manifest["not_backed_up"]))

        # 回滚报告落盘，latest_report 指向 rollback
        self.assertTrue(os.path.isfile(os.path.join(f.report_dir, "latest_report.json")))
        with open(os.path.join(f.report_dir, "latest_report.json"), "r", encoding="utf-8") as fh:
            latest = json.load(fh)
        self.assertEqual(latest["command"], "rollback")
        self.assertEqual(latest["result"], "rolled_back")

    def test_rollback_prevalidation_rejects_tampered_backup(self):
        f = self.fx
        before_server = f.read_bytes("server/config/server.json")
        backup = ufo.create_backup(self.paths, backup_id="b1")
        self.assertTrue(os.path.isfile(backup["manifest_path"]))
        mutated = b'{"market": {"client_version": "2.41.13"}, "cdn": {"version": "MUTATED"}}\n'
        f.write_bytes("server/config/server.json", mutated)

        # 情形 A：清单被篡改加入用户存档条目 -> 必须拒绝且不产生任何部分恢复
        mpath = backup["manifest_path"]
        with open(mpath, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        clean_manifest = json.loads(json.dumps(manifest))
        save_bytes = f.read_bytes("server/state/bd2.sqlite3")
        evil_dst = os.path.join(backup["dir"], "files", "server", "state", "bd2.sqlite3")
        os.makedirs(os.path.dirname(evil_dst), exist_ok=True)
        with open(evil_dst, "wb") as fh:
            fh.write(save_bytes)
        manifest["entries"].append(
            {
                "relpath": "server/state/bd2.sqlite3",
                "existed": True,
                "sha256": sha_hex(save_bytes),
                "size": len(save_bytes),
                "backup_relpath": "files/server/state/bd2.sqlite3",
            }
        )
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False)
        live_save = b"USER-SAVE-LIVE-AFTER-BACKUP"
        f.write_bytes("server/state/bd2.sqlite3", live_save)
        code, report = ufo.cmd_rollback(self.paths, self.opts(backup="b1"))
        self.assertEqual(code, ufo.EXIT_ERROR)
        self.assertEqual(report["result"], "error")
        self.assertIn("白名单", report["summary"])
        self.assertEqual(f.read_bytes("server/state/bd2.sqlite3"), live_save, "用户存档不得被回滚覆盖")
        self.assertEqual(f.read_bytes("server/config/server.json"), mutated, "预校验失败时不得部分恢复其他文件")

        # 情形 B：备份文件被损坏（哈希不符）-> 预校验拒绝，目标仍不变
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(clean_manifest, fh, ensure_ascii=False)
        corrupt = os.path.join(backup["dir"], "files", "server", "config", "server.json")
        with open(corrupt, "wb") as fh:
            fh.write(b"TAMPERED-BACKUP-CONTENT")
        code2, report2 = ufo.cmd_rollback(self.paths, self.opts(backup="b1"))
        self.assertEqual(code2, ufo.EXIT_ERROR)
        self.assertIn("校验失败", report2["summary"])
        self.assertEqual(f.read_bytes("server/config/server.json"), mutated)
        self.assertEqual(f.read_bytes("server/state/bd2.sqlite3"), live_save)

        # 情形 C：无备份可回滚 -> 1
        shutil.rmtree(f.backup_dir)
        code3, report3 = ufo.cmd_rollback(self.paths, self.opts())
        self.assertEqual(code3, ufo.EXIT_ERROR)
        self.assertIn("未找到可用", report3["summary"])
        self.assertEqual(f.read_bytes("server/config/server.json"), mutated)

    def test_rollback_dry_run_and_explicit_backup_selection(self):
        f = self.fx
        original_server = f.read_bytes("server/config/server.json")
        ufo.create_backup(self.paths, backup_id="b1")
        mid = {"market": {"client_version": "2.41.13"}, "cdn": {"version": "MID"}, "marker": "b2"}
        f.write_json("server/config/server.json", mid)
        mid_bytes = f.read_bytes("server/config/server.json")
        ufo.create_backup(self.paths, backup_id="b2")
        new = {"market": {"client_version": "2.41.13"}, "cdn": {"version": "NEW"}, "marker": "new"}
        f.write_json("server/config/server.json", new)
        new_bytes = f.read_bytes("server/config/server.json")

        # dry-run：默认选择最近备份 b2，只校验不写入、不写报告
        code, report = ufo.cmd_rollback(self.paths, self.opts(dry_run=True))
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "dry_run")
        self.assertTrue(report["rollback"]["dry_run"])
        self.assertEqual(report["rollback"]["backup_id"], "b2")
        self.assertFalse(report["rollback"]["verified"])
        self.assertIn("server/config/server.json", report["rollback"]["restored"])
        self.assertEqual(f.read_bytes("server/config/server.json"), new_bytes)
        self.assertFalse(os.path.exists(f.report_dir), "rollback dry-run 不得写报告")

        # 显式选择最早的 b1：恢复到原始版本
        code2, report2 = ufo.cmd_rollback(self.paths, self.opts(backup="b1"))
        self.assertEqual(code2, ufo.EXIT_OK)
        self.assertEqual(report2["result"], "rolled_back")
        self.assertEqual(report2["rollback"]["backup_id"], "b1")
        self.assertTrue(report2["rollback"]["verified"])
        self.assertEqual(f.read_bytes("server/config/server.json"), original_server)
        self.assertNotEqual(original_server, mid_bytes)
        self.assertTrue(os.path.isfile(os.path.join(f.report_dir, "latest_report.json")))

        # 不存在的备份 id
        code3, report3 = ufo.cmd_rollback(self.paths, self.opts(backup="does-not-exist"))
        self.assertEqual(code3, ufo.EXIT_ERROR)
        self.assertIn("备份不存在", report3["summary"])
        self.assertEqual(f.read_bytes("server/config/server.json"), original_server)


class DoctorAndCliTest(UpdaterTestBase):
    def test_doctor_healthy_fixture_and_failing_states(self):
        fake = FakeRunner()
        code, report = ufo.cmd_doctor(self.paths, self.opts(), runner=fake)
        self.assertEqual(code, ufo.EXIT_OK)
        self.assertEqual(report["result"], "healthy")
        self.assertEqual(fake.calls, [], "doctor 默认不联网")
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["network"]["status"], "skip")
        self.assertEqual(checks["client_dll"]["status"], "pass")
        self.assertEqual(checks["cdn_root"]["status"], "pass", "相对 cdn.root_dir 应按 server 目录解析")
        self.assertEqual(checks["user_save_isolation"]["status"], "pass")
        self.assertEqual(checks["manifest"]["status"], "pass")
        self.assertFalse(any(c["status"] == "fail" for c in report["checks"]))
        self.assertFalse(os.path.exists(self.fx.report_dir), "doctor 只读，不得创建报告目录")
        self.assertFalse(os.path.exists(self.fx.backup_dir), "doctor 只读，不得创建备份目录")

        # DLL 变化 -> doctor 失败（1），提示 apply 会返回 3
        self.fx.set_dll(FUTURE_DLL)
        code2, report2 = ufo.cmd_doctor(self.paths, self.opts())
        self.assertEqual(code2, ufo.EXIT_ERROR)
        self.assertEqual(report2["result"], "unhealthy")
        checks2 = {c["id"]: c for c in report2["checks"]}
        self.assertEqual(checks2["client_dll"]["status"], "fail")
        self.assertIn("apply 将返回 3", checks2["client_dll"]["message"])
        self.assertTrue(any("人工适配" in s or "兼容性守卫" in s for s in report2["next_steps"]))

        # server.json 损坏 -> 失败
        self.fx.set_dll(PATCHED_DLL)
        self.fx.write_bytes("server/config/server.json", b"{not-json")
        code3, report3 = ufo.cmd_doctor(self.paths, self.opts())
        self.assertEqual(code3, ufo.EXIT_ERROR)
        checks3 = {c["id"]: c for c in report3["checks"]}
        self.assertEqual(checks3["server_config"]["status"], "fail")

    def test_doctor_online_detects_remote_client_change(self):
        fake = FakeRunner(probe_handler=probe_ok(remote_client="2.42.0", status="client_update_available"))
        code, report = ufo.cmd_doctor(self.paths, self.opts(online=True), runner=fake)
        self.assertEqual(code, ufo.EXIT_ERROR)
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["network"]["status"], "fail")
        self.assertIn("2.42.0", checks["network"]["message"])
        self.assertEqual(len(fake.commands("check_official_update.py")), 1)

        fake2 = FakeRunner(probe_handler=probe_ok())
        code2, report2 = ufo.cmd_doctor(self.paths, self.opts(online=True), runner=fake2)
        self.assertEqual(code2, ufo.EXIT_OK)
        checks2 = {c["id"]: c for c in report2["checks"]}
        self.assertEqual(checks2["network"]["status"], "pass")
        self.assertFalse(any(c["status"] == "fail" for c in report2["checks"]))

    def _run_cli(self, argv: list[str], runner=None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ufo.main(argv, runner=runner)
        return code, out.getvalue(), err.getvalue()

    def test_cli_json_and_exit_codes(self):
        f = self.fx
        common = [
            "--root", f.root,
            "--game-dir", f.game_dir,
            "--report-dir", f.report_dir,
            "--backup-dir", f.backup_dir,
        ]
        # status --json：纯 JSON + 0
        code, out, err = self._run_cli(["status", "--json"] + common, runner=FakeRunner())
        self.assertEqual(code, ufo.EXIT_OK)
        doc = json.loads(out)
        self.assertEqual(doc["command"], "status")
        self.assertEqual(doc["result"], "ok")
        self.assertEqual(err, "")

        # apply --offline --json：纯 JSON + 4，且不写备份、不调用 runner
        fake = FakeRunner()
        code2, out2, _ = self._run_cli(["apply", "--offline", "--json"] + common, runner=fake)
        self.assertEqual(code2, ufo.EXIT_OFFLINE)
        doc2 = json.loads(out2)
        self.assertEqual(doc2["command"], "apply")
        self.assertEqual(doc2["result"], "offline")
        self.assertEqual(doc2["exit_code"], 4)
        self.assertEqual(fake.calls, [])
        self.assertFalse(os.path.exists(f.backup_dir))
        self.assertIn("离线，使用本地快照", doc2["summary"])

        # 通用参数放在子命令前也可用：--json check --offline
        hist_before = self.history_files()
        code3, out3, _ = self._run_cli(["--json", "check", "--offline"] + common, runner=FakeRunner())
        self.assertEqual(code3, ufo.EXIT_OFFLINE)
        doc3 = json.loads(out3)
        self.assertEqual(doc3["command"], "check")
        self.assertEqual(doc3["result"], "offline")
        self.assertIn("离线，使用本地快照", doc3["summary"])
        self.assertEqual(self.history_files(), hist_before, "check 未加 --save-report 不写报告")

        # doctor --json：纯 JSON + 0
        code4, out4, _ = self._run_cli(["doctor", "--json"] + common, runner=FakeRunner())
        self.assertEqual(code4, ufo.EXIT_OK)
        doc4 = json.loads(out4)
        self.assertEqual(doc4["command"], "doctor")
        self.assertEqual(doc4["result"], "healthy")

    def test_cli_argument_errors_use_exit_1_not_2(self):
        # 退出码 2 专用于 check 发现热更；参数错误必须返回 1
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                ufo.main(["status", "--no-such-option"])
        self.assertEqual(cm.exception.code, ufo.EXIT_ERROR)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm2:
                ufo.main(["no-such-command"])
        self.assertEqual(cm2.exception.code, ufo.EXIT_ERROR)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm3:
                ufo.main([])
        self.assertEqual(cm3.exception.code, ufo.EXIT_ERROR)


if __name__ == "__main__":
    unittest.main()

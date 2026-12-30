# -*- coding: utf-8 -*-
"""存档修改器（server/tools/save_editor.py）隔离测试。

覆盖范围
========
* 离线模式：临时 SQLite 沙盒（直接由 `store/schema_v2.sql` 建库并写入夹具数据），
  不使用真实 `server/state/bd2.sqlite3`、不启动真实 8899/443 服务。
  覆盖 list/show、set-currency、set-level、grant-item、unlock-all、switch/rename/protect、
  backup/backups/restore、--dry-run、二次确认、参数校验、完整性/锁/运行环境闸门、
  备份失败中止、读回验证失败上报、损坏快照拒绝与自动回滚。
* 在线模式：在 `IsolatedTestCase` 临时沙盒内启动**真实** `admin.Handler`（绑定
  127.0.0.1:0 随机端口），用真实 Admin API 验证登录/RBAC、槽位、货币、等级、发放、
  全解锁、邮件、切换/重命名/保护、baseline 备份/还原、非激活槽位限制、二次确认、
  dry-run、备份/验证失败路径。绝不连接真实 8899/443。
* 真实《BrownDust II.exe》若正在运行，离线写命令会按设计拒绝；离线测试通过 mock
  探测函数保持确定性，不会关闭/启动真实游戏或服务端。

运行：
    cd server
    python -m unittest tests.unit.test_save_editor -v
    python tools/run_regression.py --suite quick
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fixtures.sandbox import IsolatedTestCase, SERVER_DIR

from tools import save_editor

SCHEMA_SQL = (SERVER_DIR / "store" / "schema_v2.sql").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 夹具与运行助手
# ---------------------------------------------------------------------------
class _FakeTTY(io.StringIO):
    def isatty(self) -> bool:  # noqa: D401 - 模拟交互终端
        return True


def _build_offline_sandbox(root: Path) -> tuple[Path, Path]:
    """在临时目录建立离线测试库与卡带表；返回 (db_path, pack_table_path)。"""
    db_path = root / "state" / "bd2.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    pack_path = root / "PackTable.jsonl"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA_SQL)
        now = int(time.time() * 1000)
        conn.execute(
            "INSERT INTO account(id, owner_index, user_id, user_key, created_at, slot_name, slot_tag, "
            "is_protected, last_play_pack, schema_version, next_inven_index) "
            "VALUES(1, 32000001, 'Guest_32000001', 'k1', ?, '主力存档', 'main', 1, 21, 2, 700)",
            (now,),
        )
        conn.execute(
            "INSERT INTO account(id, owner_index, user_id, user_key, created_at, slot_name, slot_tag, "
            "is_protected, last_play_pack, schema_version, next_inven_index) "
            "VALUES(2, 32000002, 'Guest_32000002', 'k2', ?, '副档', 'fresh', 0, 21, 2, 900)",
            (now,),
        )
        conn.execute(
            "INSERT INTO account_profile(account_id, gold, free_jewelry, jewelry, catalyst, mileage, exp, "
            "level_reward, master_title_name) VALUES(1, 1000, 50, 5, 6, 7, 5000, 5, '勇者')"
        )
        conn.execute(
            "INSERT INTO account_profile(account_id, gold, free_jewelry, jewelry, catalyst, mileage, exp, "
            "level_reward) VALUES(2, 0, 0, 0, 0, 0, 0, 1)"
        )
        conn.execute("INSERT INTO meta(key, value) VALUES('current_account', '1')")
        for inven, itype, iid, cnt in (
            (100, 4, 0, 1000),   # 金币
            (101, 3, 0, 50),     # 免费钻
            (102, 8, 1000, 10),  # 资源
        ):
            conn.execute(
                "INSERT INTO player_item(account_id, inven_index, item_type, item_id, count, updated_at) "
                "VALUES(1, ?, ?, ?, ?, 0)",
                (inven, itype, iid, cnt),
            )
        conn.execute("INSERT INTO player_char(account_id, inven_index, char_id) VALUES(1, 101, 1)")
        conn.execute("INSERT INTO player_char(account_id, inven_index, char_id) VALUES(1, 102, 2)")
        conn.execute("INSERT INTO player_costume(account_id, inven_index, costume_id) VALUES(1, 101, 11)")
        conn.execute("INSERT INTO player_equip(account_id, inven_index, equip_id) VALUES(1, 1001, 5)")
        conn.execute(
            "INSERT INTO pack_state(account_id, pack_id, is_buy, clear_quest_count) VALUES(1, 1, 1, 1)"
        )
        conn.execute(
            "INSERT INTO player_mail(account_id, inven_index, title_text, reward_expire_time) "
            "VALUES(1, 1, '未领取邮件', '0')"
        )
        conn.execute(
            "INSERT INTO player_mail(account_id, inven_index, title_text, reward_expire_time, is_open) "
            "VALUES(1, 2, '已领取邮件', '0', 1)"
        )
        conn.execute("INSERT INTO account_tutorial(account_id, tutorial_id) VALUES(1, 1)")
        conn.execute("INSERT INTO player_mission(account_id, group_id, mission_id) VALUES(1, 1, 1)")
        conn.commit()
    finally:
        conn.close()
    rows = [
        {"Id": 1},
        {"Id": 2},
        {"Id": 3},
        {"Id": 2004, "PackHide": 1},
        {"Id": 20000},
    ]
    pack_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return db_path, pack_path


class _OfflineBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="bd2-save-editor-test-")
        self.root = Path(self._tmp.name)
        self.db, self.pack = _build_offline_sandbox(self.root)
        self.backup_dir = self.db.parent / "backups" / "save_editor"
        self.baseline_dir = self.db.parent / "backups"
        self._game = mock.patch.object(save_editor, "game_running", return_value=False)
        self._game.start()
        self.addCleanup(self._game.stop)
        self.addCleanup(self._tmp.cleanup)

    # ---- 通用助手 ----
    def run_cli(self, *args: str, tty_text: str | None = None, use_db: bool = True,
                env: dict | None = None, offline: bool = True):
        argv: list[str] = []
        if offline:
            argv.append("--offline")
        if use_db:
            argv += ["--db", str(self.db)]
        argv += list(args)
        out, err = io.StringIO(), io.StringIO()
        stdin = _FakeTTY(tty_text or "") if tty_text is not None else io.StringIO("")
        env_patch = mock.patch.dict(os.environ, env or {}, clear=False)
        with env_patch, mock.patch.object(sys, "stdin", stdin), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = save_editor.main(argv)
            except SystemExit as exc:  # argparse / --version 等
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *args: str, **kwargs):
        code, out, err = self.run_cli(*args, **kwargs)
        self.assertEqual(code, 0, msg=f"argv={args}\nstdout={out}\nstderr={err}")
        try:
            payload = json.loads(out)
        except Exception as exc:  # pragma: no cover - 帮助定位
            self.fail(f"stdout 不是合法 JSON: {exc}\nstdout={out[:2000]}\nstderr={err[:1000]}")
        return payload

    def run_error(self, *args: str, expect_code: int | None = None, **kwargs):
        code, out, err = self.run_cli(*args, **kwargs)
        self.assertNotEqual(code, 0, msg=f"预期失败但成功: {args}\n{out[:500]}")
        if expect_code is not None:
            self.assertEqual(code, expect_code, msg=f"argv={args}\nstdout={out}\nstderr={err}")
        return code, out, err

    def run_error_json(self, *args: str, expect_code: int | None = None, **kwargs):
        code, out, err = self.run_error(*args, expect_code=expect_code, **kwargs)
        try:
            payload = json.loads(out)
        except Exception as exc:
            self.fail(f"错误输出不是 JSON: {exc}\nstdout={out[:2000]}\nstderr={err[:1000]}")
        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("exit_code"), code)
        return code, payload, err

    def fetch_one(self, sql: str, params: tuple = ()):
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()

    def fetch_all(self, sql: str, params: tuple = ()) -> list:
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def db_fingerprint(self) -> tuple:
        conn = sqlite3.connect(str(self.db))
        try:
            chk = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            data = []
            for t in tables:
                if t.startswith("sqlite_"):
                    continue
                data.append((t, conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]))
            return chk, tuple(data)
        finally:
            conn.close()

    def backup_ids(self) -> list[str]:
        if not self.backup_dir.is_dir():
            return []
        return sorted(p.name for p in self.backup_dir.iterdir() if p.is_dir())

    def manifest_for(self, backup_id: str) -> dict:
        path = self.backup_dir / backup_id / "manifest.json"
        return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 离线模式测试
# ---------------------------------------------------------------------------
class TestSaveEditorOffline(_OfflineBase):
    def test_list_and_show_offline_json_and_human(self):
        payload = self.run_json("list", "--json")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "offline")
        self.assertEqual(payload["active_slot_id"], 1)
        self.assertEqual(len(payload["slots"]), 2)
        first, second = payload["slots"]
        self.assertEqual(first["slot"]["slot_name"], "主力存档")
        self.assertTrue(first["slot"]["is_active"])
        self.assertTrue(first["slot"]["is_protected"])
        self.assertEqual(first["level"], 5)
        self.assertEqual(first["gold"], 1000)
        self.assertEqual(first["free_jewelry"], 50)
        self.assertEqual(first["counts"]["characters"], 2)
        self.assertEqual(first["counts"]["costumes"], 1)
        self.assertEqual(first["counts"]["items"], 3)
        self.assertEqual(first["counts"]["equips"], 1)
        self.assertEqual(first["counts"]["mails"], 1)  # 只统计未领取且未过期
        self.assertFalse(first["detail_limited"])
        self.assertEqual(second["slot"]["slot_name"], "副档")
        self.assertEqual(second["level"], 1)
        self.assertFalse(second["slot"]["is_active"])

        payload = self.run_json("show", "2", "--json")
        self.assertEqual(payload["slot"]["id"], 2)
        self.assertEqual(payload["summary"]["user"]["Level"], 1)
        self.assertEqual(payload["summary"]["user"]["Gold"], 0)
        self.assertEqual(payload["summary"]["slot"]["slot_tag"], "fresh")
        self.assertFalse(payload["detail_limited"])

        payload = self.run_json("show", "--slot", "1", "--json")
        self.assertEqual(payload["summary"]["user"]["Level"], 5)
        self.assertEqual(payload["summary"]["profile"]["exp"], 5000)
        self.assertEqual(payload["summary"]["progress"]["packs_unlocked"], 1)
        self.assertEqual(payload["summary"]["counts"]["tutorials"], 1)
        self.assertEqual(payload["summary"]["counts"]["missions"], 1)
        self.assertEqual(payload["summary"]["user"]["MasterTitle"], "勇者")

        code, out, err = self.run_cli("show", "--slot", "1")
        self.assertEqual(code, 0)
        self.assertIn("主力存档", out)
        self.assertIn("等级=5", out)
        self.assertIn("金币=1000", out)
        self.assertIn("卡带 已解锁 1/1", out)

        code, out, err = self.run_error("show", "99", "--json", expect_code=save_editor.EXIT_USAGE)
        self.assertIn("不存在", out)
        self.assertEqual(self.backup_ids(), [])

    def test_set_currency_offline_backup_readback_and_exact_values(self):
        payload = self.run_json(
            "set-currency", "--slot", "1", "--gold", "12345", "--free-jewelry", "678", "--jewelry", "9",
            "--catalyst", "8", "--mileage", "7", "--yes", "--json",
        )
        self.assertEqual(payload["before"]["user"]["Gold"], 1000)
        self.assertEqual(payload["before"]["user"]["FreeJewelry"], 50)
        self.assertEqual(payload["after"]["user"]["Gold"], 12345)
        self.assertEqual(payload["after"]["user"]["FreeJewelry"], 678)
        self.assertEqual(payload["after"]["profile"]["jewelry"], 9)
        self.assertEqual(payload["after"]["profile"]["catalyst"], 8)
        self.assertEqual(payload["after"]["profile"]["mileage"], 7)
        self.assertTrue(payload["verification"]["ok"])
        self.assertTrue(all(c["ok"] for c in payload["verification"]["checks"]))
        backup = payload["backup"]
        self.assertEqual(backup["kind"], "offline_db")
        self.assertTrue((self.backup_dir / backup["id"] / "bd2.sqlite3").is_file())
        manifest = self.manifest_for(backup["id"])
        self.assertEqual(manifest["operation"], "set-currency")
        self.assertEqual(manifest["accounts"], 2)
        self.assertTrue(manifest["has_db"])

        # 真实落库 + 货币行同步
        self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 12345)
        self.assertEqual(self.fetch_one("SELECT free_jewelry FROM account_profile WHERE account_id=1")[0], 678)
        self.assertEqual(
            self.fetch_one("SELECT count FROM player_item WHERE account_id=1 AND item_type=4 AND item_id=0")[0],
            12345,
        )
        self.assertEqual(
            self.fetch_one("SELECT count FROM player_item WHERE account_id=1 AND item_type=3 AND item_id=0")[0],
            678,
        )

        # 备份里保有旧值（证明“写前备份”）
        bconn = sqlite3.connect(str(self.backup_dir / backup["id"] / "bd2.sqlite3"))
        try:
            self.assertEqual(bconn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(bconn.execute("SELECT gold FROM account_profile WHERE account_id=1").fetchone()[0], 1000)
            self.assertEqual(
                bconn.execute("SELECT count FROM player_item WHERE account_id=1 AND item_type=4 AND item_id=0").fetchone()[0],
                1000,
            )
        finally:
            bconn.close()

        # 归零也合法，并且有效值必须等于 0（不能被旧的 item 行 max 语义顶回去）
        payload = self.run_json("set-currency", "--slot", "1", "--gold", "0", "--free-jewelry", "0", "--yes", "--json")
        self.assertEqual(payload["after"]["user"]["Gold"], 0)
        self.assertEqual(payload["after"]["user"]["FreeJewelry"], 0)
        self.assertEqual(
            self.fetch_one("SELECT count FROM player_item WHERE account_id=1 AND item_type=4 AND item_id=0")[0], 0
        )
        self.assertEqual(len(self.backup_ids()), 2)

    def test_set_currency_offline_non_active_slot_allocates_missing_currency_rows(self):
        payload = self.run_json(
            "set-currency", "--slot", "2", "--gold", "55", "--free-jewelry", "66", "--yes", "--json",
        )
        self.assertEqual(payload["slot"]["id"], 2)
        self.assertFalse(payload["slot"]["is_active"])
        self.assertEqual(payload["after"]["user"]["Gold"], 55)
        self.assertEqual(payload["after"]["user"]["FreeJewelry"], 66)
        rows = {
            r[0]: (r[1], r[2])
            for r in self.fetch_all(
                "SELECT item_type, inven_index, count FROM player_item WHERE account_id=2 ORDER BY item_type"
            )
        }
        # 写入顺序遵循 --gold 先于 --free-jewelry（与 CLI 参数收集顺序一致）
        self.assertEqual(rows[4], (900, 55))
        self.assertEqual(rows[3], (901, 66))
        self.assertEqual(self.fetch_one("SELECT next_inven_index FROM account WHERE id=2")[0], 902)
        # 当前激活槽位仍为 1（离线指定其它槽位不应改变激活槽位）
        self.assertEqual(self.fetch_one("SELECT value FROM meta WHERE key='current_account'")[0], "1")

    def test_set_level_offline_and_validation(self):
        payload = self.run_json("set-level", "--slot", "1", "60", "--yes", "--json")
        self.assertEqual(payload["before"]["user"]["Level"], 5)
        self.assertEqual(payload["after"]["user"]["Level"], 60)
        self.assertEqual(payload["after"]["profile"]["exp"], 60000)
        self.assertEqual(self.fetch_one("SELECT exp FROM account_profile WHERE account_id=1")[0], 60000)
        self.assertEqual(self.fetch_one("SELECT level_reward FROM account_profile WHERE account_id=1")[0], 60)
        self.assertEqual(payload["backup"]["kind"], "offline_db")
        self.assertEqual(len(self.backup_ids()), 1)

        for level, expected_code in (("0", save_editor.EXIT_USAGE), ("10000", save_editor.EXIT_USAGE)):
            code, out, err = self.run_error("set-level", level, "--yes", "--json", expect_code=expected_code)
            self.assertIn("超出允许范围", out)
        # 失败校验不应改变数据或产生备份
        self.assertEqual(self.fetch_one("SELECT level_reward FROM account_profile WHERE account_id=1")[0], 60)
        self.assertEqual(len(self.backup_ids()), 1)

    def test_grant_item_offline_stackable_and_currencies(self):
        payload = self.run_json(
            "grant-item", "--slot", "1", "--type", "8", "--id", "1000", "--count", "25", "--yes", "--json",
        )
        self.assertEqual(payload["before"]["counts"]["items"], 3)
        self.assertEqual(payload["result"]["Count"], 35)
        self.assertEqual(payload["result"]["InvenIndex"], 102)
        self.assertEqual(payload["after"]["counts"]["items"], 3)  # 同一行累加，不新增行
        self.assertEqual(
            self.fetch_one("SELECT count FROM player_item WHERE account_id=1 AND item_type=8 AND item_id=1000")[0], 35
        )

        payload = self.run_json(
            "grant-item", "--slot", "1", "--type", "4", "--id", "0", "--count", "100", "--yes", "--json",
        )
        self.assertEqual(payload["before"]["user"]["Gold"], 1000)
        self.assertEqual(payload["after"]["user"]["Gold"], 1100)
        self.assertEqual(payload["result"]["Count"], 1100)
        self.assertEqual(payload["after"]["counts"]["items"], 3)

        payload = self.run_json(
            "grant-item", "--slot", "1", "--type", "20", "--id", "0", "--count", "3", "--yes", "--json",
        )
        self.assertEqual(payload["before"]["profile"]["mileage"], 7)
        self.assertEqual(payload["after"]["profile"]["mileage"], 10)
        self.assertEqual(payload["result"]["Count"], 10)
        self.assertEqual(len(self.backup_ids()), 3)

        # 新堆叠类型（无既有行）应分配新的 inven_index 并更新 next_inven_index
        payload = self.run_json(
            "grant-item", "--slot", "1", "--type", "1", "--id", "777", "--count", "4", "--yes", "--json",
        )
        self.assertEqual(payload["result"]["Count"], 4)
        self.assertEqual(payload["result"]["InvenIndex"], 700)
        self.assertEqual(self.fetch_one("SELECT next_inven_index FROM account WHERE id=1")[0], 701)
        self.assertEqual(payload["after"]["counts"]["items"], 4)
        self.assertEqual(payload["after"]["progress"]["packs_unlocked"], 1)

    def test_grant_item_offline_rejects_complex_types_without_side_effects(self):
        before = self.db.read_bytes()
        for item_type in (6, 9, 10, 11, 19, 45, 61, 73):
            code, out, err = self.run_error(
                "grant-item", "--type", str(item_type), "--id", "1", "--count", "1",
                "--yes", "--json", expect_code=save_editor.EXIT_UNSUPPORTED,
            )
            payload = json.loads(out)
            self.assertEqual(payload["exit_code"], save_editor.EXIT_UNSUPPORTED)
            self.assertIn("离线模式不支持发放", payload["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), [])

        # 数量上限校验：发放后超过 MAX_ITEM_COUNT / MAX_CURRENCY
        code, out, err = self.run_error(
            "grant-item", "--slot", "1", "--type", "8", "--id", "1000", "--count", "1000000", "--yes", "--json",
            expect_code=save_editor.EXIT_USAGE,
        )
        self.assertIn("超过允许上限", json.loads(out)["error"])
        code, out, err = self.run_error(
            "grant-item", "--slot", "1", "--type", "4", "--id", "0", "--count", "2000000000", "--yes", "--json",
            expect_code=save_editor.EXIT_USAGE,
        )
        self.assertIn("超出允许范围", json.loads(out)["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), [])

    def test_unlock_all_offline_uses_pack_table_like_service(self):
        payload = self.run_json("unlock-all", "--slot", "1", "--pack-table", str(self.pack), "--yes", "--json")
        # 目标 = 现有 {1} ∪ 可见且 0<Id<10000 的 {1,2,3} = 3；隐藏 2004 与 20000 不新增
        self.assertEqual(payload["result"]["packs"], 3)
        self.assertEqual(payload["before"]["progress"]["packs_unlocked"], 1)
        self.assertEqual(payload["after"]["progress"]["packs_unlocked"], 3)
        self.assertEqual(payload["after"]["progress"]["packs_total"], 3)
        rows = {
            r[0]: (r[1], r[2])
            for r in self.fetch_all(
                "SELECT pack_id, is_buy, clear_quest_count FROM pack_state WHERE account_id=1"
            )
        }
        self.assertEqual(sorted(rows), [1, 2, 3])
        for pid in (1, 2, 3):
            self.assertEqual(rows[pid], (1, 9999))
        self.assertEqual(payload["backup"]["kind"], "offline_db")
        checks = {c["name"] for c in payload["verification"]["checks"]}
        self.assertIn("目标卡带均已解锁", checks)

        # 缺失 PackTable：必须拒绝且不可写入/备份
        before = self.db.read_bytes()
        backups_before = self.backup_ids()
        code, out, err = self.run_error(
            "unlock-all", "--slot", "1", "--pack-table", str(self.root / "missing.jsonl"), "--yes", "--json",
            expect_code=save_editor.EXIT_SAFETY,
        )
        self.assertIn("PackTable.jsonl", json.loads(out)["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), backups_before)

    def test_slot_ops_offline_rename_protect_switch_with_backups(self):
        payload = self.run_json("rename", "2", "新副档", "--yes", "--json")
        self.assertEqual(payload["before"]["slot"]["slot_name"], "副档")
        self.assertEqual(payload["after"]["slot"]["slot_name"], "新副档")
        self.assertEqual(self.fetch_one("SELECT slot_name FROM account WHERE id=2")[0], "新副档")
        self.assertEqual(payload["backup"]["kind"], "offline_db")

        code, out, err = self.run_error("rename", "2", "新副档", "--yes", "--json", expect_code=save_editor.EXIT_USAGE)
        self.assertIn("未发生变化", json.loads(out)["error"])
        code, out, err = self.run_error("rename", "2", "   ", "--yes", "--json", expect_code=save_editor.EXIT_USAGE)
        self.assertIn("不能为空", json.loads(out)["error"])
        code, out, err = self.run_error("rename", "2", "a\nb", "--yes", "--json", expect_code=save_editor.EXIT_USAGE)

        payload = self.run_json("protect", "2", "on", "--yes", "--json")
        self.assertFalse(payload["before"]["slot"]["is_protected"])
        self.assertTrue(payload["after"]["slot"]["is_protected"])
        self.assertEqual(self.fetch_one("SELECT is_protected FROM account WHERE id=2")[0], 1)
        code, out, err = self.run_error("protect", "2", "on", "--yes", "--json", expect_code=save_editor.EXIT_USAGE)
        self.assertIn("无需写入", json.loads(out)["error"])

        payload = self.run_json("switch", "2", "--yes", "--json")
        self.assertEqual(payload["before"]["slot"]["id"], 2)
        self.assertFalse(payload["before"]["slot"]["is_active"])
        self.assertTrue(payload["after"]["slot"]["is_active"])
        self.assertEqual(self.fetch_one("SELECT value FROM meta WHERE key='current_account'")[0], "2")
        code, out, err = self.run_error("switch", "2", "--yes", "--json", expect_code=save_editor.EXIT_USAGE)
        self.assertIn("已是当前激活槽位", json.loads(out)["error"])

        payload = self.run_json("list", "--json")
        self.assertEqual(payload["active_slot_id"], 2)
        self.assertEqual(payload["slots"][1]["slot"]["slot_name"], "新副档")
        self.assertTrue(payload["slots"][1]["slot"]["is_active"])
        self.assertEqual(len(self.backup_ids()), 3)

    def test_dry_run_never_writes_or_backs_up(self):
        before_bytes = self.db.read_bytes()
        before_fp = self.db_fingerprint()
        cases = [
            ("set-currency", "--slot", "1", "--gold", "5", "--dry-run", "--json"),
            ("set-level", "--slot", "1", "9", "--dry-run", "--json"),
            ("grant-item", "--slot", "1", "--type", "8", "--id", "1000", "--count", "5", "--dry-run", "--json"),
            ("unlock-all", "--slot", "1", "--pack-table", str(self.pack), "--dry-run", "--json"),
            ("rename", "2", "演练改名", "--dry-run", "--json"),
            ("protect", "2", "on", "--dry-run", "--json"),
            ("switch", "2", "--dry-run", "--json"),
            ("backup", "--name", "演练备份", "--dry-run", "--json"),
        ]
        for case in cases:
            payload = self.run_json(*case)
            self.assertTrue(payload["dry_run"], msg=case)
            self.assertNotIn("backup", payload, msg=case)
            if case[0] != "backup":
                self.assertIn("before", payload, msg=case)
                self.assertIn("plan", payload, msg=case)
        self.assertEqual(self.db.read_bytes(), before_bytes)
        self.assertEqual(self.db_fingerprint(), before_fp)
        self.assertEqual(self.backup_ids(), [])

        # restore 的 dry-run 同样不写、不产生安全备份
        bid = self.run_json("backup", "--name", "演练快照", "--json")["backup"]["id"]
        self.run_json("set-currency", "--slot", "1", "--gold", "777", "--yes", "--json")
        snap_before = self.db.read_bytes()
        backups_before = self.backup_ids()
        payload = self.run_json("restore", bid, "--dry-run", "--yes", "--json")
        self.assertTrue(payload["dry_run"])
        self.assertEqual(self.db.read_bytes(), snap_before)
        self.assertEqual(self.backup_ids(), backups_before)

    def test_confirmation_required_cancel_and_accept(self):
        before_bytes = self.db.read_bytes()
        # 非交互且未 --yes：退出码 3、JSON 错误、无写入/无备份
        code, payload, err = self.run_error_json(
            "set-currency", "--slot", "1", "--gold", "5", "--json", expect_code=save_editor.EXIT_CONFIRM,
        )
        self.assertIn("--yes", payload["error"])
        self.assertEqual(self.db.read_bytes(), before_bytes)
        self.assertEqual(self.backup_ids(), [])

        # 交互终端输入 n：取消，无写入/无备份
        code, out, err = self.run_cli("set-currency", "--slot", "1", "--gold", "5", tty_text="n\n")
        self.assertEqual(code, save_editor.EXIT_CONFIRM, msg=out + err)
        self.assertIn("确认执行以上修改", out)
        self.assertIn("已取消操作", err)
        self.assertEqual(self.db.read_bytes(), before_bytes)
        self.assertEqual(self.backup_ids(), [])

        # 交互终端输入 y：执行
        code, out, err = self.run_cli("set-currency", "--slot", "1", "--gold", "5", tty_text="y\n")
        self.assertEqual(code, 0, msg=out + err)
        self.assertIn("已创建离线数据库快照", out)
        self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 5)
        self.assertEqual(len(self.backup_ids()), 1)

        # JSON + 交互取消：stdout 必须仍是合法 JSON
        code, out, err = self.run_cli("set-level", "--slot", "1", "9", "--json", tty_text="n\n")
        self.assertEqual(code, save_editor.EXIT_CONFIRM)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("已取消", payload["error"])

    def test_validation_errors_are_nonzero_and_side_effect_free(self):
        before = self.db.read_bytes()
        cases = [
            (("set-currency", "--gold", "-1", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("set-currency", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("set-currency", "--gold", "2000000001", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("set-level", "0", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("set-level", "10000", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("grant-item", "--type", "8", "--id", "1000", "--count", "0", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("grant-item", "--type", "0", "--id", "1000", "--count", "1", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("set-currency", "--slot", "99", "--gold", "1", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("show", "99", "--json"), save_editor.EXIT_USAGE),
            (("switch", "99", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("rename", "99", "x", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("protect", "99", "on", "--yes", "--json"), save_editor.EXIT_USAGE),
            (("send-mail", "--item", "3:0:100", "--yes", "--json"), save_editor.EXIT_UNSUPPORTED),
            (("restore", "no_such_snapshot", "--yes", "--json"), save_editor.EXIT_ERROR),
        ]
        for argv, expected in cases:
            code, payload, err = self.run_error_json(*argv, expect_code=expected)
            self.assertFalse(payload["ok"], msg=argv)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), [])

        # 离线 send-mail 即使参数合法也必须在任何写入/备份之前被拒绝
        code, out, err = self.run_error("send-mail", "--item", "3:0:100", "--yes", expect_code=save_editor.EXIT_UNSUPPORTED)
        self.assertIn("离线模式不支持 send-mail", err)
        self.assertEqual(self.backup_ids(), [])

    def test_offline_integrity_lock_and_runtime_guards(self):
        # 1) 数据库不存在
        missing = self.root / "nope.sqlite3"
        code, payload, err = self.run_error_json(
            "show", "--db", str(missing), "--json", use_db=False, expect_code=save_editor.EXIT_SAFETY,
        )
        self.assertIn("不存在", payload["error"])
        # 2) 损坏文件
        corrupt = self.root / "corrupt.sqlite3"
        corrupt.write_bytes(b"NOT_A_SQLITE_FILE" * 100)
        corrupt_before = corrupt.read_bytes()
        code, payload, err = self.run_error_json(
            "list", "--db", str(corrupt), "--json", use_db=False, expect_code=save_editor.EXIT_SAFETY,
        )
        self.assertIn("损坏", payload["error"])
        self.assertEqual(corrupt.read_bytes(), corrupt_before)
        # 3) 空 SQLite（缺核心表）
        empty = self.root / "empty.sqlite3"
        ec = sqlite3.connect(str(empty))
        ec.execute("CREATE TABLE t(x INTEGER)")
        ec.commit()
        ec.close()
        code, payload, err = self.run_error_json(
            "list", "--db", str(empty), "--json", use_db=False, expect_code=save_editor.EXIT_SAFETY,
        )
        self.assertIn("缺少核心表", payload["error"])

        before = self.db.read_bytes()
        # 0) 多槽位且未指定 --slot：离线写入拒绝（不猜测激活槽位，避免误改 admin/其它存档）
        code, payload, err = self.run_error_json(
            "set-currency", "--gold", "5", "--yes", "--json", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertIn("多个槽位", payload["error"])
        self.assertIn("--slot", payload["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), [])
        # 只读 show 仍可按当前激活槽位读取（此处 active=1）
        self.assertEqual(self.run_json("show", "--json")["slot"]["id"], 1)
        # 离线模式不接受 auth 用户参数
        code, payload, err = self.run_error_json(
            "show", "--user", "admin", "--json", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertIn("仅用于在线模式", payload["error"])

        # 4) 游戏运行中 -> 离线写入拒绝
        with mock.patch.object(save_editor, "game_running", return_value=True):
            code, payload, err = self.run_error_json(
                "set-currency", "--slot", "1", "--gold", "5", "--yes", "--json", expect_code=save_editor.EXIT_SAFETY,
            )
            self.assertIn("游戏客户端", payload["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), [])

        # 5) 未显式 --db 且 Admin 端口可连接（服务端仍在运行）-> 拒绝；显式 --db 则跳过端口探测
        env = {"BD2_STATE_DB": str(self.db)}
        with mock.patch.object(save_editor, "_admin_port_reachable", return_value=True):
            code, payload, err = self.run_error_json(
                "set-currency", "--slot", "1", "--gold", "5", "--yes", "--json",
                use_db=False, env=env, expect_code=save_editor.EXIT_SAFETY,
            )
            self.assertIn("服务端仍在运行", payload["error"])
            self.assertEqual(self.db.read_bytes(), before)
            self.assertEqual(self.backup_ids(), [])
            # 显式 --db 时按约定跳过端口探测（仍执行锁/完整性/游戏检查）
            payload = self.run_json(
                "set-currency", "--slot", "1", "--gold", "5", "--yes", "--json", env=env,
            )
            self.assertEqual(payload["slot"]["id"], 1)
            self.assertTrue(any("跳过 Admin 端口探测" in w for w in payload["warnings"]))
            self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 5)

        # 6) 另一连接持有写锁 -> 拒绝且不改数据（显式 --db 仍必须过锁检查）
        lock = sqlite3.connect(str(self.db), isolation_level=None, timeout=1, check_same_thread=False)
        lock.execute("BEGIN IMMEDIATE")
        try:
            snap = self.db.read_bytes()
            code, payload, err = self.run_error_json(
                "set-currency", "--slot", "1", "--gold", "6", "--yes", "--json", expect_code=save_editor.EXIT_SAFETY,
            )
            self.assertIn("占用/锁定", payload["error"])
            self.assertEqual(self.db.read_bytes(), snap)
        finally:
            lock.execute("ROLLBACK")
            lock.close()

    def test_backup_list_restore_roundtrip_and_safety_backup(self):
        created = self.run_json("backup", "--name", "手动基线A", "--note", "单元测试", "--json")
        backup = created["backup"]
        self.assertEqual(backup["kind"], "offline_db")
        self.assertEqual(backup["accounts"], 2)
        self.assertTrue((self.backup_dir / backup["id"] / "bd2.sqlite3").is_file())
        manifest = self.manifest_for(backup["id"])
        self.assertEqual(manifest["name"], "手动基线A")
        self.assertEqual(manifest["note"], "单元测试")
        self.assertEqual(manifest["operation"], "backup")
        self.assertEqual(len(manifest["db_sha256"]), 64)
        self.assertTrue(manifest["has_db"])

        # 改变状态（会产生自动备份）
        self.run_json("set-currency", "--slot", "1", "--gold", "999", "--yes", "--json")
        self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 999)
        self.assertEqual(len(self.backup_ids()), 2)

        listing = self.run_json("backups", "--json")
        ids = {b["id"]: b for b in listing["backups"]}
        self.assertIn(backup["id"], ids)
        self.assertEqual(ids[backup["id"]]["kind"], "offline_db")
        self.assertEqual(ids[backup["id"]]["name"], "手动基线A")

        restored = self.run_json("restore", backup["id"], "--yes", "--json")
        self.assertEqual(restored["before"]["user"]["Gold"], 999)
        self.assertEqual(restored["after"]["user"]["Gold"], 1000)
        self.assertEqual(restored["after"]["profile"]["exp"], 5000)
        self.assertTrue(restored["verification"]["ok"])
        checks = {c["name"]: c for c in restored["verification"]["checks"]}
        self.assertTrue(checks["账号数一致"]["ok"])
        self.assertTrue(checks["核心表行数一致"]["ok"])
        safety = restored["backup"]
        self.assertNotEqual(safety["id"], backup["id"])
        self.assertEqual(safety["kind"], "offline_db")
        self.assertIn("还原前自动备份", safety["name"])
        self.assertTrue((self.backup_dir / safety["id"] / "bd2.sqlite3").is_file())
        # 安全备份必须保存“还原前”的 999
        sconn = sqlite3.connect(str(self.backup_dir / safety["id"] / "bd2.sqlite3"))
        try:
            self.assertEqual(sconn.execute("SELECT gold FROM account_profile WHERE account_id=1").fetchone()[0], 999)
        finally:
            sconn.close()
        self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 1000)
        self.assertEqual(self.fetch_one("PRAGMA integrity_check")[0], "ok")

    def test_restore_accepts_baseline_style_snapshot_directory(self):
        # 在基线根目录构造一个“服务端 baseline 格式”的快照（bd2.sqlite3 + manifest.json）
        snap_dir = self.baseline_dir / "legacy_baseline_001"
        snap_dir.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(self.db))
        dst = sqlite3.connect(str(snap_dir / "bd2.sqlite3"))
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.execute("UPDATE account_profile SET gold=222 WHERE account_id=1")
            dst.execute("UPDATE player_item SET count=222 WHERE account_id=1 AND item_type=4 AND item_id=0")
            dst.commit()
        finally:
            dst.close()
            src.close()
        now = int(time.time() * 1000)
        (snap_dir / "manifest.json").write_text(json.dumps({
            "id": "legacy_baseline_001",
            "name": "旧基线",
            "note": "baseline-style fixture",
            "created_at": now,
            "created_at_text": "2026-01-01 00:00:00",
            "accounts": 2,
            "has_db": True,
            "size_bytes": (snap_dir / "bd2.sqlite3").stat().st_size,
        }, ensure_ascii=False), encoding="utf-8")
        listing = self.run_json("backups", "--json")
        kinds = {b["id"]: b["kind"] for b in listing["backups"]}
        self.assertEqual(kinds.get("legacy_baseline_001"), "baseline")

        self.run_json("set-currency", "--slot", "1", "--gold", "333", "--yes", "--json")
        restored = self.run_json("restore", "legacy_baseline_001", "--yes", "--json")
        self.assertEqual(restored["result"]["snapshot"]["kind"], "baseline")
        self.assertEqual(restored["after"]["user"]["Gold"], 222)
        self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 222)

    def test_restore_offline_rejects_corrupt_snapshot_and_traversal_and_locked(self):
        bid = self.run_json("backup", "--json")["backup"]["id"]
        snap_db = self.backup_dir / bid / "bd2.sqlite3"
        snap_db.write_bytes(b"corrupted snapshot bytes")
        before = self.db.read_bytes()
        backups_before = self.backup_ids()
        code, out, err = self.run_error("restore", bid, "--yes", "--json", expect_code=save_editor.EXIT_SAFETY)
        payload = json.loads(out)
        self.assertIn("校验失败", payload["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), backups_before)

        for bad_id in ("../escape", "..", "a/b", "x y", ""):
            code, out, err = self.run_error("restore", bad_id, "--yes", "--json", expect_code=save_editor.EXIT_USAGE)
            self.assertEqual(json.loads(out)["exit_code"], save_editor.EXIT_USAGE)
        self.assertEqual(self.db.read_bytes(), before)

        # 重新准备一个有效快照用于锁/游戏/确认闸门测试
        bid2 = self.run_json("backup", "--name", "good", "--json")["backup"]["id"]
        backups_before = self.backup_ids()
        code, out, err = self.run_cli("restore", bid2, "--json")
        self.assertEqual(code, save_editor.EXIT_CONFIRM, msg=out + err)
        self.assertFalse(json.loads(out)["ok"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), backups_before)

        with mock.patch.object(save_editor, "game_running", return_value=True):
            code, out, err = self.run_error("restore", bid2, "--yes", "--json", expect_code=save_editor.EXIT_SAFETY)
            self.assertIn("游戏客户端", json.loads(out)["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), backups_before)

        lock = sqlite3.connect(str(self.db), isolation_level=None, timeout=1, check_same_thread=False)
        lock.execute("BEGIN IMMEDIATE")
        try:
            code, out, err = self.run_error("restore", bid2, "--yes", "--json", expect_code=save_editor.EXIT_SAFETY)
            self.assertIn("占用/锁定", json.loads(out)["error"])
        finally:
            lock.execute("ROLLBACK")
            lock.close()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), backups_before)

    def test_restore_without_existing_database_creates_it_from_snapshot(self):
        bid = self.run_json("backup", "--json")["backup"]["id"]
        backup_db = self.backup_dir / bid / "bd2.sqlite3"
        # 备份创建后没有其它写入；把当前库移走，模拟“库丢失，从离线快照恢复”
        archived = self.root / "state" / "bd2.sqlite3.archived"
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(self.db) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        shutil.move(str(self.db), str(archived))
        payload = self.run_json("restore", bid, "--yes", "--json")
        self.assertIsNone(payload["before"])
        self.assertIsNone(payload["backup"])
        self.assertEqual(payload["after"]["slot"]["id"], 1)
        self.assertEqual(payload["after"]["user"]["Gold"], 1000)
        self.assertTrue(self.db.is_file())
        self.assertTrue(backup_db.is_file())
        self.assertEqual(self.fetch_one("SELECT gold FROM account_profile WHERE account_id=1")[0], 1000)

    def test_backup_failure_aborts_write_and_verification_failure_reports_backup(self):
        before = self.db.read_bytes()
        with mock.patch.object(
            save_editor, "_make_offline_backup",
            side_effect=save_editor.EditorError("模拟备份失败", save_editor.EXIT_BACKUP),
        ):
            code, payload, err = self.run_error_json(
                "set-currency", "--slot", "1", "--gold", "42", "--yes", "--json", expect_code=save_editor.EXIT_BACKUP,
            )
        self.assertIn("模拟备份失败", payload["error"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.backup_ids(), [])

        # 模拟“写入函数什么都没做”：写入后读回校验失败，退出码 8，错误必须带上备份，可供恢复。
        with mock.patch.object(save_editor, "_offline_set_currency", return_value=None):
            code, payload, err = self.run_error_json(
                "set-currency", "--slot", "1", "--gold", "42", "--yes", "--json", expect_code=save_editor.EXIT_VERIFY,
            )
        self.assertIn("读回验证失败", payload["error"])
        self.assertIn("backup", payload)
        self.assertEqual(payload["backup"]["kind"], "offline_db")
        self.assertTrue((self.backup_dir / payload["backup"]["id"] / "bd2.sqlite3").is_file())
        failed = [c for c in payload["details"]["checks"] if not c["ok"]]
        self.assertTrue(failed)
        self.assertIn("读回金币", failed[0]["name"])
        self.assertEqual(self.db.read_bytes(), before)

    def test_json_and_human_error_envelopes(self):
        missing = str(self.root / "missing.sqlite3")
        code, payload, err = self.run_error_json(
            "show", "--db", missing, "--json", use_db=False, expect_code=save_editor.EXIT_SAFETY,
        )
        self.assertEqual(payload["command"], "show")
        self.assertEqual(payload["mode"], "offline")
        self.assertEqual(payload["exit_code"], save_editor.EXIT_SAFETY)
        self.assertIn("不存在", payload["error"])

        code, out, err = self.run_cli("show", "--db", missing, use_db=False)
        self.assertEqual(code, save_editor.EXIT_SAFETY)
        self.assertEqual(out.strip(), "")
        self.assertIn("错误：", err)
        self.assertIn("不存在", err)

        # 参数错误由 argparse 拦截 -> 退出码 2（无 JSON 承诺）
        code, out, err = self.run_cli("no-such-command")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)


# ---------------------------------------------------------------------------
# 在线模式测试（真实 Admin Handler + 临时沙盒 + 随机端口）
# ---------------------------------------------------------------------------
class _OnlineBase(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        import threading as _threading
        from http.server import ThreadingHTTPServer

        import admin
        from domain import auth_accounts

        self.main_slot = self.env.seed_fresh_account("测试主档", activate=True)
        self.admin_user = auth_accounts.ensure_default_admin()
        self.password = str(admin.config.get("auth.default_admin_password", "admin123"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), admin.Handler)
        self._thread = _threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        finally:
            super().tearDown()

    # ---- 助手 ----
    def run_cli(self, *args: str, password: str | None = None, username: str = "admin",
                base: str | None = None, json_mode: bool = True, use_password: bool = True,
                tty_text: str | None = None, env: dict | None = None):
        argv = ["--url", base or self.base, "--username", username]
        if use_password:
            argv += ["--password", self.password if password is None else password]
        argv += list(args)
        if json_mode:
            argv.append("--json")
        out, err = io.StringIO(), io.StringIO()
        stdin = _FakeTTY(tty_text or "") if tty_text is not None else io.StringIO("")

        # Admin Handler 在服务端线程中会 print 业务日志；测试把非主线程 print 丢弃，
        # 避免污染本进程内 CLI 的 stdout（真实部署中服务端是独立进程）。
        real_print = builtins.print

        def fake_print(*a, **k):
            if threading.current_thread() is threading.main_thread():
                return real_print(*a, **k)
            return None

        env_patch = mock.patch.dict(os.environ, env or {}, clear=False)
        with env_patch, mock.patch("builtins.print", new=fake_print), \
                mock.patch.object(sys, "stdin", stdin), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = save_editor.main(argv)
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *args: str, **kwargs):
        code, out, err = self.run_cli(*args, **kwargs)
        self.assertEqual(code, 0, msg=f"argv={args}\nstdout={out}\nstderr={err}")
        try:
            payload = json.loads(out)
        except Exception as exc:
            self.fail(f"stdout 不是合法 JSON: {exc}\nstdout={out[:2000]}\nstderr={err[:1000]}")
        self.assertNotIn(self.password, out)
        self.assertNotIn(self.password, err)
        return payload

    def run_error_json(self, *args: str, expect_code: int | None = None, **kwargs):
        code, out, err = self.run_cli(*args, **kwargs)
        self.assertNotEqual(code, 0, msg=f"预期失败但成功: {args}\n{out[:500]}")
        if expect_code is not None:
            self.assertEqual(code, expect_code, msg=f"argv={args}\nstdout={out}\nstderr={err}")
        try:
            payload = json.loads(out)
        except Exception as exc:
            self.fail(f"错误输出不是 JSON: {exc}\nstdout={out[:2000]}\nstderr={err[:1000]}")
        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("exit_code"), code)
        return code, payload, err

    def baseline_ids(self) -> list[str]:
        from domain import baseline as baseline_dom
        return [str(x.get("id")) for x in baseline_dom.list_baselines()]

    def admin_state(self) -> dict:
        import admin
        return admin.export_state(int(self.main_slot["id"]))

    def current_account_id(self) -> int:
        from store.repos import account_repo
        return int(account_repo.current_account_id())

    def new_slot(self, name: str = "副档") -> dict:
        from domain import slots as slots_dom
        return slots_dom.create_fresh_slot(name, activate=False, auth_user_id=int(self.admin_user["id"]))

    def copy_profile(self, account_id: int) -> dict:
        from store.repos import account_repo
        prof = account_repo.get_profile(int(account_id))
        return {k: prof.get(k) for k in ("gold", "free_jewelry", "jewelry", "catalyst", "mileage", "exp", "level_reward")}


class TestSaveEditorOnline(_OnlineBase):
    def test_auth_failures_rbac_missing_password_and_server_unreachable(self):
        wrong = "definitely-wrong-password-xyz"
        code, payload, err = self.run_error_json(
            "list", password=wrong, expect_code=save_editor.EXIT_AUTH,
        )
        self.assertIn("登录失败", payload["error"])
        self.assertNotIn(wrong, payload["error"] + err)
        self.assertEqual(self.baseline_ids(), [])

        from domain import auth_accounts
        auth_accounts.register_user("saveed_player", "player-pass-123")
        code, payload, err = self.run_error_json(
            "list", username="saveed_player", password="player-pass-123",
            expect_code=save_editor.EXIT_AUTH,
        )
        self.assertIn("管理员", payload["error"])
        self.assertEqual(self.baseline_ids(), [])

        # 未提供密码且非交互、环境变量为空 -> 参数错误
        with mock.patch.dict(os.environ, {"BD2_SAVE_EDITOR_PASSWORD": ""}, clear=False):
            code, out, err = self.run_cli("list", use_password=False)
        self.assertEqual(code, save_editor.EXIT_USAGE, msg=out + err)
        self.assertIn("密码", json.loads(out)["error"])

        # 服务端未运行（随机空闲端口已关闭）-> 专用退出码 + 明确启动指引
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        code, payload, err = self.run_error_json(
            "list", base=f"http://127.0.0.1:{dead_port}", expect_code=save_editor.EXIT_CONNECT,
        )
        self.assertIn("无法连接服务端", payload["error"])
        self.assertIn("BD2Launcher", payload["error"])
        self.assertIn("启动", payload["error"])

        # 非法地址 -> 参数错误
        code, payload, err = self.run_error_json(
            "list", base="ftp://127.0.0.1:1", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertNotIn(self.password, payload.get("error", ""))

    def test_list_show_and_limited_non_active_slot(self):
        listing = self.run_json("list")
        self.assertEqual(listing["mode"], "online")
        self.assertEqual(listing["active_slot_id"], int(self.main_slot["id"]))
        self.assertEqual(len(listing["slots"]), 1)
        active = listing["slots"][0]
        self.assertTrue(active["slot"]["is_active"])
        self.assertFalse(active["detail_limited"])
        self.assertEqual(active["slot"]["slot_name"], "测试主档")
        self.assertEqual(active["level"], 1)
        self.assertGreaterEqual(active["counts"]["characters"], 1)

        shown = self.run_json("show")
        self.assertFalse(shown["detail_limited"])
        summary = shown["summary"]
        self.assertEqual(summary["slot"]["id"], int(self.main_slot["id"]))
        self.assertEqual(summary["user"]["Level"], 1)
        self.assertEqual(summary["user"]["UserId"], shown["slot"]["user_id"])
        self.assertIn("jewelry", summary["profile"])
        self.assertGreaterEqual(summary["progress"]["packs_total"], 2)
        self.assertGreaterEqual(summary["counts"]["tutorials"], 0)

        slot2 = self.new_slot("副档")
        listing = self.run_json("list")
        self.assertEqual(len(listing["slots"]), 2)
        second = next(s for s in listing["slots"] if s["slot"]["id"] == int(slot2["id"]))
        self.assertTrue(second["detail_limited"])
        self.assertIsNone(second["level"])
        self.assertFalse(second["slot"]["is_active"])

        shown2 = self.run_json("show", "--slot", str(slot2["id"]))
        self.assertTrue(shown2["detail_limited"])
        self.assertIsNone(shown2["summary"]["profile"])
        self.assertIsNone(shown2["summary"]["user"]["Level"])
        self.assertIn("仅当前激活槽位", shown2["summary"]["note"])
        shown3 = self.run_json("show", "--slot", str(slot2["id"]))  # --slot 可用
        self.assertEqual(shown3["slot"]["id"], int(slot2["id"]))
        self.run_error_json("show", "--slot", "99999", expect_code=save_editor.EXIT_USAGE)

    def test_set_currency_online_backup_readback_and_restore(self):
        before_profile = self.copy_profile(int(self.main_slot["id"]))
        payload = self.run_json(
            "set-currency", "--gold", "4321", "--free-jewelry", "77", "--jewelry", "5",
            "--catalyst", "6", "--mileage", "7", "--yes",
        )
        backup = payload["backup"]
        self.assertEqual(backup["kind"], "baseline")
        self.assertTrue(backup["has_db"])
        self.assertIn(backup["id"], self.baseline_ids())
        self.assertTrue((self.env.backups_dir / backup["id"] / "manifest.json").is_file())
        self.assertTrue((self.env.backups_dir / backup["id"] / "bd2.sqlite3").is_file())
        self.assertEqual(payload["before"]["user"]["Gold"], before_profile["gold"])
        self.assertEqual(payload["after"]["user"]["Gold"], 4321)
        self.assertEqual(payload["after"]["user"]["FreeJewelry"], 77)
        self.assertEqual(payload["after"]["profile"]["jewelry"], 5)
        self.assertEqual(payload["after"]["profile"]["catalyst"], 6)
        self.assertEqual(payload["after"]["profile"]["mileage"], 7)
        self.assertTrue(all(c["ok"] for c in payload["verification"]["checks"]))

        prof = self.copy_profile(int(self.main_slot["id"]))
        self.assertEqual((prof["gold"], prof["free_jewelry"], prof["jewelry"], prof["catalyst"], prof["mileage"]), (4321, 77, 5, 6, 7))

        # 从写前备份还原：应回到旧值，且服务端自动生成安全备份（可再次回滚）
        restored = self.run_json("restore", backup["id"], "--yes")
        self.assertEqual(restored["before"]["user"]["Gold"], 4321)
        self.assertEqual(restored["after"]["user"]["Gold"], payload["before"]["user"]["Gold"])
        self.assertEqual(restored["after"]["user"]["FreeJewelry"], payload["before"]["user"]["FreeJewelry"])
        auto = restored["backup"]
        self.assertTrue(auto["is_auto"])
        self.assertEqual(auto["kind"], "baseline")
        self.assertIn(auto["id"], self.baseline_ids())
        self.assertTrue(all(c["ok"] for c in restored["verification"]["checks"]))
        self.assertEqual(restored["result"]["restored"], backup["id"])
        prof2 = self.copy_profile(int(self.main_slot["id"]))
        self.assertEqual(prof2["gold"], payload["before"]["user"]["Gold"])

        # 用 --include-config 再还原一次（数据库 + 运营/服务端配置）应成功
        restored2 = self.run_json("restore", backup["id"], "--include-config", "--yes")
        self.assertTrue(restored2["result"]["restore_ops"])
        self.assertTrue(restored2["result"]["restore_db"])
        self.assertEqual(restored2["after"]["user"]["Gold"], payload["before"]["user"]["Gold"])

    def test_set_level_grant_and_unlock_all_online(self):
        payload = self.run_json("set-level", "50", "--yes")
        self.assertEqual(payload["after"]["user"]["Level"], 50)
        self.assertEqual(payload["after"]["profile"]["exp"], 50000)
        prof = self.copy_profile(int(self.main_slot["id"]))
        self.assertEqual((prof["level_reward"], prof["exp"]), (50, 50000))
        self.assertEqual(payload["backup"]["kind"], "baseline")

        # 普通堆叠道具
        before_items = self.run_json("show")["summary"]["counts"]["items"]
        state_before = self.admin_state()
        type8_before = sum(
            int(i.get("Count") or 0) for i in state_before["items"]
            if int(i.get("Type") or 0) == 8 and int(i.get("Id") or 0) == 1000
        )
        payload = self.run_json("grant-item", "--type", "8", "--id", "1000", "--count", "25", "--yes")
        self.assertGreaterEqual(payload["after"]["counts"]["items"], before_items)
        self.assertEqual(payload["result"]["Count"], type8_before + 25)
        state = self.admin_state()
        total = sum(int(i.get("Count") or 0) for i in state["items"] if int(i.get("Type") or 0) == 8 and int(i.get("Id") or 0) == 1000)
        self.assertEqual(total, type8_before + 25)
        self.assertIn("读回道具总数按发放数量增加", {c["name"] for c in payload["verification"]["checks"]})

        # 金币发放
        before_gold = payload["after"]["user"]["Gold"]
        payload = self.run_json("grant-item", "--type", "4", "--id", "0", "--count", "100", "--yes")
        self.assertEqual(payload["after"]["user"]["Gold"], before_gold + 100)
        self.assertEqual(payload["result"]["Count"], before_gold + 100)

        # 复杂类型：发放一个当前未拥有的基础角色，读回应 +1
        import gamedata
        from store.repos import roster_repo
        aid = int(self.main_slot["id"])
        owned = {int(c.get("Id") or 0) for c in roster_repo.list_chars(aid)}
        unowned = next((int(r["Id"]) for r in gamedata.base_char_table() if int(r["Id"]) not in owned), None)
        self.assertIsNotNone(unowned, "测试夹具应至少存在一个未拥有的基础角色")
        before = self.run_json("show")["summary"]
        payload = self.run_json("grant-item", "--type", "6", "--id", str(unowned), "--count", "1", "--yes")
        self.assertEqual(payload["after"]["counts"]["characters"], before["counts"]["characters"] + 1)
        self.assertEqual(payload["backup"]["kind"], "baseline")
        self.assertIn("服务端返回成功", {c["name"] for c in payload["verification"]["checks"]})

        # 全解锁卡带
        payload = self.run_json("unlock-all", "--yes")
        target = payload["result"]["packs"]
        self.assertGreaterEqual(target, 2)
        self.assertGreaterEqual(payload["after"]["progress"]["packs_unlocked"], target)
        self.assertGreaterEqual(payload["after"]["progress"]["packs_total"], target)
        self.assertIn("读回已解锁卡带数", {c["name"] for c in payload["verification"]["checks"]})
        # 记录在案的备份数应等于写操作次数（每次写前均自动备份）
        self.assertEqual(len(self.baseline_ids()), 5)

    def test_send_mail_online_and_validation(self):
        before = self.run_json("show")["summary"]
        payload = self.run_json(
            "send-mail", "--item", "3:0:500", "--title", "存档修改器测试邮件", "--message", "hello",
            "--yes",
        )
        self.assertEqual(payload["after"]["counts"]["mails"], before["counts"]["mails"] + 1)
        self.assertEqual(payload["result"]["unread"], payload["after"]["counts"]["mails"])
        self.assertEqual(payload["backup"]["kind"], "baseline")
        self.assertIn("邮件数量增加", {c["name"] for c in payload["verification"]["checks"]})
        from store.repos import mail_mission_repo
        mails = mail_mission_repo.list_active_mails(int(self.main_slot["id"]), int(time.time() * 1000))
        self.assertTrue(any("存档修改器测试邮件" in str(m.get("TitleText") or "") for m in mails))

        # 参数错误：在登录/备份前拒绝
        backups_before = self.baseline_ids()
        code, payload2, err = self.run_error_json(
            "send-mail", "--yes", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertIn("--item", payload2["error"])
        code, payload2, err = self.run_error_json(
            "send-mail", "--item", "not-a-spec", "--yes", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertEqual(self.baseline_ids(), backups_before)

        # dry-run 不发邮件、不备份
        payload3 = self.run_json("send-mail", "--item", "3:0:1", "--dry-run")
        self.assertTrue(payload3["dry_run"])
        self.assertEqual(payload3["before"]["counts"]["mails"], payload["after"]["counts"]["mails"])
        self.assertEqual(self.baseline_ids(), backups_before)

    def test_switch_rename_protect_and_non_active_edit_guard(self):
        slot2 = self.new_slot("副档")
        sid = int(slot2["id"])
        self.assertEqual(self.current_account_id(), int(self.main_slot["id"]))

        # 在线模式不能直接改非激活槽位：在备份之前就拒绝
        backups_before = self.baseline_ids()
        code, payload, err = self.run_error_json(
            "set-currency", "--slot", str(sid), "--gold", "5", "--yes",
            expect_code=save_editor.EXIT_UNSUPPORTED,
        )
        self.assertIn("只能修改目标用户的当前激活槽位", payload["error"])
        self.assertIn("switch", payload["error"])
        self.assertEqual(self.baseline_ids(), backups_before)

        # 切换槽位（写前备份）
        switched = self.run_json("switch", str(sid), "--yes")
        self.assertEqual(switched["before"]["slot"]["id"], sid)
        self.assertFalse(switched["before"]["slot"]["is_active"])
        self.assertTrue(switched["after"]["slot"]["is_active"])
        self.assertEqual(self.current_account_id(), sid)
        self.assertEqual(switched["backup"]["kind"], "baseline")

        # 切换后即可编辑
        payload = self.run_json("set-currency", "--gold", "333", "--yes")
        self.assertEqual(payload["slot"]["id"], sid)
        self.assertEqual(payload["after"]["user"]["Gold"], 333)
        self.assertEqual(self.copy_profile(sid)["gold"], 333)

        # 重命名 / 保护 / 解除保护
        renamed = self.run_json("rename", str(sid), "新副档", "--yes")
        self.assertEqual(renamed["before"]["slot"]["slot_name"], "副档")
        self.assertEqual(renamed["after"]["slot"]["slot_name"], "新副档")
        protected = self.run_json("protect", str(sid), "on", "--yes")
        self.assertTrue(protected["after"]["slot"]["is_protected"])
        self.assertEqual(self.run_json("show")["summary"]["slot"]["slot_name"], "新副档")
        self.assertEqual(self.run_json("show")["summary"]["slot"]["is_protected"], True)
        unprotected = self.run_json("protect", str(sid), "off", "--yes")
        self.assertFalse(unprotected["after"]["slot"]["is_protected"])

        # 无变化操作 / 重复切换 -> 参数级错误且不产生备份
        count = len(self.baseline_ids())
        self.run_error_json("rename", str(sid), "新副档", "--yes", expect_code=save_editor.EXIT_USAGE)
        self.run_error_json("protect", str(sid), "off", "--yes", expect_code=save_editor.EXIT_USAGE)
        self.run_error_json("switch", str(sid), "--yes", expect_code=save_editor.EXIT_USAGE)
        self.run_error_json("rename", "99999", "x", "--yes", expect_code=save_editor.EXIT_USAGE)
        self.run_error_json("switch", "99999", "--yes", expect_code=save_editor.EXIT_USAGE)
        self.assertEqual(len(self.baseline_ids()), count)

        # 切回原槽位
        back = self.run_json("switch", str(self.main_slot["id"]), "--yes")
        self.assertEqual(back["after"]["slot"]["id"], int(self.main_slot["id"]))
        self.assertEqual(self.current_account_id(), int(self.main_slot["id"]))
        listing = self.run_json("list")
        self.assertEqual(listing["active_slot_id"], int(self.main_slot["id"]))

    def test_dry_run_confirmation_and_validation_online(self):
        # dry-run：不生成备份、不改数据
        before_profile = self.copy_profile(int(self.main_slot["id"]))
        backups_before = self.baseline_ids()
        payload = self.run_json("set-currency", "--gold", "9999", "--dry-run")
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["plan"]["set"], {"gold": 9999})
        self.assertEqual(payload["before"]["user"]["Gold"], before_profile["gold"])
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)
        self.assertEqual(self.baseline_ids(), backups_before)

        # 非交互且未 --yes：退出码 3，无备份、无写入
        code, payload2, err = self.run_error_json(
            "set-currency", "--gold", "9999", expect_code=save_editor.EXIT_CONFIRM,
        )
        self.assertIn("--yes", payload2["error"])
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)
        self.assertEqual(self.baseline_ids(), backups_before)

        # 交互确认 n：取消
        code, out, err = self.run_cli("set-level", "30", json_mode=False, tty_text="n\n")
        self.assertEqual(code, save_editor.EXIT_CONFIRM, msg=out + err)
        self.assertIn("确认执行以上修改", out)
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)
        self.assertEqual(self.baseline_ids(), backups_before)

        # 交互确认 y（人类模式）：执行并打印备份
        code, out, err = self.run_cli("set-level", "30", json_mode=False, tty_text="y\n")
        self.assertEqual(code, 0, msg=out + err)
        self.assertIn("已创建服务端 baseline 快照", out)
        self.assertEqual(self.copy_profile(int(self.main_slot["id"]))["level_reward"], 30)
        self.assertEqual(len(self.baseline_ids()), len(backups_before) + 1)

        # 校验错误在登录/备份之前拒绝
        current = self.copy_profile(int(self.main_slot["id"]))
        count = len(self.baseline_ids())
        cases = [
            ("set-currency", "--gold", "-1", "--yes"),
            ("set-currency", "--gold", "2000000001", "--yes"),
            ("set-currency", "--yes"),
            ("set-level", "0", "--yes"),
            ("set-level", "10000", "--yes"),
            ("grant-item", "--type", "8", "--id", "1000", "--count", "0", "--yes"),
            ("grant-item", "--type", "0", "--id", "1000", "--count", "1", "--yes"),
        ]
        for argv in cases:
            self.run_error_json(*argv, expect_code=save_editor.EXIT_USAGE)
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), current)
        self.assertEqual(len(self.baseline_ids()), count)

    def test_backup_backups_restore_errors_and_dry_run(self):
        created = self.run_json("backup", "--name", "在线测试基线", "--note", "n")
        backup = created["backup"]
        self.assertEqual(backup["kind"], "baseline")
        self.assertEqual(backup["name"], "在线测试基线")
        self.assertTrue(backup["has_db"])
        self.assertIn(backup["id"], self.baseline_ids())
        manifest = json.loads((self.env.backups_dir / backup["id"] / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["has_db"])
        self.assertEqual(manifest["name"], "在线测试基线")

        listing = self.run_json("backups")
        self.assertTrue(any(b["id"] == backup["id"] for b in listing["backups"]))
        self.assertEqual(len(listing["backups"]), len(self.baseline_ids()))

        # dry-run 不产生新备份
        before_ids = self.baseline_ids()
        payload = self.run_json("backup", "--name", "不应创建", "--dry-run")
        self.assertTrue(payload["dry_run"])
        self.assertEqual(self.baseline_ids(), before_ids)

        # restore 不存在的快照：失败且无副作用；dry-run 不产生安全备份
        before_profile = self.copy_profile(int(self.main_slot["id"]))
        self.run_error_json("restore", "no-such-snapshot", "--yes", expect_code=save_editor.EXIT_ERROR)
        self.run_error_json("restore", "no-such-snapshot", "--dry-run", expect_code=save_editor.EXIT_ERROR)
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)
        self.assertEqual(self.baseline_ids(), before_ids)

        dry = self.run_json("restore", backup["id"], "--dry-run", "--yes")
        self.assertTrue(dry["dry_run"])
        self.assertEqual(self.baseline_ids(), before_ids)
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)

        # restore 交互取消：不产生安全备份、不改数据
        code, out, err = self.run_cli("restore", backup["id"], tty_text="n\n")
        self.assertEqual(code, save_editor.EXIT_CONFIRM, msg=out + err)
        self.assertEqual(self.baseline_ids(), before_ids)
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)

    def test_online_backup_failure_and_readback_verification_failure(self):
        before_profile = self.copy_profile(int(self.main_slot["id"]))
        before_ids = self.baseline_ids()
        with mock.patch.object(
            save_editor, "_online_backup",
            side_effect=save_editor.EditorError("模拟服务端备份失败", save_editor.EXIT_BACKUP),
        ):
            code, payload, err = self.run_error_json(
                "set-currency", "--gold", "123", "--yes", expect_code=save_editor.EXIT_BACKUP,
            )
        self.assertIn("模拟服务端备份失败", payload["error"])
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)
        self.assertEqual(self.baseline_ids(), before_ids)

        # 模拟服务端“声称成功但未实际写入”：读回验证必须失败，错误带自动备份 ID
        with mock.patch.object(
            save_editor.AdminClient, "set_currency",
            return_value={"ok": True, "changed": {"gold": 123}},
        ):
            code, payload, err = self.run_error_json(
                "set-currency", "--gold", "123", "--yes", expect_code=save_editor.EXIT_VERIFY,
            )
        self.assertIn("读回验证失败", payload["error"])
        self.assertIn("backup", payload)
        self.assertEqual(payload["backup"]["kind"], "baseline")
        self.assertIn(payload["backup"]["id"], self.baseline_ids())
        failed = [c for c in payload["details"]["checks"] if not c["ok"]]
        self.assertTrue(failed)
        self.assertEqual(failed[0]["name"], "读回金币")
        self.assertEqual(self.copy_profile(int(self.main_slot["id"])), before_profile)

    def test_multi_user_default_target_is_player_not_admin(self):
        """真实部署常见 admin + alice：默认目标必须是玩家，而不是管理员自己的存档。"""
        from domain import auth_accounts

        player = auth_accounts.register_user("alice", "alice-pass")
        player_id = int(player["id"])
        player_aid = int(player["account_id"])
        admin_id = int(self.admin_user["id"])
        admin_aid = int(self.main_slot["id"])
        self.assertNotEqual(player_aid, admin_aid)

        users = self.run_json("users")
        by_name = {u["username"]: u for u in users["users"]}
        self.assertIn("admin", by_name)
        self.assertIn("alice", by_name)
        self.assertEqual(by_name["alice"]["id"], player_id)
        self.assertEqual(by_name["alice"]["account_id"], player_aid)
        self.assertNotEqual(by_name["alice"]["role"], "admin")
        self.assertEqual(users["default_target_auto"], "alice")
        self.assertEqual(by_name["admin"]["id"], admin_id)
        self.assertEqual(by_name["admin"]["account_id"], admin_aid)

        # 默认 list/show 解析到唯一玩家 alice（不展示/不触碰 admin 的存档）
        listing = self.run_json("list")
        self.assertEqual(listing["target_user"]["id"], player_id)
        self.assertEqual(listing["target_user"]["username"], "alice")
        self.assertTrue(listing["target_user"]["defaulted"])
        self.assertEqual(listing["active_slot_id"], player_aid)
        self.assertEqual([s["slot"]["id"] for s in listing["slots"]], [player_aid])
        self.assertNotIn(admin_aid, [s["slot"]["id"] for s in listing["slots"]])
        shown = self.run_json("show")
        self.assertEqual(shown["target_user"]["username"], "alice")
        self.assertEqual(shown["slot"]["id"], player_aid)
        self.assertNotEqual(shown["slot"]["slot_name"], "测试主档")

        admin_before = self.copy_profile(admin_aid)
        player_before = self.copy_profile(player_aid)
        # 默认写：必须改 alice，admin 存档保持原样
        payload = self.run_json("set-currency", "--gold", "4321", "--yes")
        self.assertEqual(payload["target_user"]["username"], "alice")
        self.assertEqual(payload["slot"]["id"], player_aid)
        self.assertEqual(payload["after"]["user"]["Gold"], 4321)
        self.assertEqual(self.copy_profile(player_aid)["gold"], 4321)
        self.assertEqual(self.copy_profile(admin_aid), admin_before)

        # 显式 --user admin：才改管理员自己的存档
        payload = self.run_json("--user", "admin", "set-currency", "--gold", "55", "--yes")
        self.assertEqual(payload["target_user"]["username"], "admin")
        self.assertFalse(payload["target_user"]["defaulted"])
        self.assertEqual(payload["slot"]["id"], admin_aid)
        self.assertEqual(payload["after"]["user"]["Gold"], 55)
        self.assertEqual(self.copy_profile(admin_aid)["gold"], 55)
        self.assertEqual(self.copy_profile(player_aid)["gold"], 4321)

        # --target-user-id 与 --user 等价；同样只改玩家
        payload = self.run_json("--target-user-id", str(player_id), "set-level", "40", "--yes")
        self.assertEqual(payload["target_user"]["username"], "alice")
        self.assertFalse(payload["target_user"]["defaulted"])
        self.assertEqual(payload["after"]["user"]["Level"], 40)
        self.assertEqual(self.copy_profile(player_aid)["level_reward"], 40)
        self.assertEqual(self.copy_profile(admin_aid)["level_reward"], admin_before["level_reward"])
        shown_admin = self.run_json("--user", "admin", "show")
        self.assertEqual(shown_admin["target_user"]["username"], "admin")
        self.assertEqual(shown_admin["slot"]["slot_name"], "测试主档")
        self.assertEqual(shown_admin["slot"]["id"], admin_aid)

        # 未知用户 / 未知 auth_user_id -> 参数错误（不产生写入或备份）
        count = len(self.baseline_ids())
        code, payload, err = self.run_error_json(
            "--user", "ghost_user", "list", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertIn("alice", payload["error"])  # 错误中列出可用用户名
        self.run_error_json("--target-user-id", "99999", "list", expect_code=save_editor.EXIT_USAGE)
        # --user 与 --target-user-id 互斥（argparse 退出码 2）
        code, out, err = self.run_cli("--user", "admin", "--target-user-id", str(admin_id), "list")
        self.assertEqual(code, 2)
        # baseline 是服务端级操作，不接受目标用户参数
        self.run_error_json("--user", "admin", "backups", expect_code=save_editor.EXIT_USAGE)
        self.run_error_json("--user", "alice", "backup", expect_code=save_editor.EXIT_USAGE)
        self.run_error_json("--user", "alice", "restore", "any", "--yes", expect_code=save_editor.EXIT_USAGE)
        self.assertEqual(len(self.baseline_ids()), count)
        self.assertEqual(self.copy_profile(admin_aid), {
            "gold": 55, "free_jewelry": admin_before["free_jewelry"], "jewelry": admin_before["jewelry"],
            "catalyst": admin_before["catalyst"], "mileage": admin_before["mileage"],
            "exp": admin_before["exp"], "level_reward": admin_before["level_reward"],
        })

    def test_multi_player_ambiguity_and_target_user_slot_operations(self):
        from domain import auth_accounts, slots as slots_dom
        from store.repos import auth_repo

        p1 = auth_accounts.register_user("playerone", "player-one-pass")
        p2 = auth_accounts.register_user("playertwo", "player-two-pass")
        p1_id, p1_aid = int(p1["id"]), int(p1["account_id"])
        p2_id, p2_aid = int(p2["id"]), int(p2["account_id"])
        admin_id = int(self.admin_user["id"])
        admin_aid = int(self.main_slot["id"])

        # 多个玩家账号且未指定目标：必须拒绝，列出候选，且不产生任何备份
        code, payload, err = self.run_error_json("list", expect_code=save_editor.EXIT_USAGE)
        self.assertIn("多个玩家账号", payload["error"])
        self.assertIn("playerone", payload["error"])
        self.assertIn("playertwo", payload["error"])
        self.assertIn("--user", payload["error"])
        self.assertEqual(self.baseline_ids(), [])
        admin_profile_before = self.copy_profile(admin_aid)
        p1_profile_before = self.copy_profile(p1_aid)
        p2_profile_before = self.copy_profile(p2_aid)
        code, payload, err = self.run_error_json(
            "set-currency", "--gold", "1", "--yes", expect_code=save_editor.EXIT_USAGE,
        )
        self.assertEqual(self.baseline_ids(), [])
        self.assertEqual(self.copy_profile(admin_aid), admin_profile_before)
        users = self.run_json("users")
        self.assertIsNone(users["default_target_auto"])

        # 显式选择后才可操作；每个目标只看到自己的槽位
        listing = self.run_json("--user", "playerone", "list")
        self.assertEqual(listing["target_user"]["id"], p1_id)
        self.assertEqual([s["slot"]["id"] for s in listing["slots"]], [p1_aid])
        listing2 = self.run_json("--target-user-id", str(p2_id), "list")
        self.assertEqual(listing2["target_user"]["username"], "playertwo")
        self.assertEqual([s["slot"]["id"] for s in listing2["slots"]], [p2_aid])

        # 给 playerone 建第二个槽位；切换目标用户的激活槽位必须只影响 playerone
        slot2 = slots_dom.create_fresh_slot("玩家一副档", activate=False, auth_user_id=p1_id)
        slot2_id = int(slot2["id"])
        admin_active_before = self.current_account_id()
        admin_auth_before = int(auth_repo.get_by_id(admin_id)["account_id"])
        switched = self.run_json("--user", "playerone", "switch", str(slot2_id), "--yes")
        self.assertEqual(switched["target_user"]["username"], "playerone")
        self.assertEqual(switched["before"]["slot"]["id"], slot2_id)
        self.assertFalse(switched["before"]["slot"]["is_active"])
        self.assertTrue(switched["after"]["slot"]["is_active"])
        self.assertEqual(int(auth_repo.get_by_id(p1_id)["account_id"]), slot2_id)
        self.assertEqual(int(auth_repo.get_by_id(admin_id)["account_id"]), admin_auth_before)
        self.assertEqual(self.current_account_id(), admin_active_before)
        # playerone 的另一个槽位与 playertwo 均未被误改
        self.assertEqual(self.copy_profile(p1_aid), p1_profile_before)
        self.assertEqual(self.copy_profile(p2_aid), p2_profile_before)
        self.assertEqual(self.copy_profile(admin_aid), admin_profile_before)

        # 对目标用户的非激活槽位做在线数据写入仍应被拒绝，并提示 switch
        code, payload, err = self.run_error_json(
            "--user", "playerone", "set-currency", "--slot", str(p1_aid), "--gold", "5", "--yes",
            expect_code=save_editor.EXIT_UNSUPPORTED,
        )
        self.assertIn("只能修改目标用户的当前激活槽位", payload["error"])
        self.assertIn("switch", payload["error"])

        # 重命名 / 保护目标用户的槽位（target_user_id 随请求头传递，所有权校验通过）
        renamed = self.run_json("--user", "playerone", "rename", str(slot2_id), "玩家一副档改名", "--yes")
        self.assertEqual(renamed["target_user"]["username"], "playerone")
        self.assertEqual(renamed["after"]["slot"]["slot_name"], "玩家一副档改名")
        self.assertEqual(self.run_json("--user", "playerone", "show")["slot"]["slot_name"], "玩家一副档改名")
        protected = self.run_json("--user", "playerone", "protect", str(slot2_id), "on", "--yes")
        self.assertTrue(protected["after"]["slot"]["is_protected"])

        # 显式目标的货币写入命中 playerone 的新激活槽位，而不是 admin / p2
        payload = self.run_json("--user", "playerone", "set-currency", "--gold", "333", "--yes")
        self.assertEqual(payload["slot"]["id"], slot2_id)
        self.assertEqual(payload["after"]["user"]["Gold"], 333)
        self.assertEqual(self.copy_profile(slot2_id)["gold"], 333)
        self.assertEqual(self.copy_profile(admin_aid), admin_profile_before)
        self.assertEqual(self.copy_profile(p2_aid), p2_profile_before)
        self.assertEqual(self.copy_profile(p1_aid), p1_profile_before)
        # admin 自己的槽位列表仍是 admin 自己拥有的（只有主档）
        admin_listing = self.run_json("--user", "admin", "list")
        self.assertEqual([s["slot"]["id"] for s in admin_listing["slots"]], [admin_aid])
        # 所有写操作都已有 baseline 备份
        self.assertGreaterEqual(len(self.baseline_ids()), 4)


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""PvP / Colosseum 脚本对手单元测试（纯逻辑 + 离线 gamedata + 临时配置）。

覆盖：
1. 默认配置加载 / 完整校验（含逐项 gamedata 一致性）；
2. 环境变量配置路径、按 mtime/大小热加载、reload；
3. JSON 非法 / 文件缺失 / 语义非法 → 校验拒绝 + 运行期安全默认回退与清晰日志；
4. 加权、分数段、模式、指定首选、轮换（round_robin）与注入 RNG 的确定性；
5. PvP / Colosseum 快照字段完整性及与 gamedata/协议字段的对应（角色/服装/等级/装备/觉醒/增益/祝福）；
6. 固定/随机种子策略、加权随机阵容、显式 hp/buff 覆盖；
7. 只读 CLI validate / list / match 的 JSON 输出与退出码。

不触碰真实数据库、真实存档、users.json、网络或真实服务端；所有配置均写入临时目录。
"""
from __future__ import annotations

import collections
import contextlib
import copy
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.fixtures.sandbox import SERVER_DIR  # noqa: F401  （导入时把 server/ 加入 sys.path）

import gamedata
from domain import pvp_bots

DEFAULT_CONFIG_FILE = SERVER_DIR / "config" / "pvp_bots.json"
CLI_PATH = SERVER_DIR / "tools" / "pvp_bots_cli.py"
ROOT_DIR = SERVER_DIR.parent


# ------------------------------------------------------------------ 测试辅助
def _read_default_raw() -> dict:
    with open(DEFAULT_CONFIG_FILE, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _minimal_bot(**overrides) -> dict:
    """结构最小但 gamedata 合法的对手；costume 省略以验证默认服装解析。"""
    bot = {
        "id": "unit_bot",
        "name": "单元测试对手",
        "owner_index": 99009001,
        "user_id": "Bot_Unit",
        "enemy_exp": 500,
        "vp": 1300,
        "rank": 4,
        "portrait_costume_id": 64701,
        "match": {
            "modes": ["pvp", "colosseum"],
            "vp_min": 0,
            "vp_max": None,
            "weight": 1.0,
        },
        "lineups": [
            {
                "characters": [
                    {"char_id": 6470, "level": 5},
                    {"char_id": 6480, "level": 5},
                ]
            }
        ],
        "buff_stats": [],
    }
    bot.update(overrides)
    return bot


def _raw_config(bots=None, **overrides) -> dict:
    raw = {
        "schema_version": 1,
        "enabled": True,
        "bots": bots if bots is not None else [_minimal_bot()],
    }
    raw.update(overrides)
    return raw


def _write_config(directory, name: str, raw: dict | None = None, *, text: str | None = None) -> str:
    """写临时配置；显式推进 mtime，保证热加载测试不依赖系统时钟精度。"""
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    old_mtime = path.stat().st_mtime_ns if path.exists() else None
    content = text if text is not None else json.dumps(raw, ensure_ascii=False, indent=2)
    path.write_text(content, encoding="utf-8")
    target_ns = max(time.time_ns(), (old_mtime + 1_000_000_000) if old_mtime is not None else 0)
    os.utime(path, ns=(target_ns, target_ns))
    return str(path)


def _load_raw(raw: dict, directory, name: str = "cfg.json", **kwargs) -> pvp_bots.LoadedConfig:
    return pvp_bots.load_config(_write_config(directory, name, raw), log=False, **kwargs)


def _expected_hp(char_id: int, level: int) -> int:
    crow = gamedata.char_row(char_id) or {}
    growth_id = int(crow.get("CharGrowthId") or 0)
    lv_row = gamedata.char_level_row(growth_id, level) if growth_id > 0 else None
    return int(round(float(crow.get("HealthValue") or 100.0) * (1.0 + float((lv_row or {}).get("Health") or 0.0))))


def _buff_map(entries) -> dict:
    return {
        (int(x.get("BuffCategory") or 0), int(x.get("StatType") or 0)): round(float(x.get("StatValue") or 0.0), 6)
        for x in (entries or [])
    }


def _run_cli(args: list[str], *, config: str | None = None, clear_config_env: bool = True):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if clear_config_env:
        env.pop(pvp_bots.ENV_CONFIG_PATH, None)
    if config is not None:
        env[pvp_bots.ENV_CONFIG_PATH] = config
    return subprocess.run(
        [sys.executable, str(CLI_PATH), *args],
        cwd=str(ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )


# ------------------------------------------------------------------ 配置加载与校验
class TestPvpBotsConfig(unittest.TestCase):
    def test_default_config_loads_and_validates(self):
        # 屏蔽外部可能设置的 BD2_PVP_BOTS_CONFIG，保证测试的是仓库自带默认配置
        env_guard = mock.patch.dict(os.environ, {pvp_bots.ENV_CONFIG_PATH: ""})
        env_guard.start()
        self.addCleanup(env_guard.stop)
        errors, normalized = pvp_bots.validate_config_file()
        self.assertEqual(errors, [], f"默认配置应通过完整校验: {errors}")
        self.assertIsNotNone(normalized)
        self.assertEqual(normalized["schema_version"], 1)
        self.assertEqual(normalized["enabled"], True)
        self.assertEqual(normalized["defaults"]["rotation"], "weighted")
        self.assertEqual(normalized["defaults"]["buff_stats"], "caller")
        self.assertEqual(normalized["defaults"]["battle_seed"]["strategy"], "random")
        self.assertEqual(normalized["matchmaking"]["pvp"]["source"], "bots_first",
                         "默认配置应脚本对手优先，避免本机其他真实账号抢占匹配")
        self.assertEqual(normalized["matchmaking"]["colosseum"]["source"], "bots_first")
        ids = [b["id"] for b in normalized["bots"]]
        self.assertEqual(ids, ["rookie_trainer", "bronze_challenger", "silver_tactician", "gold_champion"])
        self.assertTrue(3 <= len(ids) <= 5, "默认配置应含 3-5 个示例对手")
        owners = [b["owner_index"] for b in normalized["bots"]]
        self.assertEqual(len(owners), len(set(owners)), "owner_index 必须唯一")
        for owner in owners:
            self.assertTrue(pvp_bots.BOT_OWNER_INDEX_MIN <= owner <= pvp_bots.BOT_OWNER_INDEX_MAX)
        uids = [b["user_id"] for b in normalized["bots"]]
        self.assertEqual(len(uids), len(set(uids)), "user_id 必须唯一")
        for bot in normalized["bots"]:
            self.assertIn("pvp", bot["match"]["modes"])
            self.assertIn("colosseum", bot["match"]["modes"])
            self.assertTrue(bot["lineups"], f"{bot['id']} 至少一套阵容")
            self.assertEqual(bot["buff_stats"], "caller", "默认示例对手继承玩家增益，保证与旧镜像/回归测试兼容")
            for lineup in bot["lineups"]:
                self.assertTrue(1 <= len(lineup["characters"]) <= 5)
        # 青铜对手演示加权随机阵容
        bronze = next(b for b in normalized["bots"] if b["id"] == "bronze_challenger")
        self.assertGreaterEqual(len(bronze["lineups"]), 2)
        self.assertNotEqual(bronze["lineups"][0]["weight"], bronze["lineups"][1]["weight"])

        cfg = pvp_bots.load_config(log=False)
        self.assertEqual(cfg.source, "file")
        self.assertEqual(cfg.errors, ())
        self.assertEqual(cfg.path, os.path.abspath(str(DEFAULT_CONFIG_FILE)))
        self.assertEqual(tuple(ids), tuple(b["id"] for b in cfg.bots))
        self.assertEqual(len(cfg.to_dict()["bots"]), len(ids))
        self.assertIsNotNone(cfg.bot_by_id("gold_champion"))
        self.assertIsNone(cfg.bot_by_id("nope"))

    def test_env_path_hot_reload_and_reload(self):
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-hot-") as tmp:
            path = _write_config(tmp, "bots.json", _raw_config([_minimal_bot(id="alpha", user_id="Bot_Alpha")]))
            with mock.patch.dict(os.environ, {pvp_bots.ENV_CONFIG_PATH: path}):
                self.assertEqual(pvp_bots.config_path(), os.path.abspath(path))
                first = pvp_bots.load_config(log=False)
                self.assertEqual(first.source, "file")
                self.assertEqual([b["id"] for b in first.bots], ["alpha"])

                # 编辑文件后无需显式 reload / 重启，下一次 load 自动生效（按 mtime/大小热加载）
                _write_config(
                    tmp, "bots.json",
                    _raw_config([
                        _minimal_bot(id="alpha", user_id="Bot_Alpha"),
                        _minimal_bot(id="beta_longer", owner_index=99009002, user_id="Bot_BetaLonger"),
                    ]),
                )
                second = pvp_bots.load_config(log=False)
                self.assertEqual(second.source, "file")
                self.assertEqual([b["id"] for b in second.bots], ["alpha", "beta_longer"])

                # 改坏 → 回退内置安全默认并给出清晰 [pvp_bots] 日志
                _write_config(tmp, "bots.json", text='{"schema_version": 1, "bots": [ this is not json ]}')
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    broken = pvp_bots.load_config(log=True)
                log_text = buf.getvalue()
                self.assertEqual(broken.source, "fallback")
                self.assertTrue(broken.errors)
                self.assertEqual([b["id"] for b in broken.bots], ["fallback_rookie"])
                self.assertIn("[pvp_bots]", log_text)
                self.assertIn("回退", log_text)
                self.assertIn("JSON 解析失败", log_text)

                # 修复后自动恢复；显式 reload 同样可用
                _write_config(tmp, "bots.json", _raw_config([_minimal_bot(id="alpha", user_id="Bot_Alpha")]))
                fixed = pvp_bots.load_config(log=False)
                self.assertEqual(fixed.source, "file")
                self.assertEqual([b["id"] for b in fixed.bots], ["alpha"])
                forced = pvp_bots.reload_config(path, log=False)
                self.assertEqual(forced.source, "file")
            # 环境变量恢复后回到默认路径
            with mock.patch.dict(os.environ, {pvp_bots.ENV_CONFIG_PATH: ""}):
                self.assertEqual(pvp_bots.config_path(), os.path.abspath(str(DEFAULT_CONFIG_FILE)))

    def test_missing_or_malformed_file_falls_back_safely(self):
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-bad-") as tmp:
            missing = os.path.join(tmp, "does-not-exist.json")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cfg = pvp_bots.load_config(missing, log=True)
            self.assertEqual(cfg.source, "fallback")
            self.assertTrue(any("不存在" in e for e in cfg.errors))
            self.assertIn("[pvp_bots]", buf.getvalue())
            self.assertEqual([b["id"] for b in cfg.bots], ["fallback_rookie"])
            self.assertEqual(cfg.bots[0]["owner_index"], 99000001)
            self.assertEqual(pvp_bots.matchmaking_source("pvp", cfg), "bots_first",
                             "内置安全默认应与默认配置一致：脚本优先")
            self.assertEqual(pvp_bots.matchmaking_source("colosseum", cfg), "bots_first")

            # 坏 JSON：不抛异常，回退默认，且 fallback 自身可正常选择与构建快照
            bad = _write_config(tmp, "bad.json", text="{not valid json at all")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cfg = pvp_bots.load_config(bad, log=True)
            self.assertEqual(cfg.source, "fallback")
            self.assertTrue(any("JSON 解析失败" in e for e in cfg.errors))
            self.assertIn("回退", buf.getvalue())
            fallback_bot = pvp_bots.select_opponent("pvp", 4321, rng=random.Random(1), config=cfg)
            self.assertIsNotNone(fallback_bot)
            self.assertEqual(fallback_bot["id"], "fallback_rookie")
            snap = pvp_bots.build_pvp_enemy(fallback_bot, caller_buff_stats=[{"StatType": 2, "StatValue": 0.3}], seed=5)
            self.assertEqual(snap["EnemyOwnerIndex"], 99000001)
            self.assertEqual(len(snap["EnemyDeckInfo"]), 5)
            self.assertEqual(snap["EnemyBuffStatInfo"], [{"StatType": 2, "StatValue": 0.3}])
            col_snap = pvp_bots.build_colosseum_enemy(fallback_bot, seed=5)
            self.assertEqual(len(col_snap["EnemyDeckInfo"]), 5)
            self.assertEqual(col_snap["EnemyTopPercent"], 50.0)

    def test_semantic_invalid_configs_are_rejected_with_clear_errors(self):
        base = _raw_config([_minimal_bot()])
        errors, normalized = pvp_bots.validate_config(copy.deepcopy(base))
        self.assertEqual(errors, [])
        self.assertEqual(normalized["bots"][0]["lineups"][0]["characters"][0]["costume_id"], 64701,
                         "省略 costume_id 时应按 CharTable.DefaultCostumeId 补全")

        def _set_bot(key, value):
            return lambda r: r["bots"][0].__setitem__(key, value)

        def _set_match(key, value):
            return lambda r: r["bots"][0]["match"].__setitem__(key, value)

        def _set_char(key, value):
            return lambda r: r["bots"][0]["lineups"][0]["characters"][0].__setitem__(key, value)

        cases = [
            ("缺少 schema_version", lambda r: r.pop("schema_version")),
            ("schema_version 不支持", lambda r: r.__setitem__("schema_version", 2)),
            ("未知顶层字段", lambda r: r.__setitem__("botz", [])),
            ("enabled 非布尔", lambda r: r.__setitem__("enabled", "yes")),
            ("bots 为空", lambda r: r.__setitem__("bots", [])),
            ("bots 超量", lambda r: r.__setitem__("bots", [
                _minimal_bot(id=f"b{i}", owner_index=99009000 + i, user_id=f"Bot_{i}") for i in range(65)
            ])),
            ("id 重复", lambda r: r.__setitem__("bots", [
                _minimal_bot(), _minimal_bot(owner_index=99009002, user_id="Bot_Other"),
            ])),
            ("owner_index 重复", lambda r: r.__setitem__("bots", [
                _minimal_bot(), _minimal_bot(id="unit_bot_2", user_id="Bot_Other"),
            ])),
            ("owner_index 落入真实账号段", _set_bot("owner_index", 32000001)),
            ("user_id 重复", lambda r: r.__setitem__("bots", [
                _minimal_bot(),
                _minimal_bot(id="unit_bot_2", owner_index=99009002, user_id="Bot_Unit"),
            ])),
            ("未知 bot 字段", _set_bot("colour", "red")),
            ("id 非 ASCII slug", _set_bot("id", "中文id")),
            ("name 为空", _set_bot("name", "   ")),
            ("guild 非对象", _set_bot("guild", "AI Guild")),
            ("guild.Id 非 0（不能引用真实公会）", _set_bot("guild", {"Id": 7, "Name": "假公会"})),
            ("portrait costume 不存在", _set_bot("portrait_costume_id", 999999)),
            ("portrait 至臻设计不存在", _set_bot("portrait_costume_design_id", 999999)),
            ("portrait 至臻设计与服装不匹配", _set_bot("portrait_costume_design_id", 296)),
            ("top_percent 越界", _set_bot("top_percent", 150)),
            ("bless_id 非数组", _set_bot("bless_id", 1)),
            ("bless_id 不存在", _set_bot("bless_id", [9999])),
            ("vp 为负", _set_bot("vp", -1)),
            ("rank 为 0", _set_bot("rank", 0)),
            ("weight=0", _set_match("weight", 0)),
            ("weight 非数值", _set_match("weight", "3")),
            ("vp_max < vp_min", lambda r: r["bots"][0]["match"].update({"vp_min": 1500, "vp_max": 1400})),
            ("未知 match 字段", _set_match("wieght", 3)),
            ("未知 mode", _set_match("modes", ["raid"])),
            ("modes 为空", _set_match("modes", [])),
            ("preferred_for 非整数", _set_match("preferred_for", ["32000001"])),
            ("preferred 非布尔", _set_match("preferred", "yes")),
            ("fixed seed 缺 value", _set_bot("battle_seed", {"strategy": "fixed"})),
            ("random seed min>max", _set_bot("battle_seed", {"strategy": "random", "min": 20, "max": 10})),
            ("未知 seed 策略", _set_bot("battle_seed", {"strategy": "clock"})),
            ("buff_stats 非法字符串", _set_bot("buff_stats", "player")),
            ("buff 缺 StatValue", _set_bot("buff_stats", [{"StatType": 2}])),
            ("buff 未知字段", _set_bot("buff_stats", [{"StatType": 2, "StatValue": 0.1, "Foo": 1}])),
            ("char_id 不存在", _set_char("char_id", 999999)),
            ("char/costume 不匹配", _set_char("costume_id", 101)),
            ("角色重复", lambda r: r["bots"][0]["lineups"][0].__setitem__("characters", [
                {"char_id": 6470}, {"char_id": 6470},
            ])),
            ("等级超过 gamedata 上限", _set_char("level", 21)),
            ("talent 超过 gamedata 上限", _set_char("talent_level", 99)),
            ("costume_level 超过上限", _set_char("costume_level", 6)),
            ("阵容超过 5 人", lambda r: r["bots"][0]["lineups"][0].__setitem__("characters", [
                {"char_id": cid} for cid in (6470, 6480, 6490, 6500, 6010, 10)
            ])),
            ("装备不存在", _set_char("equips", [{"equip_id": 1}])),
            ("装备等级超限", _set_char("equips", [{"equip_id": 40010, "level": 99}])),
            ("装备词条组不匹配", _set_char("equips", [{
                "equip_id": 40010, "main_options": [{"GroupId": 999999, "Id": 1}],
            }])),
            ("装备 ranks 超过 3 项", _set_char("equips", [{"equip_id": 40010, "ranks": [1, 2, 3, 4]}])),
            ("装备 ranks 非整数", _set_char("equips", [{"equip_id": 40010, "ranks": ["1"]}])),
            ("刻印等级超过上限", _set_char("awake", {"is_awake": True, "imprint_slot_1_level": 11})),
        ]
        for name, mutate in cases:
            with self.subTest(case=name):
                raw = copy.deepcopy(base)
                mutate(raw)
                errs, norm = pvp_bots.validate_config(raw)
                self.assertIsNone(norm, f"{name}: 非法配置不应产出归一化结果")
                self.assertTrue(errs, f"{name}: 应返回明确错误")
                self.assertFalse(any("校验内部错误" in e for e in errs), f"{name}: 不应触发校验器内部异常: {errs}")
                self.assertTrue(
                    all(isinstance(e, str) and e.strip() for e in errs),
                    f"{name}: 错误信息必须为非空字符串",
                )

        # 纯结构校验（check_gamedata=False）只做形状检查；默认加载/CLI 会做完整的 gamedata 校验。
        raw_bad_char = _raw_config([_minimal_bot(lineups=[{"characters": [{"char_id": 999999}]}])])
        errs_structural, _ = pvp_bots.validate_config(raw_bad_char, check_gamedata=False)
        self.assertEqual(errs_structural, [])
        errs_full, _ = pvp_bots.validate_config(raw_bad_char, check_gamedata=True)
        self.assertTrue(any("999999" in e for e in errs_full))

    def test_invalid_semantic_config_falls_back_to_builtin_default(self):
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-bad2-") as tmp:
            raw = _raw_config([_minimal_bot(owner_index=32000001, match={
                "modes": ["pvp"], "weight": 0,
            })])
            path = _write_config(tmp, "invalid.json", raw)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cfg = pvp_bots.load_config(path, log=True)
            log_text = buf.getvalue()
            self.assertEqual(cfg.source, "fallback")
            self.assertEqual([b["id"] for b in cfg.bots], ["fallback_rookie"])
            self.assertTrue(any("owner_index" in e for e in cfg.errors))
            self.assertTrue(any("weight" in e for e in cfg.errors))
            self.assertIn("回退", log_text)
            # 回退后仍能选择（任意 VP）且不会返回非法配置里的对手 owner
            chosen = pvp_bots.select_opponent("pvp", 99999, rng=random.Random(0), config=cfg)
            self.assertIsNotNone(chosen)
            self.assertEqual(chosen["owner_index"], 99000001)
            self.assertNotIn(32000001, [b["owner_index"] for b in cfg.bots])


# ------------------------------------------------------------------ 选择逻辑
class TestPvpBotsSelection(unittest.TestCase):
    def _three_bots(self) -> dict:
        return _raw_config([
            _minimal_bot(id="bot_a", user_id="Bot_A", owner_index=99009001, match={
                "modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": 2000, "weight": 1,
            }),
            _minimal_bot(id="bot_b", user_id="Bot_B", owner_index=99009002, match={
                "modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": 2000, "weight": 3,
            }),
            _minimal_bot(id="bot_c", user_id="Bot_C", owner_index=99009003, match={
                "modes": ["pvp", "colosseum"], "vp_min": 2001, "vp_max": 5000, "weight": 1,
            }),
        ])

    def test_weighted_selection_deterministic_and_bracket_filtered(self):
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-sel-") as tmp:
            cfg = _load_raw(self._three_bots(), tmp)
            # 未显式写 matchmaking 时，默认来源应与默认配置一致为 bots_first
            self.assertEqual(pvp_bots.matchmaking_source("pvp", cfg), "bots_first")
            self.assertEqual(pvp_bots.matchmaking_source("colosseum", cfg), "bots_first")
            # 分数段过滤
            self.assertEqual([b["id"] for b in pvp_bots.eligible_bots("pvp", 1000, config=cfg)], ["bot_a", "bot_b"])
            self.assertEqual([b["id"] for b in pvp_bots.eligible_bots("pvp", 2000, config=cfg)], ["bot_a", "bot_b"])
            self.assertEqual([b["id"] for b in pvp_bots.eligible_bots("pvp", 2001, config=cfg)], ["bot_c"])
            # 分数段完全匹配不到时回退全部模式可用对手（避免自定义区间留空无对手）
            self.assertEqual(
                [b["id"] for b in pvp_bots.eligible_bots("pvp", 99999, config=cfg)],
                ["bot_a", "bot_b", "bot_c"],
            )

            # 同 seed 两次独立选择序列必须一致（注入 random.Random）
            def picks(seed, n=60, vp=1000):
                rng = random.Random(seed)
                return [pvp_bots.select_opponent("pvp", vp, rng=rng, config=cfg)["id"] for _ in range(n)]

            self.assertEqual(picks(2026), picks(2026))
            self.assertNotEqual(picks(2026), picks(2027))
            # seed= 关键字入口同样确定
            self.assertEqual(
                pvp_bots.select_opponent("pvp", 1000, seed=7, config=cfg),
                pvp_bots.select_opponent("pvp", 1000, seed=7, config=cfg),
            )

            # 权重 1:3：大量抽样下 bot_b 明显更常见，且比例接近 3
            rng = random.Random(2026)
            counts = collections.Counter(
                pvp_bots.select_opponent("pvp", 1000, rng=rng, config=cfg)["id"] for _ in range(2400)
            )
            self.assertEqual(set(counts), {"bot_a", "bot_b"})
            ratio = counts["bot_b"] / counts["bot_a"]
            self.assertGreater(ratio, 2.1, f"加权分布异常: {counts}")
            self.assertLess(ratio, 4.2, f"加权分布异常: {counts}")

            # 分数段外只选中 bot_c（单候选确定性）
            self.assertEqual(
                [pvp_bots.select_opponent("pvp", 2500, rng=random.Random(s), config=cfg)["id"] for s in range(10)],
                ["bot_c"] * 10,
            )

            # 返回深拷贝：调用方修改不会污染配置/后续选择
            picked = pvp_bots.select_opponent("pvp", 2500, rng=random.Random(1), config=cfg)
            picked["match"]["weight"] = 999.0
            again = pvp_bots.select_opponent("pvp", 2500, rng=random.Random(1), config=cfg)
            self.assertEqual(again["match"]["weight"], 1.0)

    def test_round_robin_rotation_uses_rotation_index(self):
        raw = self._three_bots()
        raw["defaults"] = {"rotation": "round_robin"}
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-rr-") as tmp:
            cfg = _load_raw(raw, tmp)
            # VP=1000 时候选 [bot_a, bot_b]；按 rotation_index 轮换
            seq2 = [pvp_bots.select_opponent("pvp", 1000, rotation_index=i, config=cfg)["id"] for i in range(6)]
            self.assertEqual(seq2, ["bot_a", "bot_b", "bot_a", "bot_b", "bot_a", "bot_b"])
            # 分数段外候选 [bot_a, bot_b, bot_c]；三轮循环
            seq3 = [pvp_bots.select_opponent("pvp", 99999, rotation_index=i, config=cfg)["id"] for i in range(7)]
            self.assertEqual(seq3, ["bot_a", "bot_b", "bot_c", "bot_a", "bot_b", "bot_c", "bot_a"])
            # 轮换模式下 RNG 不影响结果
            self.assertEqual(
                pvp_bots.select_opponent("pvp", 99999, rotation_index=1, rng=random.Random(9), config=cfg)["id"],
                "bot_b",
            )
            # 负数 rotation_index 也安全（取模）
            self.assertEqual(
                pvp_bots.select_opponent("pvp", 99999, rotation_index=-1, config=cfg)["id"], "bot_c"
            )

    def test_preferred_modes_enabled_and_matchmaking_source(self):
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-pref-") as tmp:
            raw = _raw_config([
                _minimal_bot(id="plain", user_id="Bot_Plain", owner_index=99009001, match={
                    "modes": ["pvp", "colosseum"], "weight": 100,
                }),
                _minimal_bot(id="vip", user_id="Bot_Vip", owner_index=99009002, match={
                    "modes": ["pvp", "colosseum"], "weight": 1, "preferred_for": [32000001],
                }),
            ], matchmaking={"pvp": {"source": "bots_first"}, "colosseum": "bots_only"})
            cfg = _load_raw(raw, tmp)
            self.assertEqual(pvp_bots.matchmaking_source("pvp", cfg), "bots_first")
            self.assertEqual(pvp_bots.matchmaking_source("colosseum", cfg), "bots_only")

            # 指定首选：32000001 只会选到 vip，即使 plain 权重高得多
            rng = random.Random(1)
            self.assertEqual(
                {pvp_bots.select_opponent("pvp", 1000, caller_owner_index=32000001, rng=rng, config=cfg)["id"] for _ in range(40)},
                {"vip"},
            )
            # 其他玩家不会命中 preferred_for，权重 100:1 下 plain 占绝对优势
            rng = random.Random(2)
            counts = collections.Counter(
                pvp_bots.select_opponent("pvp", 1000, caller_owner_index=12345678, rng=rng, config=cfg)["id"]
                for _ in range(300)
            )
            self.assertEqual(set(counts), {"plain", "vip"})
            self.assertGreater(counts["plain"], counts["vip"])

            # 全局首选（preferred: true）对所有调用者生效
            raw2 = _raw_config([
                _minimal_bot(id="plain", user_id="Bot_Plain", owner_index=99009001, match={"weight": 100}),
                _minimal_bot(id="always", user_id="Bot_Always", owner_index=99009002, match={"weight": 1, "preferred": True}),
            ])
            cfg2 = _load_raw(raw2, tmp, name="preferred.json")
            self.assertEqual(
                {pvp_bots.select_opponent("pvp", 1000, caller_owner_index=5, rng=random.Random(i), config=cfg2)["id"] for i in range(10)},
                {"always"},
            )

            # 模式过滤
            raw3 = _raw_config([
                _minimal_bot(id="pvp_only", user_id="Bot_PvpOnly", owner_index=99009001, match={"modes": ["pvp"]}),
                _minimal_bot(id="col_only", user_id="Bot_ColOnly", owner_index=99009002, match={"modes": ["colosseum"]}),
            ])
            cfg3 = _load_raw(raw3, tmp, name="modes.json")
            self.assertEqual([b["id"] for b in pvp_bots.eligible_bots("pvp", 1000, config=cfg3)], ["pvp_only"])
            self.assertEqual([b["id"] for b in pvp_bots.eligible_bots("colosseum", 1000, config=cfg3)], ["col_only"])
            self.assertEqual(pvp_bots.select_opponent("pvp", 1000, rng=random.Random(0), config=cfg3)["id"], "pvp_only")
            self.assertEqual(pvp_bots.select_opponent("colosseum", 1000, rng=random.Random(0), config=cfg3)["id"], "col_only")

            # 单个对手 enabled=false 不参与选择
            raw4 = _raw_config([
                _minimal_bot(id="off", enabled=False, user_id="Bot_Off", owner_index=99009001),
                _minimal_bot(id="on", user_id="Bot_On", owner_index=99009002),
            ])
            cfg4 = _load_raw(raw4, tmp, name="oneoff.json")
            self.assertEqual([b["id"] for b in pvp_bots.eligible_bots("pvp", 1000, config=cfg4)], ["on"])

            # 全局 enabled=false → 等同 players_only，不选任何脚本对手
            raw5 = _raw_config([_minimal_bot()], enabled=False, matchmaking={"pvp": {"source": "bots_only"}})
            cfg5 = _load_raw(raw5, tmp, name="disabled.json")
            self.assertEqual(pvp_bots.matchmaking_source("pvp", cfg5), "players_only")
            self.assertEqual(pvp_bots.matchmaking_source("colosseum", cfg5), "players_only")
            self.assertEqual(pvp_bots.eligible_bots("pvp", 1000, config=cfg5), [])
            self.assertIsNone(pvp_bots.select_opponent("pvp", 1000, rng=random.Random(0), config=cfg5))

            # players_only 来源映射
            raw6 = _raw_config([_minimal_bot()], matchmaking={"pvp": {"source": "players_only"}, "colosseum": {"source": "players_only"}})
            cfg6 = _load_raw(raw6, tmp, name="players.json")
            self.assertEqual(pvp_bots.matchmaking_source("pvp", cfg6), "players_only")
            self.assertEqual(pvp_bots.matchmaking_source("colosseum", cfg6), "players_only")


# ------------------------------------------------------------------ 快照构建
class TestPvpBotsSnapshot(unittest.TestCase):
    def test_default_bot_pvp_snapshot_fields_and_gamedata_consistency(self):
        env_guard = mock.patch.dict(os.environ, {pvp_bots.ENV_CONFIG_PATH: ""})
        env_guard.start()
        self.addCleanup(env_guard.stop)
        cfg = pvp_bots.load_config(log=False)
        bot = pvp_bots.select_opponent("pvp", 1650, rng=random.Random(3), config=cfg)
        self.assertIsNotNone(bot)
        self.assertEqual(bot["id"], "silver_tactician")
        caller_buffs = [{"StatType": 2, "StatValue": 0.5}, {"BuffCategory": 1, "StatType": 4, "StatValue": 0.1}]
        snap = pvp_bots.build_pvp_enemy(bot, caller_buff_stats=caller_buffs, seed=12345)

        required = {
            "EnemyOwnerIndex", "EnemyUserId", "EnemyExp", "EnemyVp", "EnemyRank",
            "EnemyGuildBaseInfo", "EnemyPortraitCostumeId", "EnemyPortraitCostumeDesignId",
            "EnemyDeckInfo", "EnemyCharInfo", "EnemyCostumeInfo", "EnemyEquipInfo",
            "BattleRandomSeed", "EnemyBuffStatInfo", "EnemyAwakeInfo",
        }
        self.assertTrue(required.issubset(snap.keys()), f"PvP 快照缺字段: {required - set(snap)}")
        self.assertEqual(snap["EnemyOwnerIndex"], 99000103)
        self.assertEqual(snap["EnemyUserId"], "Bot_SilverTactician")
        self.assertEqual(snap["EnemyVp"], 1650)
        self.assertEqual(snap["EnemyRank"], 5)
        self.assertEqual(snap["EnemyExp"], 900)
        self.assertEqual(snap["EnemyPortraitCostumeId"], 301)
        self.assertEqual(snap["EnemyPortraitCostumeDesignId"], 0)
        self.assertEqual(set(snap["EnemyGuildBaseInfo"].keys()), {"Id", "Name", "Icon", "IconColor", "Grade"})
        self.assertEqual(snap["EnemyGuildBaseInfo"]["Name"], "星辉学园")
        self.assertTrue(snap["is_ai"])
        self.assertEqual(snap["BotId"], "silver_tactician")
        self.assertEqual(snap["EnemyBuffStatInfo"], caller_buffs, "buff_stats=caller 应继承调用者增益")
        self.assertIsNot(snap["EnemyBuffStatInfo"], caller_buffs, "应复制列表，避免与调用者数据共享")
        self.assertTrue(30000 <= int(snap["BattleRandomSeed"]) <= 699999)
        # 同 seed 构建结果完全确定
        self.assertEqual(snap, pvp_bots.build_pvp_enemy(bot, caller_buff_stats=caller_buffs, seed=12345))

        # 头像服装在 CostumeTable 中真实存在且可战斗
        portrait = gamedata.costume_row(int(snap["EnemyPortraitCostumeId"]))
        self.assertIsNotNone(portrait)
        self.assertGreater(int(portrait.get("MaxLevel") or 0), 0)

        deck = snap["EnemyDeckInfo"]
        chars = snap["EnemyCharInfo"]
        costumes = snap["EnemyCostumeInfo"]
        equips = snap["EnemyEquipInfo"]
        self.assertEqual(len(deck), 5)
        self.assertEqual(len(chars), 5)
        self.assertEqual(len(costumes), 5)
        self.assertEqual([c["Id"] for c in chars], [10, 20, 30, 40, 50])
        self.assertEqual([c["Id"] for c in costumes], [102, 202, 303, 402, 502])
        self.assertEqual(len(equips), 5)
        owner = int(bot["owner_index"])
        base = owner * 100
        for i, (d, ch, co) in enumerate(zip(deck, chars, costumes)):
            self.assertEqual(d["CharInvenIndex"], base + 1 + i)
            self.assertEqual(d["CostumeInvenIndex"], base + 11 + i)
            self.assertEqual(d["Position"], i)
            self.assertEqual(d["Sequence"], i)
            self.assertEqual(d["CostumeSeq"], [])
            self.assertEqual(d["PrioritySkill"], [])
            self.assertEqual(ch["InvenIndex"], base + 1 + i)
            self.assertEqual(ch["UseCostume"], base + 11 + i)
            self.assertEqual(ch["Level"], bot["lineups"][0]["characters"][i]["level"])
            self.assertEqual(ch["Hp"], _expected_hp(ch["Id"], ch["Level"]))
            self.assertEqual(ch["ConnectPotentialCostume"], co["Id"])
            self.assertEqual(ch["ExpiryTime"], 0)
            self.assertIn("TalentLevel", ch)
            self.assertIn("SolidarityReward", ch)
            self.assertEqual(co["InvenIndex"], base + 11 + i)
            self.assertEqual(co["UseChar"], base + 1 + i)
            self.assertGreaterEqual(co["Level"], 1)
            crow = gamedata.char_row(ch["Id"])
            self.assertIsNotNone(crow, f"角色 {ch['Id']} 不在 CharTable")
            c_row = gamedata.costume_row(co["Id"])
            self.assertIsNotNone(c_row, f"服装 {co['Id']} 不在 CostumeTable")
            self.assertEqual(int(c_row.get("UseUniqueCharId") or 0), int(crow.get("UniqueCharId") or 0))

        # 装备字段完整且每一件都能在 gamedata 中校验通过
        char_invens = {c["InvenIndex"] for c in chars}
        for eq in equips:
            self.assertEqual(set(eq.keys()), {"InvenIndex", "UseChar", "KeepFlag", "LockFlag", "BaseInfo"})
            self.assertIn(eq["UseChar"], char_invens)
            info = eq["BaseInfo"]
            self.assertEqual(set(info.keys()), {"Id", "Level", "MainOption", "SubOption", "PrivateOption", "Rank"})
            erow = gamedata.equip_row(int(info["Id"]))
            self.assertIsNotNone(erow, f"装备 {info['Id']} 不在 EquipmentTable")
            self.assertTrue(0 <= int(info["Level"]) <= int(erow.get("MaxLevel") or 0))
            self.assertTrue(info["MainOption"], "主词条不应为空")
            for opt in info["MainOption"] + info["SubOption"]:
                self.assertTrue(gamedata.equip_option_valid(int(opt["GroupId"]), int(opt["Id"])), f"非法词条: {opt}")
            self.assertIsInstance(info["PrivateOption"], dict)
            self.assertIn("GroupId", info["PrivateOption"])
            self.assertIn("Id", info["PrivateOption"])
            self.assertEqual(len(info["Rank"]), 3)
            self.assertGreaterEqual(len(info["SubOption"]), sum(1 for r in info["Rank"] if r > 0))

        # 第一件装备 40010：Lv6 + ranks [2,1,0] → 2 个副词条槽位解锁（与 gamedata.normalize_equip_ranks 一致）
        first = equips[0]
        self.assertEqual(first["UseChar"], base + 1)
        self.assertEqual(first["BaseInfo"]["Id"], 40010)
        self.assertEqual(first["BaseInfo"]["Level"], 6)
        self.assertEqual(first["BaseInfo"]["Rank"], [2, 1, 0])
        self.assertEqual(len(first["BaseInfo"]["SubOption"]), 2)
        self.assertEqual(first["BaseInfo"]["PrivateOption"], {"GroupId": 0, "Id": 0})

        # 觉醒信息与配置一致（仅 拉德尔 Lv15 配置了觉醒）
        self.assertEqual(len(snap["EnemyAwakeInfo"]), 1)
        awake = snap["EnemyAwakeInfo"][0]
        self.assertEqual(awake["UniqueCharId"], gamedata.unique_char_id(10))
        self.assertEqual((awake["ImprintSlot1Level"], awake["ImprintSlot2Level"], awake["ImprintSlot3Level"]), (4, 3, 2))
        self.assertTrue(awake["IsAwake"])
        self.assertEqual(awake["OwnerIndex"], owner)

        # Colosseum 快照：协议字段齐全，DeckInfo 不含 PvP 专属键，祝福/Top% 来自配置
        col = pvp_bots.build_colosseum_enemy(bot, caller_buff_stats=caller_buffs, seed=12345)
        col_required = {
            "EnemyOwnerIndex", "EnemyUserId", "EnemyExp", "EnemyVp", "EnemyGuildBaseInfo",
            "EnemyPortraitCostumeId", "EnemyPortraitCostumeDesignId", "EnemyDeckInfo",
            "EnemyCharInfo", "EnemyCostumeInfo", "EnemyBuffStatInfo", "EnemyAwakeInfo",
            "EnemyBlessId", "BattleRandomSeed", "EnemyTopPercent",
        }
        self.assertTrue(col_required.issubset(col.keys()), f"Colosseum 快照缺字段: {col_required - set(col)}")
        self.assertEqual(col["EnemyBlessId"], [1, 2])
        self.assertEqual(col["EnemyTopPercent"], 20.0)
        self.assertEqual(col["EnemyBuffStatInfo"], caller_buffs)
        self.assertEqual(len(col["EnemyDeckInfo"]), 5)
        for d in col["EnemyDeckInfo"]:
            self.assertEqual(set(d.keys()), {"CharInvenIndex", "Position", "Sequence", "CostumeInvenIndex"})
        self.assertEqual(col["EnemyCharInfo"], snap["EnemyCharInfo"])
        self.assertEqual(col["EnemyEquipInfo"], equips, "Colosseum 内部保留装备快照供回放（协议不下发）")
        self.assertTrue(30000 <= int(col["BattleRandomSeed"]) <= 699999)

    def test_custom_lineups_explicit_buffs_fixed_seed_hp_and_awake(self):
        raw = _raw_config([{
            "id": "custom",
            "name": "自定义脚本对手",
            "owner_index": 99009009,
            "user_id": "Bot_Custom",
            "enemy_exp": 555,
            "vp": 1777,
            "rank": 3,
            "portrait_costume_id": 102,
            "top_percent": 12.5,
            "bless_id": [3, 4],
            "battle_seed": {"strategy": "fixed", "value": 424242},
            "buff_stats": [
                {"BuffCategory": 0, "StatType": 2, "StatValue": 0.25},
                {"BuffCategory": 1, "StatType": 4, "StatValue": 0.1},
            ],
            "match": {"modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": None, "weight": 1.0, "preferred_for": [32000001]},
            "lineups": [
                {
                    "weight": 1,
                    "characters": [
                        {
                            "char_id": 10,
                            "costume_id": 102,
                            "level": 15,
                            "costume_level": 3,
                            "talent_level": 2,
                            "hp": 4321,
                            "awake": {
                                "is_awake": True,
                                "imprint_slot_1_level": 3,
                                "imprint_slot_2_level": 2,
                                "imprint_slot_3_level": 1,
                            },
                            "equips": [
                                {"equip_id": 40010, "level": 6, "ranks": [2, 1]},
                                {"equip_id": 943001, "level": 9},
                            ],
                        },
                        {"char_id": 20, "level": 14, "equips": [{"equip_id": 10010, "level": 2}]},
                        {"char_id": 30, "costume_id": 303, "level": 13},
                    ],
                },
                {"weight": 1, "characters": [{"char_id": 30, "costume_id": 303, "level": 12}]},
            ],
        }])
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-custom-") as tmp:
            cfg = _load_raw(raw, tmp)
            self.assertEqual(cfg.source, "file", cfg.errors)
            bot = pvp_bots.select_opponent("pvp", 1500, caller_owner_index=32000001, rng=random.Random(1), config=cfg)
            self.assertEqual(bot["id"], "custom")
            self.assertEqual([c["costume_id"] for c in bot["lineups"][0]["characters"]], [102, 202, 303],
                             "省略 costume_id 的应解析为角色默认服装")

            # 找一条选中 3 人阵容 A 的 seed（两套阵容等权随机）
            seed_a = None
            for candidate in range(200):
                built = pvp_bots.build_pvp_enemy(
                    bot, caller_buff_stats=[{"StatType": 2, "StatValue": 9.9}], seed=candidate
                )
                if [c["Id"] for c in built["EnemyCharInfo"]] == [10, 20, 30]:
                    seed_a = candidate
                    snap = built
                    break
            self.assertIsNotNone(seed_a, "200 个 seed 内应能选到阵容 A")
            # 两套阵容都能被选到（权重随机阵容生效）
            seen = {
                tuple(c["Id"] for c in pvp_bots.build_pvp_enemy(bot, seed=s)["EnemyCharInfo"])
                for s in range(60)
            }
            self.assertIn((10, 20, 30), seen)
            self.assertIn((30,), seen)

            self.assertEqual(snap["EnemyUserId"], "Bot_Custom")
            self.assertEqual((snap["EnemyOwnerIndex"], snap["EnemyVp"], snap["EnemyRank"], snap["EnemyExp"]),
                             (99009009, 1777, 3, 555))
            self.assertEqual(snap["BattleRandomSeed"], 424242, "固定种子策略应原样下发")
            self.assertEqual(snap["EnemyPortraitCostumeId"], 102)
            self.assertEqual(snap["EnemyPortraitCostumeDesignId"], 0)
            self.assertEqual(snap["EnemyGuildBaseInfo"], {"Id": 0, "Name": "", "Icon": 0, "IconColor": "", "Grade": 0})

            # 显式增益：不继承调用者，BuffCategory=0 时规范化省略（与 pictorial_buff_stats 一致）
            self.assertEqual(_buff_map(snap["EnemyBuffStatInfo"]), {(0, 2): 0.25, (1, 4): 0.1})
            self.assertEqual(snap["EnemyBuffStatInfo"][0], {"StatType": 2, "StatValue": 0.25})
            self.assertEqual(snap["EnemyBuffStatInfo"][1], {"StatType": 4, "StatValue": 0.1, "BuffCategory": 1})

            # hp 覆盖 + 其余按 gamedata 公式
            chars = {c["Id"]: c for c in snap["EnemyCharInfo"]}
            self.assertEqual(chars[10]["Hp"], 4321)
            self.assertEqual(chars[20]["Hp"], _expected_hp(20, 14))
            self.assertEqual(chars[30]["Hp"], _expected_hp(30, 13))
            self.assertEqual(chars[10]["TalentLevel"], 2)
            self.assertEqual(chars[10]["UseCostume"], 99009009 * 100 + 11)

            costumes = {c["Id"]: c for c in snap["EnemyCostumeInfo"]}
            self.assertEqual(costumes[102]["Level"], 3)

            # 装备：40010 ranks [2,1] → 2 个副词条；943001 自动解析专属词条与主词条
            eqs = {e["BaseInfo"]["Id"]: e for e in snap["EnemyEquipInfo"]}
            self.assertEqual(set(eqs), {40010, 943001, 10010})
            self.assertEqual(eqs[40010]["BaseInfo"]["Rank"], [2, 1, 0])
            self.assertEqual(len(eqs[40010]["BaseInfo"]["SubOption"]), 2)
            self.assertEqual(eqs[10010]["UseChar"], 99009009 * 100 + 2)
            exclusive = eqs[943001]
            self.assertIn(exclusive["UseChar"], {99009009 * 100 + 1, 99009009 * 100 + 2, 99009009 * 100 + 3})
            ex_row = gamedata.equip_row(943001)
            self.assertGreater(len(exclusive["BaseInfo"]["MainOption"]), 0)
            self.assertTrue(gamedata.equip_option_valid(
                int(exclusive["BaseInfo"]["PrivateOption"]["GroupId"]),
                int(exclusive["BaseInfo"]["PrivateOption"]["Id"]),
            ), "专属装备应自动解析有效 PrivateOption")
            for opt in exclusive["BaseInfo"]["MainOption"]:
                self.assertTrue(gamedata.equip_option_valid(int(opt["GroupId"]), int(opt["Id"])))
            self.assertGreater(len(ex_row.get("MainOptionGroupId") or []), 0)

            # 觉醒：刻印槽 / IsAwake / OwnerIndex
            self.assertEqual(len(snap["EnemyAwakeInfo"]), 1)
            wake = snap["EnemyAwakeInfo"][0]
            self.assertEqual(wake, {
                "UniqueCharId": 1,
                "ImprintSlot1Level": 3,
                "ImprintSlot2Level": 2,
                "ImprintSlot3Level": 1,
                "IsAwake": True,
                "OwnerIndex": 99009009,
            })

            # 显式祝福与 Top% 在 Colosseum 快照中生效
            col = pvp_bots.build_colosseum_enemy(bot, seed=seed_a)
            self.assertEqual(col["EnemyBlessId"], [3, 4])
            self.assertEqual(col["EnemyTopPercent"], 12.5)
            self.assertEqual(col["BattleRandomSeed"], 424242)
            self.assertEqual(len(col["EnemyAwakeInfo"]), 1)

            # buff_stats=caller 时：传入调用者增益则继承，未传则空列表
            raw_caller = _raw_config([_minimal_bot(id="caller_bot", buff_stats="caller")])
            cfg_caller = _load_raw(raw_caller, tmp, name="caller.json")
            caller_bot = cfg_caller.bots[0]
            given = [{"StatType": 2, "StatValue": 0.4}]
            built_caller = pvp_bots.build_pvp_enemy(caller_bot, caller_buff_stats=given, seed=1)
            self.assertEqual(built_caller["EnemyBuffStatInfo"], given)
            self.assertEqual(pvp_bots.build_pvp_enemy(caller_bot, seed=1)["EnemyBuffStatInfo"], [])

    def test_bot_owner_index_helper_rejects_real_range(self):
        self.assertEqual(pvp_bots.bot_owner_index({"owner_index": 99000101}), 99000101)
        self.assertEqual(pvp_bots.bot_owner_index({"owner_index": 32000001}), 0)
        self.assertEqual(pvp_bots.bot_owner_index({"owner_index": 98999999}), 0)
        self.assertEqual(pvp_bots.bot_owner_index({"owner_index": 100000000}), 0)
        self.assertEqual(pvp_bots.bot_owner_index({}), 0)

    def test_explicit_equipment_options_and_int_seed_shorthand(self):
        """显式 main/sub/private 词条、ranks 归一化与整数种子简写都应端到端生效。"""
        raw = _raw_config([_minimal_bot(
            id="explicit_eq",
            name="显式词条测试",
            owner_index=99009021,
            battle_seed=987654,
            match={"modes": ["pvp"], "weight": 1},
            lineups=[{"characters": [
                {
                    "char_id": 10,
                    "level": 5,
                    "equips": [
                        {
                            "equip_id": 40010,
                            "level": 2,
                            "main_options": [
                                {"GroupId": 1040010, "Id": 3},
                                {"GroupId": 2040010, "Id": 10},
                            ],
                            "sub_options": [
                                {"GroupId": 40000, "Id": 2},
                                {"GroupId": 40000, "Id": 3},
                            ],
                            "ranks": [2, 1],
                        },
                        {
                            "equip_id": 943001,
                            "level": 1,
                            "private_option": {"GroupId": 3943001, "Id": 4},
                        },
                    ],
                }
            ]}],
        )])
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-explicit-") as tmp:
            cfg = _load_raw(raw, tmp)
            self.assertEqual(cfg.source, "file", cfg.errors)
            bot = cfg.bots[0]
            # 整数种子简写 → fixed 策略
            self.assertEqual(bot["battle_seed"], {"strategy": "fixed", "value": 987654})
            snap = pvp_bots.build_pvp_enemy(bot, seed=1)
            self.assertEqual(snap["BattleRandomSeed"], 987654)
            equips = {int(e["BaseInfo"]["Id"]): e for e in snap["EnemyEquipInfo"]}
            self.assertEqual(set(equips), {40010, 943001})
            first = equips[40010]["BaseInfo"]
            self.assertEqual(first["MainOption"], [
                {"GroupId": 1040010, "Id": 3},
                {"GroupId": 2040010, "Id": 10},
            ])
            self.assertEqual(first["SubOption"], [
                {"GroupId": 40000, "Id": 2},
                {"GroupId": 40000, "Id": 3},
            ])
            self.assertEqual(first["Rank"], [2, 1, 0], "ranks [2,1] 应按 2 个副词条槽位补齐并归一化")
            self.assertEqual(first["PrivateOption"], {"GroupId": 0, "Id": 0})
            exclusive = equips[943001]["BaseInfo"]
            self.assertEqual(exclusive["PrivateOption"], {"GroupId": 3943001, "Id": 4})
            self.assertTrue(gamedata.equip_option_valid(3943001, 4))
            self.assertEqual(exclusive["Rank"], [0, 0, 0])
            self.assertEqual(exclusive["Level"], 1)


# ------------------------------------------------------------------ CLI
class TestPvpBotsCli(unittest.TestCase):
    def test_default_cli_validate_list_and_deterministic_match(self):
        res = _run_cli(["validate", "--json"])
        self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
        payload = json.loads(res.stdout)
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["bot_count"], 4)
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["schema_version"], 1)

        res = _run_cli(["list", "--json"])
        self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
        listing = json.loads(res.stdout)
        self.assertEqual(listing["source"], "file")
        self.assertEqual([b["id"] for b in listing["bots"]],
                         ["rookie_trainer", "bronze_challenger", "silver_tactician", "gold_champion"])
        self.assertEqual(listing["matchmaking"]["pvp"]["source"], "bots_first")
        self.assertEqual(listing["matchmaking"]["colosseum"]["source"], "bots_first")

        res = _run_cli(["list", "--mode", "colosseum", "--json"])
        self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
        self.assertEqual(len(json.loads(res.stdout)["bots"]), 4)

        r1 = _run_cli(["match", "--mode", "pvp", "--vp", "1650", "--seed", "7", "--json"])
        r2 = _run_cli(["match", "--mode", "pvp", "--vp", "1650", "--seed", "7", "--json"])
        self.assertEqual(r1.returncode, 0, msg=r1.stderr + r1.stdout)
        self.assertEqual(r2.returncode, 0, msg=r2.stderr + r2.stdout)
        m1, m2 = json.loads(r1.stdout), json.loads(r2.stdout)
        self.assertTrue(m1["ok"])
        self.assertEqual(m1["bot"]["id"], "silver_tactician")
        self.assertEqual(m1["snapshot"]["EnemyOwnerIndex"], 99000103)
        self.assertEqual(m1["snapshot"]["BattleRandomSeed"], m2["snapshot"]["BattleRandomSeed"],
                         "相同 seed 的 CLI 预览应确定")
        self.assertEqual(m1["snapshot"], m2["snapshot"])
        self.assertEqual(m1["config_source"], "file")

        # 人类可读输出也能正常工作（不依赖 --json）
        human = _run_cli(["list"])
        self.assertEqual(human.returncode, 0, msg=human.stderr + human.stdout)
        self.assertIn("silver_tactician", human.stdout)

    def test_cli_invalid_config_strict_validate_vs_runtime_fallback(self):
        with tempfile.TemporaryDirectory(prefix="bd2-pvpbot-cli-") as tmp:
            bad = _write_config(tmp, "bad.json", text='{"schema_version": 1, "bots": [ broken ]}')
            res = _run_cli(["validate", "--json", "--config", bad])
            self.assertEqual(res.returncode, 1, msg=res.stderr + res.stdout)
            payload = json.loads(res.stdout)
            self.assertFalse(payload["valid"])
            self.assertTrue(payload["errors"])
            self.assertIn("JSON 解析失败", " ".join(payload["errors"]))

            # list / match 展示运行时真实生效配置：回退内置安全默认，退出码仍为 0
            res = _run_cli(["list", "--json", "--config", bad])
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
            listing = json.loads(res.stdout)
            self.assertEqual(listing["source"], "fallback")
            self.assertEqual(listing["bots"][0]["id"], "fallback_rookie")
            self.assertTrue(listing["errors"])

            res = _run_cli(["match", "--mode", "pvp", "--vp", "1000", "--seed", "1", "--json", "--config", bad])
            self.assertEqual(res.returncode, 0, msg=res.stderr + res.stdout)
            match = json.loads(res.stdout)
            self.assertTrue(match["ok"])
            self.assertEqual(match["config_source"], "fallback")
            self.assertEqual(match["bot"]["id"], "fallback_rookie")
            self.assertEqual(match["snapshot"]["EnemyOwnerIndex"], 99000001)

            # 合法但全局禁用 → 选不到任何对手，退出码 1，不写任何东西
            disabled = _write_config(tmp, "disabled.json", _raw_config([_minimal_bot()], enabled=False))
            res = _run_cli(["match", "--mode", "pvp", "--vp", "1000", "--json", "--config", disabled])
            self.assertEqual(res.returncode, 1, msg=res.stderr + res.stdout)
            match = json.loads(res.stdout)
            self.assertFalse(match["ok"])
            self.assertIn("没有可用脚本对手", match["error"])


if __name__ == "__main__":
    unittest.main()

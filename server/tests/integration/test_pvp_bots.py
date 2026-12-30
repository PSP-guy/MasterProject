# -*- coding: utf-8 -*-
"""PvP / Colosseum 脚本对手端到端集成测试（隔离沙箱 DB + 真实路由 + 协议编解码）。

覆盖：
1. 默认配置：PvpBattleMatching 响应字段完整 → PvpBattleStart/BattleEnd 结算 → 历史/回放/回放卡组；
2. 默认配置：ColosseumBattleMatching / Start / End / History / Replay 全链路；
3. 自定义 JSON 对手：PvP 路由返回自定义 VP/段位/头像(含至臻设计)/公会/觉醒/装备/显式增益/固定种子，
   且编辑配置后下一次匹配热加载新对手（无需重启服务端）；
4. 自定义 Colosseum 对手：祝福 / Top% / 觉醒 / 显式增益 / 装备回放 与结算历史；
5. 既有真实玩家匹配优先（auto）不回退；bots_first / bots_only / players_only 开关通过真实路由生效；
6. 非法配置 → 回退内置安全默认、打印清晰日志、路由不崩溃且仍能结算/记录历史；
7. 全局关闭脚本对手 → 保持旧 AI 镜像（AI_ArenaBot / AI_ColosseumBot）行为。

仅使用 IsolatedTestCase 临时目录/临时 SQLite；不启动/停止真实服务，不触碰真实库或 client/state。
"""
from __future__ import annotations

import base64
import contextlib
import copy
import io
import json
import os
import time
import unittest

from tests.fixtures.sandbox import IsolatedTestCase

import gamedata
from domain import pvp_bots

CUSTOM_OWNER_INDEX = 99009001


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


def _raw_config(bots: list[dict], *, pvp_source: str = "auto", colosseum_source: str = "auto", enabled: bool = True) -> dict:
    return {
        "schema_version": 1,
        "enabled": enabled,
        "matchmaking": {
            "pvp": {"source": pvp_source},
            "colosseum": {"source": colosseum_source},
        },
        "bots": bots,
    }


def _unit_bot(**overrides) -> dict:
    bot = {
        "id": "unit_bot",
        "name": "通用脚本对手",
        "owner_index": 99009001,
        "user_id": "Bot_Unit",
        "enemy_exp": 300,
        "vp": 1000,
        "rank": 10,
        "portrait_costume_id": 64701,
        "match": {"modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": None, "weight": 1.0},
        "lineups": [{"characters": [{"char_id": 6470, "level": 5}, {"char_id": 6480, "level": 5}]}],
        "buff_stats": [],
    }
    bot.update(overrides)
    return bot


def _custom_bot(**overrides) -> dict:
    """字段最丰富的自定义对手（5 人阵容 / 觉醒 / 2 件装备 / 显式增益 / 固定种子 / 至臻头像）。"""
    bot = {
        "id": "custom_bot",
        "name": "集成测试脚本对手",
        "owner_index": CUSTOM_OWNER_INDEX,
        "user_id": "Bot_Custom",
        "enemy_exp": 555,
        "vp": 1777,
        "rank": 3,
        "guild": {"Id": 0, "Name": "测试公会", "Icon": 2, "IconColor": "#112233", "Grade": 2},
        "portrait_costume_id": 206,
        "portrait_costume_design_id": 296,
        "top_percent": 12.5,
        "bless_id": [3, 4],
        "battle_seed": {"strategy": "fixed", "value": 424242},
        "buff_stats": [
            {"BuffCategory": 0, "StatType": 2, "StatValue": 0.25},
            {"BuffCategory": 1, "StatType": 4, "StatValue": 0.1},
        ],
        "match": {
            "modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": None,
            "weight": 1.0, "preferred_for": [], "preferred": False,
        },
        "lineups": [
            {
                "weight": 1,
                "characters": [
                    {
                        "char_id": 10, "costume_id": 102, "level": 15,
                        "costume_level": 3, "talent_level": 2, "hp": 4321,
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
                    {"char_id": 40, "costume_id": 402, "level": 12},
                    {"char_id": 50, "costume_id": 502, "level": 11},
                ],
            }
        ],
    }
    bot.update(overrides)
    return bot


class PvpBotsIntegrationBase(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self._saved_bots_env = os.environ.get(pvp_bots.ENV_CONFIG_PATH)
        os.environ.pop(pvp_bots.ENV_CONFIG_PATH, None)
        self.slot = self.env.seed_fresh_account("PvP脚本对手测试")
        self.aid = int(self.slot["id"])
        self.owner = int(self.slot["owner_index"])
        self.key = str(self.slot["user_key"])
        self._seq = 0

    def tearDown(self):
        if self._saved_bots_env is None:
            os.environ.pop(pvp_bots.ENV_CONFIG_PATH, None)
        else:
            os.environ[pvp_bots.ENV_CONFIG_PATH] = self._saved_bots_env
        super().tearDown()

    # ------------------------------------------------------------------ 工具
    def _write_bots(self, raw: dict, name: str) -> str:
        """写入本测试专用配置并让 pvp_bots 通过环境变量热加载它。"""
        path = self.env.root / name
        old_mtime = path.stat().st_mtime_ns if path.exists() else None
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        target_ns = max(time.time_ns(), (old_mtime + 1_000_000_000) if old_mtime is not None else 0)
        os.utime(path, ns=(target_ns, target_ns))
        os.environ[pvp_bots.ENV_CONFIG_PATH] = str(path)
        return str(path)

    def _write_bots_text(self, text: str, name: str) -> str:
        path = self.env.root / name
        old_mtime = path.stat().st_mtime_ns if path.exists() else None
        path.write_text(text, encoding="utf-8")
        target_ns = max(time.time_ns(), (old_mtime + 1_000_000_000) if old_mtime is not None else 0)
        os.utime(path, ns=(target_ns, target_ns))
        os.environ[pvp_bots.ENV_CONFIG_PATH] = str(path)
        return str(path)

    def _call(self, endpoint: str, payload: dict | None = None) -> dict:
        """通过真实 dispatch + 协议 AES/protobuf 编解码调用端点，返回解码后的响应。"""
        import context
        import dispatch
        import protocol

        self._seq += 1
        body_payload = dict(payload or {})
        body_payload.setdefault("Seq", self._seq)
        req = self.env.make_request(
            endpoint, self.key, body_payload, account_id=self.aid, owner_index=self.owner
        )
        with context.use_context(req.ctx):
            resp = dispatch.handle(endpoint, req)
        env = json.loads(resp.body.decode("utf-8"))
        err = int(env.get("errorType") or 0)
        self.assertEqual(err, 0, f"{endpoint} 返回错误: {env}")
        data_b64 = str(env.get("data") or "")
        if not data_b64:
            return {}
        inner = protocol.strip_pkcs7(protocol.aes.decrypt(data_b64, self.key))
        raw_resp = base64.b64decode(inner.strip())
        return protocol.decode(f"{endpoint}Response", raw_resp)

    def _seed_peer(self, slot_name: str = "真实玩家对手") -> dict:
        peer = self.env.seed_fresh_account(slot_name)
        return {
            "slot": peer,
            "aid": int(peer["id"]),
            "owner": int(peer["owner_index"]),
            "key": str(peer["user_key"]),
        }

    def _assert_deck_links_char_and_costume(self, deck: list[dict], chars: list[dict], costumes: list[dict],
                                            *, expected_char_ids: list[int], expected_costume_ids: list[int]) -> None:
        self.assertEqual(len(deck), len(expected_char_ids))
        self.assertEqual([int(c["Id"]) for c in chars], expected_char_ids)
        self.assertEqual([int(c["Id"]) for c in costumes], expected_costume_ids)
        for i, (d, ch, co) in enumerate(zip(deck, chars, costumes)):
            self.assertEqual(int(d.get("Position", 0)), i, "Position 应为 0 基槽位（0 不编码时取默认值）")
            self.assertEqual(int(d.get("Sequence", 0)), i)
            self.assertEqual(int(d["CharInvenIndex"]), int(ch["InvenIndex"]))
            self.assertEqual(int(d["CostumeInvenIndex"]), int(co["InvenIndex"]))
            self.assertEqual(int(ch["UseCostume"]), int(co["InvenIndex"]))
            self.assertEqual(int(co["UseChar"]), int(ch["InvenIndex"]))
            char_row = gamedata.char_row(int(ch["Id"]))
            costume_row = gamedata.costume_row(int(co["Id"]))
            self.assertIsNotNone(char_row, f"角色 {ch['Id']} 不在 CharTable")
            self.assertIsNotNone(costume_row, f"服装 {co['Id']} 不在 CostumeTable")
            self.assertEqual(
                int(costume_row.get("UseUniqueCharId") or 0), int(char_row.get("UniqueCharId") or 0),
                f"服装 {co['Id']} 不属于角色 {ch['Id']}",
            )


# ------------------------------------------------------------------ 默认配置
class TestPvpBotsDefaultRoutes(PvpBotsIntegrationBase):
    def test_default_config_pvp_matching_settlement_history_and_replay(self):
        import gamedata as gd
        from domain import singleplayer_qol
        from store.repos import account_repo

        cfg = pvp_bots.load_config(log=False)
        self.assertEqual(cfg.source, "file", f"默认配置应有效: {cfg.errors}")
        expected = cfg.bot_by_id("rookie_trainer")
        self.assertIsNotNone(expected)
        exp_char_ids = [int(c["char_id"]) for c in expected["lineups"][0]["characters"]]
        exp_cos_ids = [int(c["costume_id"]) for c in expected["lineups"][0]["characters"]]
        base = int(expected["owner_index"]) * 100

        match = self._call("PvpBattleMatching")
        # 顶部字段（PvpBattleMatchingResponse 1-19）
        self.assertEqual(int(match["UserVp"]), 1000)
        self.assertEqual(int(match["UserRank"]), 1)
        self.assertEqual(int(match["EnemyOwnerIndex"]), int(expected["owner_index"]))
        self.assertEqual(match["EnemyUserId"], expected["user_id"])
        self.assertEqual(int(match["EnemyExp"]), int(expected["enemy_exp"]))
        self.assertEqual(int(match["EnemyVp"]), int(expected["vp"]))
        self.assertEqual(int(match["EnemyRank"]), int(expected["rank"]))
        self.assertEqual(int(match["EnemyPortraitCostumeId"]), int(expected["portrait_costume_id"]))
        self.assertEqual(int(match.get("EnemyPortraitCostumeDesignId", 0)), 0)

        # EnemyGuildBaseInfo（非空子消息字段齐全）
        guild = match["EnemyGuildBaseInfo"]
        self.assertEqual(guild["Name"], expected["guild"]["Name"])
        self.assertEqual(int(guild["Icon"]), int(expected["guild"]["Icon"]))
        self.assertEqual(guild["IconColor"], expected["guild"]["IconColor"])
        self.assertEqual(int(guild["Grade"]), int(expected["guild"]["Grade"]))
        self.assertEqual(int(guild.get("Id", 0)), 0)

        # 对手卡组/角色/服装/装备与配置 + gamedata 一致
        deck, chars, costumes = match["EnemyDeckInfo"], match["EnemyCharInfo"], match["EnemyCostumeInfo"]
        self._assert_deck_links_char_and_costume(
            deck, chars, costumes, expected_char_ids=exp_char_ids, expected_costume_ids=exp_cos_ids
        )
        for i, (ch, spec) in enumerate(zip(chars, expected["lineups"][0]["characters"])):
            self.assertEqual(int(ch["InvenIndex"]), base + 1 + i)
            self.assertEqual(int(ch["Level"]), int(spec["level"]))
            self.assertEqual(int(ch["Hp"]), _expected_hp(int(ch["Id"]), int(spec["level"])))
            self.assertEqual(int(ch["ConnectPotentialCostume"]), exp_cos_ids[i])
            self.assertEqual(int(ch["TalentLevel"]), 1)
        for d in deck:
            self.assertNotIn("CostumeSeq", d, "空 repeated 字段按 proto3 不编码")
            self.assertNotIn("PrioritySkill", d)

        equips = match["EnemyEquipInfo"]
        self.assertEqual(len(equips), 1, "默认新手对手带 1 件装备")
        eq = equips[0]
        self.assertEqual(int(eq["UseChar"]), base + 1)
        binfo = eq["BaseInfo"]
        self.assertEqual(int(binfo["Id"]), 10010)
        self.assertEqual(int(binfo["Level"]), 3)
        self.assertEqual(int(binfo["MainOption"][0]["GroupId"]), 1010010)
        self.assertTrue(gd.equip_option_valid(int(binfo["MainOption"][0]["GroupId"]), int(binfo["MainOption"][0]["Id"])))
        self.assertIsInstance(binfo.get("PrivateOption", {}), dict)
        self.assertEqual(binfo["Rank"], [0, 0, 0])

        # 增益继承调用者（与旧镜像/Issue3 回归一致）；本账号无不匹配
        self.assertEqual(_buff_map(match.get("EnemyBuffStatInfo")), _buff_map(match.get("UserBuffStatInfo")))
        self.assertEqual(_buff_map(match.get("EnemyBuffStatInfo")), _buff_map(singleplayer_qol.pictorial_buff_stats(self.aid)))
        self.assertNotIn("EnemyAwakeInfo", match, "新手对手无觉醒配置")

        self.assertTrue(10000 <= int(match["BattleRandomSeed"]) <= 999999)
        sched = match["EventScheduleInfo"]
        for key in ("Id", "EventType", "EventId", "EventSubId", "StartDate", "EndDate", "IsActive"):
            self.assertIn(key, sched)
        self.assertTrue(sched["IsActive"])

        # 开战沿用匹配种子
        seed = int(match["BattleRandomSeed"])
        start = self._call("PvpBattleStart")
        self.assertEqual(int(start["BattleRandomSeed"]), seed)

        # 结算：胜利 +25 VP，1 连胜 +3 奖励
        end = self._call("PvpBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(end["BattleResult"]), 1)
        self.assertEqual(int(end["ChangeVp"]), 25)
        self.assertEqual(int(end["ContinueWinVp"]), 3)
        self.assertTrue(end.get("ItemInfo"), "胜利应立即发放奖励（金币）")
        self.assertIn("BattleStatisticsInfo", end)
        self.assertEqual(list(end.get("OnceRewardInfo") or []), [1])

        user = self._call("PvpBattleUserInfo")
        self.assertEqual(int(user["BaseInfo"]["Vp"]), 1028)
        self.assertEqual(int(user["BaseInfo"]["WinCount"]), 1)
        self.assertEqual(int(user["BaseInfo"].get("LoseCount", 0)), 0)

        # 历史：记录脚本对手 owner/user、真实对手 VP/段位（来自匹配快照）
        history = self._call("PvpBattleHistory")
        attacks = history.get("AttackHistoryInfo") or []
        self.assertEqual(len(attacks), 1)
        row = attacks[0]
        self.assertEqual(int(row["BattleResult"]), 1)
        self.assertEqual(int(row["EnemyOwnerIndex"]), int(expected["owner_index"]))
        self.assertEqual(row["EnemyUserId"], expected["user_id"])
        self.assertEqual(int(row["EnemyVp"]), int(expected["vp"]))
        self.assertEqual(int(row["EnemyRank"]), int(expected["rank"]))
        self.assertEqual(int(row["ChangeVp"]), 25)
        self.assertGreater(int(row["TimeValue"]), 0)
        battle_index = int(row["BattleIndex"])
        self.assertEqual(int(history["SeasonWinCount"]), 1)
        self.assertEqual(int(history["SeasonAttackWinCount"]), 1)

        # 历史卡组 / 回放：红方完整快照来自脚本对手，种子一致
        hdeck = self._call("PvpBattleHistoryDeckInfo", {"BattleIndex": battle_index})
        red = hdeck["EnemyDeckFullInfo"]
        self.assertEqual(len(red["CharInfo"]), 5)
        self.assertEqual([int(c["Id"]) for c in red["CharInfo"]], exp_char_ids)
        self.assertEqual([int(c["Id"]) for c in red["CostumeInfo"]], exp_cos_ids)
        self.assertEqual(int(red["EquipInfo"][0]["BaseInfo"]["Id"]), 10010)

        replay = self._call("PvpBattleReplayInfo", {"BattleInvenIndex": battle_index})
        self.assertEqual([int(x) for x in replay["BattleRandomSeed"]], [seed])
        self.assertEqual([int(c["Id"]) for c in replay["RedDeckFullInfo"]["CharInfo"]], exp_char_ids)
        self.assertTrue(replay["BlueDeckFullInfo"].get("DeckInfo"), "蓝方（调用者）卡组应写入回放")
        self.assertTrue(replay["BlueDeckFullInfo"].get("CharInfo"), "蓝方（调用者）角色应写入回放")

        # 脚本对手不落真实账号表，也不改任何真实账号数据
        self.assertIsNone(account_repo.get_account(int(expected["owner_index"])))
        self.assertEqual(len(account_repo.list_accounts()), 1)

    def test_default_config_colosseum_matching_settlement_history_and_replay(self):
        from domain import singleplayer_qol

        cfg = pvp_bots.load_config(log=False)
        expected = cfg.bot_by_id("rookie_trainer")
        exp_char_ids = [int(c["char_id"]) for c in expected["lineups"][0]["characters"]]
        exp_cos_ids = [int(c["costume_id"]) for c in expected["lineups"][0]["characters"]]

        match = self._call("ColosseumBattleMatching", {"IsReload": False})
        self.assertEqual(int(match["UserVp"]), 1000)
        self.assertEqual(int(match["UserRank"]), 1)
        self.assertEqual(int(match["FirstAttackTeam"]), 1)
        self.assertEqual(int(match.get("MatchReloadCount", 0)), 0)
        enemies = match.get("EnemyInfo") or []
        self.assertEqual(len(enemies), 1)
        enemy = enemies[0]
        self.assertEqual(int(enemy["EnemyOwnerIndex"]), int(expected["owner_index"]))
        self.assertEqual(enemy["EnemyUserId"], expected["user_id"])
        self.assertEqual(int(enemy["EnemyExp"]), int(expected["enemy_exp"]))
        self.assertEqual(int(enemy["EnemyVp"]), int(expected["vp"]))
        self.assertEqual(int(enemy["EnemyPortraitCostumeId"]), int(expected["portrait_costume_id"]))
        self.assertEqual(int(enemy.get("EnemyPortraitCostumeDesignId", 0)), 0)
        self.assertEqual(enemy["EnemyGuildBaseInfo"]["Name"], expected["guild"]["Name"])
        self.assertEqual(int(enemy.get("EnemyGuildBaseInfo", {}).get("Id", 0)), 0)

        # ColosseumMatchEnemyInfo 协议没有 EnemyRank / EnemyEquipInfo 字段，不应下发（编码器自动忽略）
        self.assertNotIn("EnemyRank", enemy)
        self.assertNotIn("EnemyEquipInfo", enemy)

        deck, chars, costumes = enemy["EnemyDeckInfo"], enemy["EnemyCharInfo"], enemy["EnemyCostumeInfo"]
        self._assert_deck_links_char_and_costume(
            deck, chars, costumes, expected_char_ids=exp_char_ids, expected_costume_ids=exp_cos_ids
        )
        for d in deck:
            self.assertEqual(set(d.keys()) - {"Position", "Sequence"}, {"CharInvenIndex", "CostumeInvenIndex"})
            self.assertNotIn("CostumeSeq", d)
            self.assertNotIn("PrioritySkill", d)

        self.assertEqual(_buff_map(enemy.get("EnemyBuffStatInfo")), _buff_map(singleplayer_qol.pictorial_buff_stats(self.aid)))
        self.assertNotIn("EnemyAwakeInfo", enemy)
        self.assertNotIn("EnemyBlessId", enemy)
        self.assertEqual(float(enemy["EnemyTopPercent"]), 50.0)
        seed = int(enemy["BattleRandomSeed"])
        self.assertTrue(10000 <= seed <= 999999)

        # 重载匹配：同一配置下仍为同一脚本对手；MatchReloadCount 递增
        reloaded = self._call("ColosseumBattleMatching", {"IsReload": True})
        self.assertEqual(int(reloaded["MatchReloadCount"]), 1)
        self.assertEqual(int(reloaded["EnemyInfo"][0]["EnemyOwnerIndex"]), int(expected["owner_index"]))
        # 重载会重新抽一次对手（默认 random 种子策略，既有行为如此）；后续开战/结算使用重载后的快照
        seed = int(reloaded["EnemyInfo"][0]["BattleRandomSeed"])
        self.assertTrue(10000 <= seed <= 999999)

        start = self._call("ColosseumBattleStart", {"EnemyOwnerIndex": int(expected["owner_index"])})
        self.assertEqual(int(start["EnemyInfo"]["EnemyOwnerIndex"]), int(expected["owner_index"]))
        self.assertEqual(int(start["EnemyInfo"]["BattleRandomSeed"]), seed)
        self.assertEqual(_buff_map(start.get("UserBuffStatInfo")), _buff_map(singleplayer_qol.pictorial_buff_stats(self.aid)))
        self.assertTrue(start["EventScheduleInfo"]["IsActive"])

        end = self._call("ColosseumBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(end["BattleResult"]), 1)
        self.assertEqual(int(end["ChangeVp"]), 30)
        self.assertEqual(int(end["ContinueWinVp"]), 3)
        self.assertIn("RewardInfoBundle", end)
        self.assertEqual(float(end["ResultTopPercent"]), 10.0)
        self.assertIn("BattleStatisticsInfo", end)

        user = self._call("ColosseumUserInfo")
        self.assertEqual(int(user["BaseInfo"]["Vp"]), 1030)
        self.assertEqual(int(user["BaseInfo"]["WinCount"]), 1)

        history = self._call("ColosseumBattleHistory")
        attacks = history.get("AttackHistoryInfo") or []
        self.assertEqual(len(attacks), 1)
        row = attacks[0]
        self.assertEqual(int(row["BattleResult"]), 1)
        self.assertEqual(int(row["EnemyOwnerIndex"]), int(expected["owner_index"]))
        self.assertEqual(row["EnemyUserId"], expected["user_id"])
        self.assertEqual(int(row["EnemyVp"]), int(expected["vp"]))
        self.assertEqual(int(row["EnemyRank"]), int(expected["rank"]))
        self.assertEqual(float(row["EnemyTopPercent"]), 50.0)
        self.assertEqual(list(row.get("EnemyBlessIdList") or []), [])
        self.assertEqual(int(row["ChangeVp"]), 30)
        battle_index = int(row["BattleIndex"])

        # 回放：红方卡组与祝福；内部装备快照也写入回放（协议不下发 EnemyEquipInfo）
        replay = self._call("ColosseumBattleReplayInfo", {"BattleInvenIndex": battle_index})
        self.assertEqual(int(replay["BattleRandomSeed"]), seed)
        self.assertEqual(int(replay["FirstAttackTeam"]), 1)
        red = replay["RedDeckFullInfo"]
        self.assertEqual([int(c["Id"]) for c in red["CharInfo"]], exp_char_ids)
        self.assertEqual([int(c["Id"]) for c in red["CostumeInfo"]], exp_cos_ids)
        self.assertEqual(list(red.get("DefenseBlessId") or []), [])
        self.assertEqual(int(red["EquipInfo"][0]["BaseInfo"]["Id"]), 10010)
        self.assertTrue(replay["BlueDeckFullInfo"].get("DeckInfo"))

        from store.repos import account_repo
        self.assertIsNone(account_repo.get_account(int(expected["owner_index"])))


# ------------------------------------------------------------------ 自定义对手 + 热加载
class TestPvpBotsCustomRoutes(PvpBotsIntegrationBase):
    def test_custom_pvp_bot_fields_preferred_rule_hot_reload_and_history(self):
        from domain import singleplayer_qol
        from store.repos import account_repo

        custom = _custom_bot()
        custom["match"]["preferred_for"] = [self.owner]
        plain = _unit_bot(
            id="plain_high_weight", name="高权重普通对手", owner_index=99009011,
            user_id="Bot_Plain", vp=1666, rank=6,
            battle_seed={"strategy": "fixed", "value": 111111},
            match={"modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": None, "weight": 100.0},
        )
        self._write_bots(_raw_config([plain, custom]), "pvp_custom.json")

        enemy = self._call("PvpBattleMatching")
        # 指定首选：即使 plain 权重 100 倍，本玩家仍命中 preferred_for 的 custom
        self.assertEqual(int(enemy["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual(enemy["EnemyUserId"], "Bot_Custom")
        self.assertEqual(int(enemy["EnemyVp"]), 1777)
        self.assertEqual(int(enemy["EnemyRank"]), 3)
        self.assertEqual(int(enemy["EnemyExp"]), 555)
        self.assertEqual(int(enemy["EnemyPortraitCostumeId"]), 206)
        self.assertEqual(int(enemy["EnemyPortraitCostumeDesignId"]), 296,
                         "至臻头像设计 ID 应随匹配响应下发")

        guild = enemy["EnemyGuildBaseInfo"]
        self.assertEqual(guild["Name"], "测试公会")
        self.assertEqual(int(guild["Icon"]), 2)
        self.assertEqual(guild["IconColor"], "#112233")
        self.assertEqual(int(guild["Grade"]), 2)
        self.assertEqual(int(guild.get("Id", 0)), 0)

        base = CUSTOM_OWNER_INDEX * 100
        self._assert_deck_links_char_and_costume(
            enemy["EnemyDeckInfo"], enemy["EnemyCharInfo"], enemy["EnemyCostumeInfo"],
            expected_char_ids=[10, 20, 30, 40, 50], expected_costume_ids=[102, 202, 303, 402, 502],
        )
        chars = {int(c["Id"]): c for c in enemy["EnemyCharInfo"]}
        self.assertEqual(int(chars[10]["InvenIndex"]), base + 1)
        self.assertEqual(int(chars[10]["Hp"]), 4321, "显式 hp 覆盖应生效")
        self.assertEqual(int(chars[20]["Hp"]), _expected_hp(20, 14), "未指定 hp 时按 gamedata 公式")
        self.assertEqual(int(chars[30]["Hp"]), _expected_hp(30, 13))
        self.assertEqual(int(chars[10]["Level"]), 15)
        self.assertEqual(int(chars[10]["TalentLevel"]), 2)
        self.assertEqual(int(chars[10]["ConnectPotentialCostume"]), 102)

        costumes = {int(c["Id"]): c for c in enemy["EnemyCostumeInfo"]}
        self.assertEqual(int(costumes[102]["Level"]), 3, "costume_level 应生效")
        self.assertEqual(int(costumes[202]["Level"]), 1)

        # 显式增益不继承调用者
        self.assertEqual(_buff_map(enemy.get("EnemyBuffStatInfo")), {(0, 2): 0.25, (1, 4): 0.1})
        self.assertNotEqual(_buff_map(enemy.get("EnemyBuffStatInfo")), _buff_map(singleplayer_qol.pictorial_buff_stats(self.aid)))

        # 觉醒
        awakes = enemy.get("EnemyAwakeInfo") or []
        self.assertEqual(len(awakes), 1)
        self.assertEqual(awakes[0], {
            "UniqueCharId": 1,
            "ImprintSlot1Level": 3,
            "ImprintSlot2Level": 2,
            "ImprintSlot3Level": 1,
            "IsAwake": True,
            "OwnerIndex": CUSTOM_OWNER_INDEX,
        })

        # 装备（含专属装备自动词条；ranks [2,1] → 2 个副词条槽位）
        equips = {int(e["BaseInfo"]["Id"]): e for e in enemy["EnemyEquipInfo"]}
        self.assertEqual(set(equips), {40010, 943001, 10010})
        self.assertEqual(int(equips[40010]["UseChar"]), base + 1)
        self.assertEqual(int(equips[40010]["BaseInfo"]["Level"]), 6)
        self.assertEqual(equips[40010]["BaseInfo"]["Rank"], [2, 1, 0])
        self.assertEqual(len(equips[40010]["BaseInfo"]["SubOption"]), 2)
        self.assertEqual(equips[40010]["BaseInfo"].get("PrivateOption", {}), {})
        self.assertEqual(int(equips[10010]["UseChar"]), base + 2)
        ex = equips[943001]["BaseInfo"]
        self.assertEqual(int(ex["PrivateOption"]["GroupId"]), 3943001)
        self.assertGreater(int(ex["PrivateOption"]["Id"]), 0)
        self.assertTrue(gamedata.equip_option_valid(int(ex["PrivateOption"]["GroupId"]), int(ex["PrivateOption"]["Id"])))
        self.assertTrue(all(
            gamedata.equip_option_valid(int(o["GroupId"]), int(o["Id"]))
            for o in (ex.get("MainOption") or []) + (ex.get("SubOption") or [])
        ))

        # 固定战斗种子与开战一致
        self.assertEqual(int(enemy["BattleRandomSeed"]), 424242)
        self.assertEqual(int(self._call("PvpBattleStart")["BattleRandomSeed"]), 424242)

        # ---- 热加载：编辑同一路径配置后，下一次匹配无需重启即生效 ----
        custom2 = _custom_bot(
            id="custom_bot_2", name="热加载后的自定义对手（更长的名称用于改变文件大小）",
            owner_index=99009002, user_id="Bot_Custom2", vp=1888, rank=4,
            battle_seed={"strategy": "fixed", "value": 555555},
            match={"modes": ["pvp", "colosseum"], "vp_min": 0, "vp_max": None, "weight": 1.0,
                   "preferred_for": [self.owner], "preferred": False},
        )
        self._write_bots(_raw_config([custom2]), "pvp_custom.json")
        hot = self._call("PvpBattleMatching")
        self.assertEqual(int(hot["EnemyOwnerIndex"]), 99009002, "修改配置后下一次匹配应热加载新对手")
        self.assertEqual(hot["EnemyUserId"], "Bot_Custom2")
        self.assertEqual(int(hot["EnemyVp"]), 1888)
        self.assertEqual(int(hot["EnemyRank"]), 4)
        self.assertEqual(int(hot["BattleRandomSeed"]), 555555)
        self.assertEqual(int(hot["EnemyDeckInfo"][0]["CharInvenIndex"]), 99009002 * 100 + 1)

        # 结算新对手并核对历史/回放：记录自定义 VP/段位、种子、觉醒、装备
        self.assertEqual(int(self._call("PvpBattleStart")["BattleRandomSeed"]), 555555)
        end = self._call("PvpBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(end["BattleResult"]), 1)
        self.assertEqual(int(end["ChangeVp"]), 25)
        attacks = self._call("PvpBattleHistory").get("AttackHistoryInfo") or []
        self.assertEqual(len(attacks), 1)
        row = attacks[0]
        self.assertEqual(int(row["EnemyOwnerIndex"]), 99009002)
        self.assertEqual(row["EnemyUserId"], "Bot_Custom2")
        self.assertEqual(int(row["EnemyVp"]), 1888)
        self.assertEqual(int(row["EnemyRank"]), 4)
        self.assertEqual(int(row["ChangeVp"]), 25)
        battle_index = int(row["BattleIndex"])

        replay = self._call("PvpBattleReplayInfo", {"BattleInvenIndex": battle_index})
        self.assertEqual([int(x) for x in replay["BattleRandomSeed"]], [555555])
        red = replay["RedDeckFullInfo"]
        self.assertEqual([int(c["Id"]) for c in red["CharInfo"]], [10, 20, 30, 40, 50])
        self.assertEqual(int(red["CharInfo"][0]["Hp"]), 4321)
        self.assertEqual(int(red["EquipInfo"][0]["BaseInfo"]["Id"]), 40010)
        wakes = red.get("AwakeInfo") or []
        self.assertEqual(len(wakes), 1)
        self.assertEqual(int(wakes[0]["UniqueCharId"]), 1)
        self.assertEqual(int(wakes[0]["OwnerIndex"]), 99009002)
        self.assertEqual(_buff_map(red.get("BuffStatInfo")), {(0, 2): 0.25, (1, 4): 0.1})

        # 对手是合成 owner_index：绝不生成真实账号，也不改动真实玩家数据
        self.assertIsNone(account_repo.get_account(CUSTOM_OWNER_INDEX))
        self.assertIsNone(account_repo.get_account(99009002))
        self.assertIsNone(account_repo.get_account(99009011))
        self.assertEqual(len(account_repo.list_accounts()), 1)

    def test_custom_colosseum_bot_bless_awake_equips_history_and_replay(self):
        from domain import singleplayer_qol
        from store.repos import account_repo

        custom = _custom_bot()
        custom["match"]["preferred_for"] = [self.owner]
        self._write_bots(_raw_config([custom]), "colosseum_custom.json")

        match = self._call("ColosseumBattleMatching", {"IsReload": False})
        self.assertEqual(int(match["UserVp"]), 1000)
        self.assertEqual(int(match["UserRank"]), 1)
        self.assertEqual(int(match["FirstAttackTeam"]), 1)
        enemy = match["EnemyInfo"][0]
        self.assertEqual(int(enemy["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual(enemy["EnemyUserId"], "Bot_Custom")
        self.assertEqual(int(enemy["EnemyExp"]), 555)
        self.assertEqual(int(enemy["EnemyVp"]), 1777)
        self.assertEqual(int(enemy["EnemyPortraitCostumeId"]), 206)
        self.assertEqual(int(enemy["EnemyPortraitCostumeDesignId"]), 296)
        self.assertEqual(int(enemy["EnemyGuildBaseInfo"]["Icon"]), 2)
        self.assertEqual(enemy["EnemyGuildBaseInfo"]["Name"], "测试公会")
        # Colosseum 协议无 EnemyRank / EnemyEquipInfo，编码阶段自动剔除
        self.assertNotIn("EnemyRank", enemy)
        self.assertNotIn("EnemyEquipInfo", enemy)

        base = CUSTOM_OWNER_INDEX * 100
        self._assert_deck_links_char_and_costume(
            enemy["EnemyDeckInfo"], enemy["EnemyCharInfo"], enemy["EnemyCostumeInfo"],
            expected_char_ids=[10, 20, 30, 40, 50], expected_costume_ids=[102, 202, 303, 402, 502],
        )
        self.assertEqual(int(enemy["EnemyCharInfo"][0]["InvenIndex"]), base + 1)
        self.assertEqual(int(enemy["EnemyCharInfo"][0]["Hp"]), 4321)
        self.assertEqual(_buff_map(enemy.get("EnemyBuffStatInfo")), {(0, 2): 0.25, (1, 4): 0.1})
        self.assertEqual(len(enemy.get("EnemyAwakeInfo") or []), 1)
        self.assertEqual(int(enemy["EnemyAwakeInfo"][0]["UniqueCharId"]), 1)
        self.assertEqual(int(enemy["EnemyAwakeInfo"][0]["OwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual([int(x) for x in enemy.get("EnemyBlessId", [])], [3, 4])
        self.assertEqual(float(enemy["EnemyTopPercent"]), 12.5)
        self.assertEqual(int(enemy["BattleRandomSeed"]), 424242)

        reloaded = self._call("ColosseumBattleMatching", {"IsReload": True})
        self.assertEqual(int(reloaded["MatchReloadCount"]), 1)
        self.assertEqual(int(reloaded["EnemyInfo"][0]["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)

        start = self._call("ColosseumBattleStart", {"EnemyOwnerIndex": CUSTOM_OWNER_INDEX})
        self.assertEqual(int(start["EnemyInfo"]["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual(int(start["EnemyInfo"]["BattleRandomSeed"]), 424242)
        self.assertEqual(_buff_map(start.get("UserBuffStatInfo")), _buff_map(singleplayer_qol.pictorial_buff_stats(self.aid)))

        end = self._call("ColosseumBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(end["BattleResult"]), 1)
        self.assertEqual(int(end["ChangeVp"]), 30)
        self.assertEqual(int(end["ContinueWinVp"]), 3)
        self.assertIn("RewardInfoBundle", end)

        user = self._call("ColosseumUserInfo")
        self.assertEqual(int(user["BaseInfo"]["Vp"]), 1030)
        self.assertEqual(int(user["BaseInfo"]["WinCount"]), 1)

        history = self._call("ColosseumBattleHistory")
        row = (history.get("AttackHistoryInfo") or [])[0]
        self.assertEqual(int(row["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual(row["EnemyUserId"], "Bot_Custom")
        self.assertEqual(int(row["EnemyVp"]), 1777)
        self.assertEqual(int(row["EnemyRank"]), 3)
        self.assertEqual(float(row["EnemyTopPercent"]), 12.5)
        self.assertEqual([int(x) for x in (row.get("EnemyBlessIdList") or [])], [3, 4])
        self.assertEqual(int(row["ChangeVp"]), 30)
        battle_index = int(row["BattleIndex"])

        replay = self._call("ColosseumBattleReplayInfo", {"BattleInvenIndex": battle_index})
        self.assertEqual(int(replay["BattleRandomSeed"]), 424242)
        red = replay["RedDeckFullInfo"]
        self.assertEqual([int(c["Id"]) for c in red["CharInfo"]], [10, 20, 30, 40, 50])
        self.assertEqual([int(c["Id"]) for c in red["CostumeInfo"]], [102, 202, 303, 402, 502])
        self.assertEqual([int(x) for x in (red.get("DefenseBlessId") or [])], [3, 4])
        self.assertEqual(len(red.get("EquipInfo") or []), 3, "Colosseum 回放应保留内部装备快照")
        self.assertEqual(
            {int(e["BaseInfo"]["Id"]) for e in red["EquipInfo"]}, {40010, 943001, 10010}
        )
        self.assertEqual(len(red.get("AwakeInfo") or []), 1)
        self.assertEqual(int(red["AwakeInfo"][0]["UniqueCharId"]), 1)
        self.assertEqual(_buff_map(red.get("BuffStatInfo")), {(0, 2): 0.25, (1, 4): 0.1})

        self.assertIsNone(account_repo.get_account(CUSTOM_OWNER_INDEX))
        self.assertEqual(len(account_repo.list_accounts()), 1)


# ------------------------------------------------------------------ 真实玩家兼容与开关
class TestPvpBotsRealPlayerCompatibility(PvpBotsIntegrationBase):
    def test_default_bots_first_with_real_peer_and_source_switches_work(self):
        from domain import singleplayer_qol
        from store.repos import account_repo, multiplayer_repo, roster_repo

        peer = self._seed_peer("真实玩家B")
        peer_owner = peer["owner"]
        peer_aid = peer["aid"]
        peer_user_id = str((account_repo.get_account_by_id(peer_aid) or {}).get("user_id") or "")
        peer_char_ids = {int(c["Id"]) for c in roster_repo.list_chars(peer_aid)}
        self.assertTrue(peer_char_ids)

        # 0) 默认配置（bots_first）：即使本机存在其他真实玩家账号，仍匹配脚本对手
        cfg = pvp_bots.load_config(log=False)
        self.assertEqual(cfg.source, "file", f"默认配置应有效: {cfg.errors}")
        self.assertEqual(pvp_bots.matchmaking_source("pvp", cfg), "bots_first")
        self.assertEqual(pvp_bots.matchmaking_source("colosseum", cfg), "bots_first")
        expected_rookie = cfg.bot_by_id("rookie_trainer")
        self.assertIsNotNone(expected_rookie)
        match_default = self._call("PvpBattleMatching")
        self.assertEqual(int(match_default["EnemyOwnerIndex"]), int(expected_rookie["owner_index"]),
                         "默认 bots_first 下存在真实玩家时也应匹配脚本对手")
        self.assertEqual(match_default["EnemyUserId"], expected_rookie["user_id"])
        self.assertNotEqual(int(match_default["EnemyOwnerIndex"]), peer_owner)
        col_default = self._call("ColosseumBattleMatching", {"IsReload": False})
        self.assertEqual(int(col_default["EnemyInfo"][0]["EnemyOwnerIndex"]), int(expected_rookie["owner_index"]),
                         "Colosseum 默认 bots_first 下存在真实玩家时也应匹配脚本对手")
        self.assertEqual(col_default["EnemyInfo"][0]["EnemyUserId"], expected_rookie["user_id"])
        self.assertNotEqual(int(col_default["EnemyInfo"][0]["EnemyOwnerIndex"]), peer_owner)

        # 1) 显式 auto：恢复"真实玩家优先"旧行为；真实玩家结算/防守方 VP/历史保持原逻辑
        self._write_bots(_raw_config([_custom_bot()], pvp_source="auto", colosseum_source="auto"), "source_auto.json")
        self.assertEqual(pvp_bots.matchmaking_source("pvp"), "auto")
        match = self._call("PvpBattleMatching")
        self.assertEqual(int(match["EnemyOwnerIndex"]), peer_owner, "显式 auto 应优先真实玩家对手")
        self.assertEqual(match["EnemyUserId"], peer_user_id)
        self.assertNotIn("BotId", match)
        self.assertTrue({int(c["Id"]) for c in match["EnemyCharInfo"]}.issubset(peer_char_ids))
        self.assertEqual(int(match["EnemyVp"]), int(multiplayer_repo.ensure_pvp_user(peer_aid)["vp"]))
        self.assertEqual(_buff_map(match.get("EnemyBuffStatInfo")),
                         _buff_map(singleplayer_qol.pictorial_buff_stats(peer_aid)))
        # 真实玩家对战结算仍扣减防守方 VP 并写双方历史
        peer_vp_before = int(multiplayer_repo.ensure_pvp_user(peer_aid)["vp"])
        end = self._call("PvpBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(end["BattleResult"]), 1)
        peer_vp_after = int(multiplayer_repo.ensure_pvp_user(peer_aid)["vp"])
        self.assertLess(peer_vp_after, peer_vp_before, "真实玩家防守方 VP 应被扣减（既有逻辑）")
        attacks = self._call("PvpBattleHistory").get("AttackHistoryInfo") or []
        self.assertEqual(int(attacks[0]["EnemyOwnerIndex"]), peer_owner)
        self.assertEqual(int(attacks[0]["EnemyVp"]), peer_vp_before, "历史应记录对战时真实玩家 VP")

        # Colosseum 显式 auto 同样优先真实玩家
        col = self._call("ColosseumBattleMatching", {"IsReload": False})
        col_enemy = col["EnemyInfo"][0]
        self.assertEqual(int(col_enemy["EnemyOwnerIndex"]), peer_owner, "显式 auto 的 Colosseum 应优先真实玩家")
        self.assertEqual(col_enemy["EnemyUserId"], peer_user_id)
        self.assertEqual(float(col_enemy["EnemyTopPercent"]), 20.0)
        self.assertTrue({int(c["Id"]) for c in col_enemy["EnemyCharInfo"]}.issubset(peer_char_ids))

        # 2) bots_first 且本模式无可用脚本 → 回退真实玩家；另一模式仍用脚本
        only_colosseum_bot = _custom_bot()
        only_colosseum_bot["match"]["modes"] = ["colosseum"]
        self._write_bots(
            _raw_config([only_colosseum_bot], pvp_source="bots_first", colosseum_source="bots_first"),
            "source_bots_first_col_only.json",
        )
        self.assertEqual(int(self._call("PvpBattleMatching")["EnemyOwnerIndex"]), peer_owner,
                         "bots_first 在 PvP 无可用脚本对手时应回退真实玩家")
        self.assertEqual(
            int(self._call("ColosseumBattleMatching", {"IsReload": False})["EnemyInfo"][0]["EnemyOwnerIndex"]),
            CUSTOM_OWNER_INDEX,
        )

        # 3) bots_first：脚本优先；Colosseum 同样
        self._write_bots(_raw_config([_custom_bot()], pvp_source="bots_first", colosseum_source="bots_first"), "source_bots_first.json")
        self.assertEqual(int(self._call("PvpBattleMatching")["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual(int(self._call("ColosseumBattleMatching", {"IsReload": False})["EnemyInfo"][0]["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)

        # 4) players_only：即使配置了脚本对手也回到真实玩家
        self._write_bots(_raw_config([_custom_bot()], pvp_source="players_only", colosseum_source="players_only"), "source_players_only.json")
        self.assertEqual(int(self._call("PvpBattleMatching")["EnemyOwnerIndex"]), peer_owner)
        self.assertEqual(int(self._call("ColosseumBattleMatching", {"IsReload": False})["EnemyInfo"][0]["EnemyOwnerIndex"]), peer_owner)

        # 5) bots_only：即使有真实玩家也只使用脚本对手
        self._write_bots(_raw_config([_custom_bot()], pvp_source="bots_only", colosseum_source="bots_only"), "source_bots_only.json")
        self.assertEqual(int(self._call("PvpBattleMatching")["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)
        self.assertEqual(int(self._call("ColosseumBattleMatching", {"IsReload": False})["EnemyInfo"][0]["EnemyOwnerIndex"]), CUSTOM_OWNER_INDEX)

        # 真实玩家账号数据未被脚本逻辑破坏
        self.assertEqual(len(account_repo.list_accounts()), 2)
        self.assertIsNotNone(account_repo.get_account(peer_owner))


# ------------------------------------------------------------------ 安全回退与旧镜像
class TestPvpBotsFallbacks(PvpBotsIntegrationBase):
    def test_invalid_config_falls_back_logs_and_routes_still_settle(self):
        from store.repos import account_repo

        self._write_bots_text('{"schema_version": 1, "bots": [ broken json ]}', "invalid_pvp_bots.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            match = self._call("PvpBattleMatching")
        log_text = buf.getvalue()
        self.assertIn("[pvp_bots]", log_text, f"非法配置应给出清晰日志: {log_text!r}")
        self.assertIn("回退", log_text)
        self.assertIn("JSON 解析失败", log_text)
        self.assertEqual(int(match["EnemyOwnerIndex"]), 99000001, "回退内置安全默认对手")
        self.assertEqual(match["EnemyUserId"], "Bot_FallbackRookie")
        self.assertEqual(int(match["EnemyVp"]), 1000)
        self.assertEqual(int(match["EnemyRank"]), 10)
        self.assertEqual(len(match["EnemyDeckInfo"]), 5)
        self.assertEqual([int(c["Id"]) for c in match["EnemyCharInfo"]], [6470, 6480, 6490, 6500, 6010])
        self.assertTrue(match.get("EventScheduleInfo"))
        self.assertEqual(_buff_map(match.get("EnemyBuffStatInfo")), _buff_map(match.get("UserBuffStatInfo")))
        seed = int(match["BattleRandomSeed"])

        end = self._call("PvpBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(end["BattleResult"]), 1)
        self.assertEqual(int(end["ChangeVp"]), 25)
        attacks = self._call("PvpBattleHistory").get("AttackHistoryInfo") or []
        self.assertEqual(len(attacks), 1)
        self.assertEqual(int(attacks[0]["EnemyOwnerIndex"]), 99000001)
        self.assertEqual(int(attacks[0]["EnemyVp"]), 1000)
        self.assertEqual(int(attacks[0]["EnemyRank"]), 10)
        replay = self._call("PvpBattleReplayInfo", {"BattleInvenIndex": int(attacks[0]["BattleIndex"])})
        self.assertEqual([int(x) for x in replay["BattleRandomSeed"]], [seed])
        self.assertEqual([int(c["Id"]) for c in replay["RedDeckFullInfo"]["CharInfo"]], [6470, 6480, 6490, 6500, 6010])

        # Colosseum 在非法配置下同样回退安全默认并可结算
        col = self._call("ColosseumBattleMatching", {"IsReload": False})
        col_enemy = col["EnemyInfo"][0]
        self.assertEqual(int(col_enemy["EnemyOwnerIndex"]), 99000001)
        self.assertEqual(col_enemy["EnemyUserId"], "Bot_FallbackRookie")
        self.assertEqual(float(col_enemy["EnemyTopPercent"]), 50.0)
        self.assertNotIn("EnemyEquipInfo", col_enemy)
        start = self._call("ColosseumBattleStart", {"EnemyOwnerIndex": 99000001})
        self.assertEqual(int(start["EnemyInfo"]["EnemyOwnerIndex"]), 99000001)
        col_end = self._call("ColosseumBattleEnd", {"BattleResult": 1})
        self.assertEqual(int(col_end["BattleResult"]), 1)
        col_hist = self._call("ColosseumBattleHistory").get("AttackHistoryInfo") or []
        self.assertEqual(len(col_hist), 1)
        self.assertEqual(int(col_hist[0]["EnemyOwnerIndex"]), 99000001)
        self.assertEqual(int(col_hist[0]["EnemyVp"]), 1000)
        self.assertEqual(int(col_hist[0]["EnemyRank"]), 10)
        self.assertEqual(float(col_hist[0]["EnemyTopPercent"]), 50.0)
        self.assertEqual(list(col_hist[0].get("EnemyBlessIdList") or []), [])
        self.assertIsNone(account_repo.get_account(99000001))
        self.assertEqual(len(account_repo.list_accounts()), 1)

    def test_disabled_bots_keep_legacy_ai_mirror(self):
        from domain import singleplayer_qol
        from store.repos import account_repo

        self._write_bots(_raw_config([_custom_bot()], enabled=False), "pvp_bots_disabled.json")
        mirror = self._call("PvpBattleMatching")
        self.assertEqual(int(mirror["EnemyOwnerIndex"]), 99000001)
        self.assertEqual(mirror["EnemyUserId"], "AI_ArenaBot")
        self.assertEqual(int(mirror["EnemyVp"]), 1050)
        self.assertEqual(_buff_map(mirror.get("EnemyBuffStatInfo")), _buff_map(mirror.get("UserBuffStatInfo")))
        self.assertTrue(mirror.get("EnemyDeckInfo"))
        self.assertTrue(mirror.get("EnemyCharInfo"))

        col = self._call("ColosseumBattleMatching", {"IsReload": False})
        col_enemy = col["EnemyInfo"][0]
        self.assertEqual(int(col_enemy["EnemyOwnerIndex"]), 99000002)
        self.assertEqual(col_enemy["EnemyUserId"], "AI_ColosseumBot")
        self.assertEqual(int(col_enemy["EnemyVp"]), 1050)
        self.assertEqual(float(col_enemy["EnemyTopPercent"]), 50.0)
        self.assertEqual(_buff_map(col_enemy.get("EnemyBuffStatInfo")),
                         _buff_map(singleplayer_qol.pictorial_buff_stats(self.aid)))
        self.assertTrue(col_enemy.get("EnemyDeckInfo"))
        self.assertIsNone(account_repo.get_account(99000002))


if __name__ == "__main__":
    unittest.main()

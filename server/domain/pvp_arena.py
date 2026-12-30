# -*- coding: utf-8 -*-
"""镜中之战 (PvP) 与黄金竞技场 (Colosseum) 领域服务。"""
from __future__ import annotations

import json
import random
import time

import gamedata
import protocol
from domain import economy
from domain import social_multiplayer as mp_dom
from store import repo
from store.repos import account_repo, economy_repo, multiplayer_repo, roster_repo
from store.uow import UnitOfWork

from . import pvp_bots


def _now_ms() -> int:
    return int(time.time() * 1000)


def _rank_for_account(leaderboard: list[dict], account_id: int) -> int:
    for idx, row in enumerate(leaderboard, 1):
        if int(row["account_id"]) == int(account_id):
            return idx
    return len(leaderboard) + 1


def _default_pvp_deck(account_id: int) -> list[dict]:
    chars = roster_repo.list_chars(account_id)[:5]
    out = []
    for idx, ch in enumerate(chars):
        out.append({
            "CharInvenIndex": int(ch["InvenIndex"]),
            "Position": idx,
            "Sequence": idx,
            "CostumeInvenIndex": int(ch.get("UseCostume") or 0),
            "CostumeSeq": [],
            "PrioritySkill": [],
        })
    return out


def _default_colosseum_deck(account_id: int) -> list[dict]:
    chars = roster_repo.list_chars(account_id)[:5]
    out = []
    for idx, ch in enumerate(chars):
        out.append({
            "CharInvenIndex": int(ch["InvenIndex"]),
            "Position": idx,
            "Sequence": idx,
            "CostumeInvenIndex": int(ch.get("UseCostume") or 0),
        })
    return out


def _snapshot_account_pvp_deck(account_id: int, deck_entries: list[dict] | None = None) -> dict:
    chars_all = {int(c["InvenIndex"]): c for c in roster_repo.list_chars(account_id)}
    costumes_all = {int(c["InvenIndex"]): c for c in roster_repo.list_costumes(account_id)}
    equips_all = economy_repo.list_equips(account_id)
    deck = deck_entries or _default_pvp_deck(account_id)
    used_char_ids = {int(d.get("CharInvenIndex") or 0) for d in deck}
    used_chars = [chars_all[cid] for cid in used_char_ids if cid in chars_all] or list(chars_all.values())[:5]
    used_char_set = {int(c["InvenIndex"]) for c in used_chars}
    used_cos_ids = {int(d.get("CostumeInvenIndex") or 0) for d in deck} | {int(c.get("UseCostume") or 0) for c in used_chars}
    used_costumes = [costumes_all[cid] for cid in used_cos_ids if cid in costumes_all] or list(costumes_all.values())[:5]
    used_equips = [e for e in equips_all if int(e.get("UseChar") or 0) in used_char_set]
    from domain import singleplayer_qol
    return {
        "DeckInfo": deck,
        "CharInfo": used_chars,
        "CostumeInfo": used_costumes,
        "EquipInfo": used_equips,
        "BuffStatInfo": singleplayer_qol.pictorial_buff_stats(account_id),
        "AwakeInfo": [],
    }


def _ai_mirror_opponent(caller_aid: int) -> dict:
    """当库里只有单人账号时，生成结构完整的 AI 镜像对手。"""
    caller_snap = _snapshot_account_pvp_deck(caller_aid)
    seed = random.randint(10000, 999999)
    return {
        "EnemyOwnerIndex": 99000001,
        "EnemyUserId": "AI_ArenaBot",
        "EnemyExp": 1000,
        "EnemyVp": 1050,
        "EnemyRank": 10,
        "EnemyGuildBaseInfo": {"Id": 0, "Name": "AI Guild", "Icon": 1, "IconColor": "#FFFFFF", "Grade": 1},
        "EnemyPortraitCostumeId": int((caller_snap["CostumeInfo"][0] if caller_snap["CostumeInfo"] else {}).get("Id") or 64701),
        "EnemyPortraitCostumeDesignId": 0,
        "EnemyDeckInfo": caller_snap["DeckInfo"],
        "EnemyCharInfo": caller_snap["CharInfo"],
        "EnemyCostumeInfo": caller_snap["CostumeInfo"],
        "EnemyEquipInfo": caller_snap["EquipInfo"],
        "BattleRandomSeed": seed,
        "EnemyBuffStatInfo": list(caller_snap.get("BuffStatInfo") or []),
        "EnemyAwakeInfo": [],
        "is_ai": True,
    }


def _build_real_pvp_opponent(target: dict) -> dict:
    """既有真实玩家对手快照（原 _pick_pvp_opponent 真实玩家分支，行为保持不变）。"""
    tid = int(target["id"])
    tpvp = multiplayer_repo.ensure_pvp_user(tid)
    tprof = account_repo.get_profile(tid)
    lb = multiplayer_repo.list_pvp_leaderboard(100)
    def_deck = json.loads(tpvp.get("defense_deck_json") or "[]") or _default_pvp_deck(tid)
    snap = _snapshot_account_pvp_deck(tid, def_deck)
    return {
        "EnemyOwnerIndex": int(target["owner_index"]),
        "EnemyUserId": str(target.get("user_id") or f"Player_{target['owner_index']}"),
        "EnemyExp": int(tprof.get("exp") or 100),
        "EnemyVp": int(tpvp.get("vp") or 1000),
        "EnemyRank": _rank_for_account(lb, tid),
        "EnemyGuildBaseInfo": mp_dom.guild_base_for_account(tid),
        "EnemyPortraitCostumeId": int(tprof.get("portrait_costume_id") or 64701),
        "EnemyPortraitCostumeDesignId": int(tprof.get("portrait_costume_design_id") or 0),
        "EnemyDeckInfo": snap["DeckInfo"],
        "EnemyCharInfo": snap["CharInfo"],
        "EnemyCostumeInfo": snap["CostumeInfo"],
        "EnemyEquipInfo": snap["EquipInfo"],
        "BattleRandomSeed": random.randint(10000, 999999),
        "EnemyBuffStatInfo": list(snap.get("BuffStatInfo") or []),
        "EnemyAwakeInfo": [],
        "is_ai": False,
    }


def _bot_matchmaking_source(mode: str) -> str:
    """读取 pvp_bots 匹配来源；配置模块异常时保持旧的真实玩家/镜像逻辑。"""
    try:
        return pvp_bots.matchmaking_source(mode)
    except Exception as exc:
        print(f"[pvp_arena] 读取 pvp_bots 匹配来源失败，回退旧逻辑: {type(exc).__name__}: {exc}")
        return "players_only"


def _pick_bot_opponent(mode: str, caller_aid: int, *, rng=None) -> dict | None:
    """尝试选择并构建脚本对手快照；无可用对手/任何异常返回 None，由调用方回退既有逻辑。"""
    try:
        if mode == "pvp":
            state = multiplayer_repo.ensure_pvp_user(caller_aid)
        else:
            state = multiplayer_repo.ensure_colosseum_user(caller_aid)
        caller_vp = int(state.get("vp") or 0)
        rotation_index = int(state.get("win_count") or 0) + int(state.get("lose_count") or 0)
        acct = account_repo.get_account_by_id(caller_aid) or {}
        caller_owner = int(acct.get("owner_index") or 0)
        bot = pvp_bots.select_opponent(
            mode,
            caller_vp,
            caller_owner_index=caller_owner,
            rotation_index=rotation_index,
            rng=rng,
            config=pvp_bots.load_config(),
        )
        if bot is None:
            return None
        caller_buff_stats = None
        if bot.get("buff_stats") == "caller":
            from domain import singleplayer_qol
            caller_buff_stats = singleplayer_qol.pictorial_buff_stats(caller_aid)
        return pvp_bots.build_enemy(mode, bot, caller_buff_stats=caller_buff_stats, rng=rng)
    except Exception as exc:
        print(f"[pvp_arena] 脚本对手不可用，回退既有对手逻辑: {type(exc).__name__}: {exc}")
        return None


def _pick_pvp_opponent(caller_aid: int, *, rng=None) -> dict:
    """选择 PvP 对手：按配置来源在真实玩家、脚本对手与旧 AI 镜像之间决策。"""
    peers = [a for a in account_repo.list_accounts() if int(a["id"]) != int(caller_aid) and roster_repo.list_chars(int(a["id"]))]
    source = _bot_matchmaking_source("pvp")
    chooser = rng if rng is not None else random
    if source == "players_only":
        if peers:
            return _build_real_pvp_opponent(chooser.choice(peers))
        return _ai_mirror_opponent(caller_aid)
    if source == "bots_only":
        bot_match = _pick_bot_opponent("pvp", caller_aid, rng=rng)
        return bot_match if bot_match is not None else _ai_mirror_opponent(caller_aid)
    if source == "bots_first":
        bot_match = _pick_bot_opponent("pvp", caller_aid, rng=rng)
        if bot_match is not None:
            return bot_match
        if peers:
            return _build_real_pvp_opponent(chooser.choice(peers))
        return _ai_mirror_opponent(caller_aid)
    # auto（真实玩家优先的旧行为）：真实玩家优先；没有真实对手时才启用脚本对手，仍不可用则退回旧 AI 镜像。
    if peers:
        return _build_real_pvp_opponent(chooser.choice(peers))
    bot_match = _pick_bot_opponent("pvp", caller_aid, rng=rng)
    return bot_match if bot_match is not None else _ai_mirror_opponent(caller_aid)


# ------------------------------------------------------------------ 镜中之战 (PvP, 21)
def pvp_battle_user_info(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    lb = multiplayer_repo.list_pvp_leaderboard(100)
    return {
        "BaseInfo": {
            "Vp": int(u["vp"]),
            "Rank": _rank_for_account(lb, account_id),
            "WinCount": int(u["win_count"]),
            "LoseCount": int(u["lose_count"]),
        },
        "IsSeasonReward": (int(u["win_count"]) + int(u["lose_count"]) > 0) and (not bool(u.get("season_reward_claimed"))),
        "PvpTableChangeSeason": int(u.get("season") or 1),
        "EngineType": 0,
    }


def pvp_battle_deck_info(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    atk = json.loads(u.get("attack_deck_json") or "[]") or _default_pvp_deck(account_id)
    dfs = json.loads(u.get("defense_deck_json") or "[]") or _default_pvp_deck(account_id)
    return {
        "AttackDeckInfo": atk,
        "AttackDeckItemInfo": [],
        "DefenseDeckInfo": dfs,
        "DefenseDeckItemInfo": [],
    }


def pvp_battle_deck_save(account_id: int, deck_type: int, deck_info: list[dict], battle_power: int = 0) -> None:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    payload = json.dumps(list(deck_info or []), ensure_ascii=False)
    if int(deck_type or 0) == 1:
        multiplayer_repo.update_pvp_user(account_id, defense_deck_json=payload)
    else:
        multiplayer_repo.update_pvp_user(account_id, attack_deck_json=payload)
    if battle_power:
        prof = account_repo.get_profile(account_id)
        prof["total_battle_power"] = max(int(prof.get("total_battle_power") or 0), int(battle_power))
        prof["highest_total_battle_power"] = max(int(prof.get("highest_total_battle_power") or 0), int(battle_power))
        account_repo.upsert_profile(account_id, prof)


def pvp_battle_matching(account_id: int, *, rng=None) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    lb = multiplayer_repo.list_pvp_leaderboard(100)
    match = _pick_pvp_opponent(account_id, rng=rng)
    multiplayer_repo.update_pvp_user(account_id, last_match_json=json.dumps(match, ensure_ascii=False))
    now = _now_ms()
    from domain import singleplayer_qol
    return {
        "UserVp": int(u["vp"]),
        "UserRank": _rank_for_account(lb, account_id),
        "UserBuffStatInfo": singleplayer_qol.pictorial_buff_stats(account_id),
        "EnemyOwnerIndex": int(match["EnemyOwnerIndex"]),
        "EnemyUserId": str(match["EnemyUserId"]),
        "EnemyExp": int(match["EnemyExp"]),
        "EnemyVp": int(match["EnemyVp"]),
        "EnemyRank": int(match["EnemyRank"]),
        "EnemyGuildBaseInfo": match["EnemyGuildBaseInfo"],
        "EnemyPortraitCostumeId": int(match["EnemyPortraitCostumeId"]),
        "EnemyPortraitCostumeDesignId": int(match["EnemyPortraitCostumeDesignId"]),
        "EnemyDeckInfo": match["EnemyDeckInfo"],
        "EnemyCharInfo": match["EnemyCharInfo"],
        "EnemyCostumeInfo": match["EnemyCostumeInfo"],
        "EnemyEquipInfo": match["EnemyEquipInfo"],
        "BattleRandomSeed": int(match["BattleRandomSeed"]),
        "EventScheduleInfo": {"Id": 1, "EventType": 1, "EventId": 1, "EventSubId": 1, "StartDate": now - 86400 * 1000, "EndDate": now + 30 * 86400 * 1000, "IsActive": True},
        "EnemyBuffStatInfo": list(match.get("EnemyBuffStatInfo") or []),
        "EnemyAwakeInfo": list(match.get("EnemyAwakeInfo") or []),
    }


def pvp_battle_start(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    match = json.loads(u.get("last_match_json") or "{}")
    seed = int(match.get("BattleRandomSeed") or random.randint(10000, 999999))
    match["BattleRandomSeed"] = seed
    multiplayer_repo.update_pvp_user(account_id, last_match_json=json.dumps(match, ensure_ascii=False))
    return {"BattleRandomSeed": seed}


def pvp_battle_end(account_id: int, battle_result: int) -> dict:
    # BattleResult: 1=Win, 2=Lose (default non-2 -> win if ==1)
    win = int(battle_result or 1) == 1
    with UnitOfWork(account_id):
        u = multiplayer_repo.ensure_pvp_user(account_id)
        match = json.loads(u.get("last_match_json") or "{}")
        if not match:
            raise ValueError("无进行中的镜中之战对局，不能重复结算")

        streak = (int(u.get("streak") or 0) + 1) if win else 0
        bonus = min(15, streak * 3) if win else 0
        delta_vp = 25 if win else -15
        new_vp = max(0, int(u["vp"]) + delta_vp + bonus)
        best_vp = max(int(u.get("best_vp") or 1000), new_vp)
        multiplayer_repo.update_pvp_user(
            account_id,
            vp=new_vp,
            best_vp=best_vp,
            win_count=int(u["win_count"]) + (1 if win else 0),
            lose_count=int(u["lose_count"]) + (0 if win else 1),
            streak=streak,
            last_match_json="{}",
        )

        atk_deck = json.loads(u.get("attack_deck_json") or "[]") or _default_pvp_deck(account_id)
        blue_full = _snapshot_account_pvp_deck(account_id, atk_deck)
        red_full = {
            "DeckInfo": match.get("EnemyDeckInfo") or [],
            "CharInfo": match.get("EnemyCharInfo") or [],
            "CostumeInfo": match.get("EnemyCostumeInfo") or [],
            "EquipInfo": match.get("EnemyEquipInfo") or [],
            "BuffStatInfo": list(match.get("EnemyBuffStatInfo") or []),
            "AwakeInfo": list(match.get("EnemyAwakeInfo") or []),
        }
        seed = int(match.get("BattleRandomSeed") or 123456)
        e_owner = int(match.get("EnemyOwnerIndex") or 99000001)
        e_uid = str(match.get("EnemyUserId") or "AI_ArenaBot")
        # payload 仅用于历史响应展示真实对战时的对手 VP/段位（旧记录无 payload 时仍回退 1000/1）。
        multiplayer_repo.add_pvp_history(
            account_id,
            e_owner,
            e_uid,
            1,
            1 if win else 2,
            delta_vp,
            seed,
            blue_full,
            red_full,
            payload={
                "enemy_vp": int(match["EnemyVp"]) if match.get("EnemyVp") is not None else 1000,
                "enemy_rank": int(match["EnemyRank"]) if match.get("EnemyRank") is not None else 1,
                "bot_id": str(match.get("BotId") or ""),
            },
        )
        _record_pvp_mission(account_id)

        # 若对手是真实存档账号，同步更新其防守方 VP 与防守历史记录
        enemy_acct = account_repo.get_account(e_owner)
        if enemy_acct is not None and int(enemy_acct["id"]) != int(account_id):
            eid = int(enemy_acct["id"])
            eu = multiplayer_repo.ensure_pvp_user(eid)
            def_delta = -15 if win else 10
            def_new_vp = max(0, int(eu["vp"]) + def_delta)
            multiplayer_repo.update_pvp_user(
                eid,
                vp=def_new_vp,
                best_vp=max(int(eu.get("best_vp") or 1000), def_new_vp),
                win_count=int(eu["win_count"]) + (0 if win else 1),
                lose_count=int(eu["lose_count"]) + (1 if win else 0),
            )
            caller = account_repo.get_account_by_id(account_id) or {}
            multiplayer_repo.add_pvp_history(
                eid,
                int(caller.get("owner_index") or 0),
                str(caller.get("user_id") or ""),
                0,
                2 if win else 1,
                def_delta,
                seed,
                red_full,
                blue_full,
            )

        once_rewards = json.loads(u.get("once_rewards_json") or "[]")
        if 1 not in once_rewards and win:
            once_rewards.append(1)
            multiplayer_repo.update_pvp_user(account_id, once_rewards_json=json.dumps(once_rewards))

        bundle = economy.grant_rewards(account_id, [{"Type": 4, "Id": 0, "Count": 2000 if win else 800}], source="pvp_battle_end")

        return {
            "BattleResult": 1 if win else 2,
            "ItemInfo": list(bundle.get("ItemInfo") or []),
            "CharPartnerInfo": [],
            "ChangeVp": delta_vp,
            "ContinueWinVp": bonus,
            "BattleStatisticsInfo": {"AttackDamageInfo": [], "ReceivedDamageInfo": [], "Level": 1},
            "OnceRewardInfo": once_rewards,
        }


def _record_pvp_mission(account_id: int) -> None:
    from . import mission_tracker
    mission_tracker.safe_record(account_id, 10, 1, sub_type=3001)


def _history_payload(row: dict) -> dict:
    """安全解析历史 payload_json；旧行/损坏行返回空 dict（各字段由调用方给默认值）。"""
    try:
        payload = json.loads(row.get("payload_json") or "{}")
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _payload_int(payload: dict, key: str, default: int) -> int:
    value = payload.get(key)
    if value is None:
        return int(default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _payload_float(payload: dict, key: str, default: float) -> float:
    value = payload.get(key)
    if value is None:
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _payload_int_list(payload: dict, key: str) -> list[int]:
    """从历史 payload 安全读取整数列表；缺省/类型损坏时返回 []（旧记录兼容）。"""
    value = payload.get(key)
    if not isinstance(value, (list, tuple)):
        return []
    out: list[int] = []
    for item in value:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _history_row_to_pb(row: dict) -> dict:
    extra = _history_payload(row)
    return {
        "BattleIndex": int(row["battle_index"]),
        "BattleResult": int(row["battle_result"]),
        "EnemyOwnerIndex": int(row["enemy_owner_index"]),
        "EnemyUserId": str(row.get("enemy_user_id") or ""),
        # 新记录在 payload 中保存对战时的敌方 VP/段位；旧记录或异常 payload 回退 1000/1。
        "EnemyVp": _payload_int(extra, "enemy_vp", 1000),
        "EnemyRank": _payload_int(extra, "enemy_rank", 1),
        "EnemyCostumeId": [],
        "EnemyCostumeDesignId": [],
        "ChangeVp": int(row["change_vp"]),
        "ContinueWinVp": 0,
        "TimeValue": int(row["created_at"]),
        "IsNoGame": False,
    }


def pvp_battle_history(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    rows = multiplayer_repo.list_pvp_history(account_id, 30)
    atk = [_history_row_to_pb(r) for r in rows if int(r["is_attack"]) == 1]
    dfs = [_history_row_to_pb(r) for r in rows if int(r["is_attack"]) == 0]
    w, l = int(u["win_count"]), int(u["lose_count"])
    now = _now_ms()
    return {
        "AttackHistoryInfo": atk,
        "DefenseHistoryInfo": dfs,
        "SeasonWinCount": w,
        "SeasonLoseCount": l,
        "SeasonAttackWinCount": w,
        "SeasonAttackLoseCount": l,
        "SeasonDefenseWinCount": sum(1 for r in dfs if int(r["battle_result"]) == 1),
        "SeasonDefenseLoseCount": sum(1 for r in dfs if int(r["battle_result"]) != 1),
        "PrevSeasonAttackWinCount": 0,
        "PrevSeasonAttackLoseCount": 0,
        "PrevSeasonDefenseWinCount": 0,
        "PrevSeasonDefenseLoseCount": 0,
        "DeckSeasonAttackWinCount": w,
        "DeckSeasonAttackLoseCount": l,
        "DeckSeasonDefenseWinCount": 0,
        "DeckSeasonDefenseLoseCount": 0,
        "DeckSeasonAttackResetDate": now,
        "DeckSeasonDefenseResetDate": now,
    }


def pvp_history_deck_info(account_id: int, battle_index: int) -> dict:
    row = multiplayer_repo.get_pvp_history_row(battle_index)
    if row is None:
        empty = _snapshot_account_pvp_deck(account_id)
        return {"UserDeckFullInfo": empty, "EnemyDeckFullInfo": empty}
    return {
        "UserDeckFullInfo": json.loads(row.get("blue_deck_json") or "{}"),
        "EnemyDeckFullInfo": json.loads(row.get("red_deck_json") or "{}"),
    }


def pvp_replay_info(account_id: int, battle_index: int) -> dict:
    row = multiplayer_repo.get_pvp_history_row(battle_index)
    if row is None:
        empty = _snapshot_account_pvp_deck(account_id)
        return {"BlueDeckFullInfo": empty, "RedDeckFullInfo": empty, "BattleRandomSeed": [123456]}
    return {
        "BlueDeckFullInfo": json.loads(row.get("blue_deck_json") or "{}"),
        "RedDeckFullInfo": json.loads(row.get("red_deck_json") or "{}"),
        "BattleRandomSeed": [int(row.get("battle_seed") or 123456)],
    }


def pvp_battle_ranking(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    lb = multiplayer_repo.list_pvp_leaderboard(50)
    rows = []
    my_row = None
    for rank, r in enumerate(lb, 1):
        aid = int(r["account_id"])
        prof = account_repo.get_profile(aid)
        row = {
            "OwnerIndex": int(r["owner_index"]),
            "UserId": str(r["user_id"]),
            "UserExp": int(prof.get("exp") or 1),
            "PortraitCostumeId": int(prof.get("portrait_costume_id") or 64701),
            "PortraitCostumeDesignId": int(prof.get("portrait_costume_design_id") or 0),
            "GuildBaseInfo": mp_dom.guild_base_for_account(aid),
            "BaseInfo": {"Vp": int(r["vp"]), "Rank": rank, "WinCount": int(r["win_count"]), "LoseCount": int(r["lose_count"])},
            "TitleId": int(prof.get("title_id") or 0),
        }
        rows.append(row)
        if aid == int(account_id):
            my_row = row
    if my_row is None:
        acct = account_repo.get_account_by_id(account_id) or {}
        prof = account_repo.get_profile(account_id)
        my_row = {
            "OwnerIndex": int(acct.get("owner_index") or 0),
            "UserId": str(acct.get("user_id") or ""),
            "UserExp": int(prof.get("exp") or 1),
            "PortraitCostumeId": int(prof.get("portrait_costume_id") or 64701),
            "PortraitCostumeDesignId": int(prof.get("portrait_costume_design_id") or 0),
            "GuildBaseInfo": mp_dom.guild_base_for_account(account_id),
            "BaseInfo": {"Vp": int(u["vp"]), "Rank": len(rows) + 1, "WinCount": int(u["win_count"]), "LoseCount": int(u["lose_count"])},
            "TitleId": int(prof.get("title_id") or 0),
        }
    return {"UserRankingInfo": rows, "MyRankingInfo": my_row}


def pvp_rank_user_detail(account_id: int, target_owner_index: int) -> dict:
    target = account_repo.get_account(int(target_owner_index or 0)) or account_repo.get_account_by_id(account_id) or {}
    tid = int(target.get("id") or account_id)
    u = multiplayer_repo.ensure_pvp_user(tid)
    atk = json.loads(u.get("attack_deck_json") or "[]") or _default_pvp_deck(tid)
    dfs = json.loads(u.get("defense_deck_json") or "[]") or _default_pvp_deck(tid)
    return {
        "OwnerIndex": int(target.get("owner_index") or 0),
        "WinCount": int(u["win_count"]),
        "LoseCount": int(u["lose_count"]),
        "AttackDeckInfo": _snapshot_account_pvp_deck(tid, atk),
        "DefenceDeckInfo": _snapshot_account_pvp_deck(tid, dfs),
    }


def pvp_season_reward(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    lb = multiplayer_repo.list_pvp_leaderboard(100)
    with UnitOfWork(account_id):
        if not u.get("season_reward_claimed"):
            multiplayer_repo.update_pvp_user(account_id, season_reward_claimed=1)
            bundle = economy.grant_rewards(account_id, [{"Type": 3, "Id": 0, "Count": 500}], source="pvp_season_reward")
        else:
            bundle = economy.empty_bundle()
    return {
        "Rank": _rank_for_account(lb, account_id),
        "Vp": int(u["vp"]),
        "RewardInfoBundle": bundle,
        "RewardSeason": int(u.get("season") or 1),
        "OnceRewardInfo": json.loads(u.get("once_rewards_json") or "[]"),
    }


def pvp_preset_info(account_id: int) -> dict:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    raw = json.loads(u.get("presets_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    return {
        "AttackPresetInfo": list(raw.get("attack") or []),
        "DefensePresetInfo": list(raw.get("defense") or []),
        "AttackPresetSlot": int(raw.get("attack_slots") or 5),
        "DefensePresetSlot": int(raw.get("defense_slots") or 5),
    }


def pvp_preset_save(account_id: int, deck_type: int, preset_info: dict) -> None:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    raw = json.loads(u.get("presets_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    key = "defense" if int(deck_type or 0) == 1 else "attack"
    items = [p for p in list(raw.get(key) or []) if int(p.get("Slot") or 0) != int(preset_info.get("Slot") or 0)]
    items.append(preset_info)
    items.sort(key=lambda x: int(x.get("Slot") or 0))
    raw[key] = items
    multiplayer_repo.update_pvp_user(account_id, presets_json=json.dumps(raw, ensure_ascii=False))


def pvp_preset_delete(account_id: int, deck_type: int, slots: list[int]) -> None:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    raw = json.loads(u.get("presets_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    key = "defense" if int(deck_type or 0) == 1 else "attack"
    drop = {int(s) for s in (slots or [])}
    raw[key] = [p for p in list(raw.get(key) or []) if int(p.get("Slot") or 0) not in drop]
    multiplayer_repo.update_pvp_user(account_id, presets_json=json.dumps(raw, ensure_ascii=False))


def pvp_preset_info_change(account_id: int, deck_type: int, slot: int, name: str, res_id: int, res_color: int) -> None:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    raw = json.loads(u.get("presets_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    key = "defense" if int(deck_type or 0) == 1 else "attack"
    items = list(raw.get(key) or [])
    for p in items:
        if int(p.get("Slot") or 0) == int(slot):
            if name:
                p["PresetName"] = name
            if res_id:
                p["PresetResourceId"] = int(res_id)
            if res_color:
                p["PresetResourceColor"] = int(res_color)
    raw[key] = items
    multiplayer_repo.update_pvp_user(account_id, presets_json=json.dumps(raw, ensure_ascii=False))


def pvp_preset_slot_add(account_id: int, deck_type: int, add_count: int) -> None:
    u = multiplayer_repo.ensure_pvp_user(account_id)
    raw = json.loads(u.get("presets_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    skey = "defense_slots" if int(deck_type or 0) == 1 else "attack_slots"
    raw[skey] = int(raw.get(skey) or 5) + max(1, int(add_count or 1))
    multiplayer_repo.update_pvp_user(account_id, presets_json=json.dumps(raw, ensure_ascii=False))


# ------------------------------------------------------------------ 黄金竞技场 (Colosseum, 16)
def colosseum_user_info(account_id: int) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    lb = multiplayer_repo.list_colosseum_leaderboard(100)
    rank = _rank_for_account(lb, account_id)
    return {
        "Season": 1,
        "RegularSeason": 1,
        "RankTableChangeSeason": 1,
        "BaseInfo": {
            "Vp": int(u["vp"]),
            "Rank": rank,
            "WinCount": int(u["win_count"]),
            "LoseCount": int(u["lose_count"]),
            "TopPercent": max(1.0, round(rank * 100.0 / max(1, len(lb)), 2)),
        },
        "IsSeasonReward": (int(u["win_count"]) + int(u["lose_count"]) > 0) and (not bool(u.get("season_reward_claimed"))),
        "ApBuyCount": int(u.get("ap") or 10),
    }


def colosseum_bless_info(account_id: int) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    raw = json.loads(u.get("bless_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    return {"AttackId": list(raw.get("attack") or []), "DefenseId": list(raw.get("defense") or [])}


def colosseum_bless_save(account_id: int, bless_list: list[dict]) -> None:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    raw = json.loads(u.get("bless_json") or "{}")
    if isinstance(raw, list):
        raw = {}
    for b in (bless_list or []):
        dt = int(b.get("DeckType") or 0)
        key = "defense" if dt == 1 else "attack"
        raw[key] = [int(x) for x in (b.get("Id") or [])]
    multiplayer_repo.update_colosseum_user(account_id, bless_json=json.dumps(raw))


def colosseum_preset_delete(account_id: int, slots: list[int]) -> None:
    st = repo.get_section(account_id, "crud:colosseum_preset") or {}
    if isinstance(st, dict):
        for s in (slots or []):
            st.pop(str(int(s)), None)
        repo.save_section(account_id, "crud:colosseum_preset", st)


def colosseum_preset_info_change(account_id: int, slot: int, name: str, res_id: int, res_color: int) -> None:
    st = repo.get_section(account_id, "crud:colosseum_preset") or {}
    if isinstance(st, dict) and str(int(slot)) in st:
        cur = dict(st[str(int(slot))])
        if name:
            cur["PresetName"] = name
        if res_id:
            cur["PresetResourceId"] = int(res_id)
        if res_color:
            cur["PresetResourceColor"] = int(res_color)
        st[str(int(slot))] = cur
        repo.save_section(account_id, "crud:colosseum_preset", st)


def _snapshot_colosseum_full(account_id: int) -> dict:
    cd_sec = repo.get_section(account_id, "crud:colosseum_deck") or {}
    raw_deck = list(cd_sec.get("DeckInfo") or []) if isinstance(cd_sec, dict) else []
    deck = raw_deck or _default_colosseum_deck(account_id)
    snap = _snapshot_account_pvp_deck(account_id, deck)
    bl = colosseum_bless_info(account_id)
    return {
        "DeckInfo": deck,
        "CharInfo": snap["CharInfo"],
        "CostumeInfo": snap["CostumeInfo"],
        "EquipInfo": snap["EquipInfo"],
        "BuffStatInfo": list(snap.get("BuffStatInfo") or []),
        "AwakeInfo": [],
        "AttackBlessId": bl["AttackId"],
        "DefenseBlessId": bl["DefenseId"],
    }


def _ai_mirror_colosseum_opponent(account_id: int) -> dict:
    """既有单人 AI 镜像（原 _build_colosseum_enemy 无真实对手分支，行为保持不变）。"""
    snap = _snapshot_colosseum_full(account_id)
    return {
        "EnemyOwnerIndex": 99000002,
        "EnemyUserId": "AI_ColosseumBot",
        "EnemyExp": 1000,
        "EnemyVp": 1050,
        "EnemyGuildBaseInfo": {"Id": 0, "Name": "", "Icon": 0, "IconColor": "", "Grade": 0},
        "EnemyPortraitCostumeId": int((snap["CostumeInfo"][0] if snap["CostumeInfo"] else {}).get("Id") or 64701),
        "EnemyPortraitCostumeDesignId": 0,
        "EnemyDeckInfo": snap["DeckInfo"],
        "EnemyCharInfo": snap["CharInfo"],
        "EnemyCostumeInfo": snap["CostumeInfo"],
        "EnemyBuffStatInfo": list(snap.get("BuffStatInfo") or []),
        "EnemyAwakeInfo": [],
        "EnemyBlessId": [],
        "BattleRandomSeed": random.randint(10000, 999999),
        "EnemyTopPercent": 50.0,
    }


def _build_real_colosseum_opponent(target: dict) -> dict:
    """既有真实玩家 Colosseum 对手快照（原 _build_colosseum_enemy 真实玩家分支，行为保持不变）。"""
    tid = int(target["id"])
    tcol = multiplayer_repo.ensure_colosseum_user(tid)
    tprof = account_repo.get_profile(tid)
    snap = _snapshot_colosseum_full(tid)
    return {
        "EnemyOwnerIndex": int(target["owner_index"]),
        "EnemyUserId": str(target.get("user_id") or f"Player_{target['owner_index']}"),
        "EnemyExp": int(tprof.get("exp") or 100),
        "EnemyVp": int(tcol.get("vp") or 1000),
        "EnemyGuildBaseInfo": mp_dom.guild_base_for_account(tid),
        "EnemyPortraitCostumeId": int(tprof.get("portrait_costume_id") or 64701),
        "EnemyPortraitCostumeDesignId": int(tprof.get("portrait_costume_design_id") or 0),
        "EnemyDeckInfo": snap["DeckInfo"],
        "EnemyCharInfo": snap["CharInfo"],
        "EnemyCostumeInfo": snap["CostumeInfo"],
        "EnemyBuffStatInfo": list(snap.get("BuffStatInfo") or []),
        "EnemyAwakeInfo": [],
        "EnemyBlessId": snap["DefenseBlessId"],
        "BattleRandomSeed": random.randint(10000, 999999),
        "EnemyTopPercent": 20.0,
    }


def _build_colosseum_enemy(account_id: int, *, rng=None) -> dict:
    """选择 Colosseum 对手：按配置来源在真实玩家、脚本对手与旧 AI 镜像之间决策。"""
    peers = [a for a in account_repo.list_accounts() if int(a["id"]) != int(account_id) and roster_repo.list_chars(int(a["id"]))]
    source = _bot_matchmaking_source("colosseum")
    chooser = rng if rng is not None else random
    if source == "players_only":
        if peers:
            return _build_real_colosseum_opponent(chooser.choice(peers))
        return _ai_mirror_colosseum_opponent(account_id)
    if source == "bots_only":
        bot_match = _pick_bot_opponent("colosseum", account_id, rng=rng)
        return bot_match if bot_match is not None else _ai_mirror_colosseum_opponent(account_id)
    if source == "bots_first":
        bot_match = _pick_bot_opponent("colosseum", account_id, rng=rng)
        if bot_match is not None:
            return bot_match
        if peers:
            return _build_real_colosseum_opponent(chooser.choice(peers))
        return _ai_mirror_colosseum_opponent(account_id)
    # auto（真实玩家优先的旧行为）：真实玩家优先；没有真实对手时才启用脚本对手，仍不可用则退回旧 AI 镜像。
    if peers:
        return _build_real_colosseum_opponent(chooser.choice(peers))
    bot_match = _pick_bot_opponent("colosseum", account_id, rng=rng)
    return bot_match if bot_match is not None else _ai_mirror_colosseum_opponent(account_id)


def colosseum_battle_matching(account_id: int, is_reload: bool = False, *, rng=None) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    lb = multiplayer_repo.list_colosseum_leaderboard(100)
    enemies = [_build_colosseum_enemy(account_id, rng=rng)]
    reload_cnt = int(u.get("reload_count") or 0) + (1 if is_reload else 0)
    multiplayer_repo.update_colosseum_user(account_id, reload_count=reload_cnt, last_match_json=json.dumps(enemies, ensure_ascii=False))
    return {
        "UserVp": int(u["vp"]),
        "UserRank": _rank_for_account(lb, account_id),
        "EnemyInfo": enemies,
        "FirstAttackTeam": 1,
        "MatchReloadCount": reload_cnt,
    }


def colosseum_battle_start(account_id: int, enemy_owner_index: int) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    enemies = json.loads(u.get("last_match_json") or "[]")
    picked = next((e for e in enemies if int(e.get("EnemyOwnerIndex") or 0) == int(enemy_owner_index)), None)
    if picked is None:
        picked = enemies[0] if enemies else _build_colosseum_enemy(account_id)
    now = _now_ms()
    from domain import singleplayer_qol
    return {
        "UserBuffStatInfo": singleplayer_qol.pictorial_buff_stats(account_id),
        "EventScheduleInfo": {"Id": 1, "EventType": 1, "EventId": 1, "EventSubId": 1, "StartDate": now - 86400 * 1000, "EndDate": now + 30 * 86400 * 1000, "IsActive": True},
        "EnemyInfo": picked,
    }


def colosseum_battle_end(account_id: int, battle_result: int) -> dict:
    win = int(battle_result or 1) == 1
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    enemies = json.loads(u.get("last_match_json") or "[]")
    enemy = enemies[0] if enemies else _build_colosseum_enemy(account_id)
    delta_vp = 30 if win else -10
    new_vp = max(0, int(u["vp"]) + delta_vp)
    streak = (int(u.get("streak") or 0) + 1) if win else 0
    multiplayer_repo.update_colosseum_user(
        account_id,
        vp=new_vp,
        best_vp=max(int(u.get("best_vp") or 1000), new_vp),
        win_count=int(u["win_count"]) + (1 if win else 0),
        lose_count=int(u["lose_count"]) + (0 if win else 1),
        streak=streak,
    )
    blue_full = _snapshot_colosseum_full(account_id)
    red_full = {
        "DeckInfo": enemy.get("EnemyDeckInfo") or [],
        "CharInfo": enemy.get("EnemyCharInfo") or [],
        "CostumeInfo": enemy.get("EnemyCostumeInfo") or [],
        # 脚本对手的装备快照在匹配协议中无对应字段（ColosseumMatchEnemyInfo 无 EnemyEquipInfo），
        # 但内部快照保留 EnemyEquipInfo 供回放记录；真实玩家/旧镜像没有该键时仍为 []。
        "EquipInfo": enemy.get("EnemyEquipInfo") or [],
        "BuffStatInfo": list(enemy.get("EnemyBuffStatInfo") or []),
        "AwakeInfo": list(enemy.get("EnemyAwakeInfo") or []),
        "AttackBlessId": [],
        "DefenseBlessId": enemy.get("EnemyBlessId") or [],
    }
    multiplayer_repo.add_colosseum_history(
        account_id,
        int(enemy.get("EnemyOwnerIndex") or 0),
        str(enemy.get("EnemyUserId") or ""),
        1 if win else 2,
        delta_vp,
        int(enemy.get("BattleRandomSeed") or 123456),
        payload={
            "blue": blue_full,
            "red": red_full,
            # 供 ColosseumBattleHistory 展示真实对战时的对手 VP / Top% / 祝福；旧记录缺省时仍回退 1000/1/20.0/[]。
            "enemy_vp": int(enemy["EnemyVp"]) if enemy.get("EnemyVp") is not None else 1000,
            "enemy_rank": int(enemy["EnemyRank"]) if enemy.get("EnemyRank") is not None else 1,
            "enemy_top_percent": float(enemy["EnemyTopPercent"]) if enemy.get("EnemyTopPercent") is not None else 20.0,
            "enemy_bless_id": [int(x) for x in (enemy.get("EnemyBlessId") or [])],
        },
    )
    with UnitOfWork(account_id):
        bundle = economy.grant_rewards(account_id, [{"Type": 4, "Id": 0, "Count": 2500 if win else 1000}], source="colosseum_battle_end")
        from . import mission_tracker
        if win:
            mission_tracker.safe_record(account_id, 346, 1)
    return {
        "BattleResult": 1 if win else 2,
        "ChangeVp": delta_vp,
        "ContinueWinVp": min(15, streak * 3) if win else 0,
        "BattleStatisticsInfo": {"AttackDamageInfo": [], "ReceivedDamageInfo": [], "Level": 1},
        "RewardInfoBundle": bundle,
        "ResultTopPercent": 10.0,
    }


def _colosseum_history_row_to_pb(row: dict) -> dict:
    extra = _history_payload(row)
    return {
        "BattleIndex": int(row["battle_index"]),
        "BattleResult": int(row["battle_result"]),
        "EnemyOwnerIndex": int(row["enemy_owner_index"]),
        "EnemyUserId": str(row.get("enemy_user_id") or ""),
        "EnemyVp": _payload_int(extra, "enemy_vp", 1000),
        "EnemyRank": _payload_int(extra, "enemy_rank", 1),
        "EnemyCostumeId": [],
        "EnemyCostumeDesignId": [],
        "ChangeVp": int(row["change_vp"]),
        "TimeValue": int(row["created_at"]),
        "EnemyTopPercent": _payload_float(extra, "enemy_top_percent", 20.0),
        "IsNoGame": False,
        "EnemyBlessIdList": _payload_int_list(extra, "enemy_bless_id"),
    }


def colosseum_battle_history(account_id: int) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    rows = multiplayer_repo.list_colosseum_history(account_id, 30)
    atk = [_colosseum_history_row_to_pb(r) for r in rows]
    now = _now_ms()
    return {
        "AttackHistoryInfo": atk,
        "DefenseHistoryInfo": [],
        "SeasonWinCount": int(u["win_count"]),
        "SeasonLoseCount": int(u["lose_count"]),
        "SeasonAttackWinCount": int(u["win_count"]),
        "SeasonAttackLoseCount": int(u["lose_count"]),
        "SeasonDefenseWinCount": 0,
        "SeasonDefenseLoseCount": 0,
        "PrevSeasonAttackWinCount": 0,
        "PrevSeasonAttackLoseCount": 0,
        "PrevSeasonDefenseWinCount": 0,
        "PrevSeasonDefenseLoseCount": 0,
        "DeckSeasonAttackWinCount": int(u["win_count"]),
        "DeckSeasonAttackLoseCount": int(u["lose_count"]),
        "DeckSeasonDefenseWinCount": 0,
        "DeckSeasonDefenseLoseCount": 0,
        "DeckSeasonAttackResetDate": now,
        "DeckSeasonDefenseResetDate": now,
    }


def colosseum_replay_info(account_id: int, battle_index: int) -> dict:
    row = multiplayer_repo.get_colosseum_history_row(battle_index)
    if row is None:
        empty = _snapshot_colosseum_full(account_id)
        return {"BlueDeckFullInfo": empty, "RedDeckFullInfo": empty, "BattleRandomSeed": 123456, "WorldBuffId": 0, "FirstAttackTeam": 1}
    p = json.loads(row.get("payload_json") or "{}")
    empty = _snapshot_colosseum_full(account_id)
    return {
        "BlueDeckFullInfo": p.get("blue") or empty,
        "RedDeckFullInfo": p.get("red") or empty,
        "BattleRandomSeed": int(row.get("battle_seed") or 123456),
        "WorldBuffId": 0,
        "FirstAttackTeam": 1,
    }


def colosseum_ranking(account_id: int) -> dict:
    lb = multiplayer_repo.list_colosseum_leaderboard(50)
    rows = []
    my_row = None
    for rank, r in enumerate(lb, 1):
        aid = int(r["account_id"])
        prof = account_repo.get_profile(aid)
        row = {
            "OwnerIndex": int(r["owner_index"]),
            "UserId": str(r["user_id"]),
            "UserExp": int(prof.get("exp") or 1),
            "PortraitCostumeId": int(prof.get("portrait_costume_id") or 64701),
            "PortraitCostumeDesignId": int(prof.get("portrait_costume_design_id") or 0),
            "GuildBaseInfo": mp_dom.guild_base_for_account(aid),
            "BaseInfo": {"Vp": int(r["vp"]), "Rank": rank, "WinCount": int(r["win_count"]), "LoseCount": int(r["lose_count"]), "TopPercent": 1.0},
            "TitleId": int(prof.get("title_id") or 0),
        }
        rows.append(row)
        if aid == int(account_id):
            my_row = row
    if my_row is None:
        acct = account_repo.get_account_by_id(account_id) or {}
        prof = account_repo.get_profile(account_id)
        u = multiplayer_repo.ensure_colosseum_user(account_id)
        my_row = {
            "OwnerIndex": int(acct.get("owner_index") or 0),
            "UserId": str(acct.get("user_id") or ""),
            "UserExp": int(prof.get("exp") or 1),
            "PortraitCostumeId": int(prof.get("portrait_costume_id") or 64701),
            "PortraitCostumeDesignId": int(prof.get("portrait_costume_design_id") or 0),
            "GuildBaseInfo": mp_dom.guild_base_for_account(account_id),
            "BaseInfo": {"Vp": int(u["vp"]), "Rank": len(rows) + 1, "WinCount": int(u["win_count"]), "LoseCount": int(u["lose_count"]), "TopPercent": 100.0},
            "TitleId": int(prof.get("title_id") or 0),
        }
    return {"UserRankingInfo": rows, "MyRankingInfo": my_row}


def colosseum_rank_detail(account_id: int, target_owner_index: int) -> dict:
    target = account_repo.get_account(int(target_owner_index or 0)) or account_repo.get_account_by_id(account_id) or {}
    tid = int(target.get("id") or account_id)
    u = multiplayer_repo.ensure_colosseum_user(tid)
    return {
        "OwnerIndex": int(target.get("owner_index") or 0),
        "WinCount": int(u["win_count"]),
        "LoseCount": int(u["lose_count"]),
        "DeckInfo": _snapshot_colosseum_full(tid),
    }


def colosseum_season_reward(account_id: int) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    with UnitOfWork(account_id):
        if not u.get("season_reward_claimed"):
            multiplayer_repo.update_colosseum_user(account_id, season_reward_claimed=1)
            bundle = economy.grant_rewards(account_id, [{"Type": 3, "Id": 0, "Count": 500}], source="colosseum_season_reward")
        else:
            bundle = economy.empty_bundle()
    return {"TopPercent": 10.0, "Vp": int(u["vp"]), "RewardInfoBundle": bundle, "RewardSeason": 1}


def colosseum_ap_buy(account_id: int) -> dict:
    u = multiplayer_repo.ensure_colosseum_user(account_id)
    new_ap = int(u.get("ap") or 10) + 5
    multiplayer_repo.update_colosseum_user(account_id, ap=new_ap)
    return {"RewardInfoBundle": economy.empty_bundle(), "ApBuyCount": new_ap}

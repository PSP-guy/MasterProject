# -*- coding: utf-8 -*-
"""PvP（镜中之战）/ Colosseum（黄金竞技场）可定制脚本对手：加载、校验、选择与快照构建。

导航（AI 可读）:
1. 配置来源与热加载: ``config_path`` → ``load_config`` / ``reload_config`` / ``validate_config_file``
2. 配置校验与归一化: ``validate_config``（结构校验 → gamedata 存在性/上限校验）
3. 匹配来源: ``matchmaking_source``（auto / bots_first / bots_only / players_only）
4. 选择逻辑: ``eligible_bots`` / ``select_opponent``（分数段、模式、权重、指定首选、轮换、可注入 RNG）
5. 快照构建: ``build_enemy`` / ``build_pvp_enemy`` / ``build_colosseum_enemy``
6. 配套文件: 默认配置 ``server/config/pvp_bots.json``、CLI ``server/tools/pvp_bots_cli.py``、
   用户文档 ``docs/PVP_BOTS.md``、测试 ``server/tests/unit/test_pvp_bots.py`` 与
   ``server/tests/integration/test_pvp_bots.py``。

设计约束（必须保持）:
- 本模块只做纯逻辑 + gamedata 只读查询；不读写 SQLite、真实存档、users.json、网络或其他运行态文件。
- 服务端对 PvP/Colosseum 是"结果信任客户端"：脚本对手只负责生成匹配展示与战斗所需的对手快照，
  不参与战斗验算，不写入排行榜，不修改任何真实玩家数据。
- 加载/校验/构建的任何异常都不得让 PvP 接口崩溃：
  * 配置读取或校验失败 → 打印 ``[pvp_bots]`` 日志并回退到内置安全默认（``source="fallback"``）；
  * 选择不到对手 / 构建快照失败 → 返回 ``None`` 或抛给调用方捕获，由 ``domain.pvp_arena`` 回退旧逻辑。
- 对手快照字段严格对齐协议: PvpBattleMatchingResponse / ColosseumMatchEnemyInfo 中的
  EnemyOwnerIndex、EnemyUserId、EnemyExp、EnemyVp、EnemyRank、EnemyGuildBaseInfo、
  EnemyPortraitCostumeId、EnemyDeckInfo、EnemyCharInfo、EnemyCostumeInfo、EnemyEquipInfo、
  EnemyBuffStatInfo、EnemyAwakeInfo、EnemyBlessId、BattleRandomSeed、EnemyTopPercent 等；
  角色/服装/装备/觉醒值全部通过 gamedata 校验，不凭空编造字段。
"""
from __future__ import annotations

import copy
import json
import math
import os
import random
import re
import threading
from dataclasses import dataclass, field

import gamedata

__all__ = [
    "DEFAULT_CONFIG_PATH",
    "ENV_CONFIG_PATH",
    "SCHEMA_VERSION",
    "MODES",
    "LoadedConfig",
    "config_path",
    "validate_config",
    "validate_config_file",
    "load_config",
    "reload_config",
    "matchmaking_source",
    "eligible_bots",
    "select_opponent",
    "build_enemy",
    "build_pvp_enemy",
    "build_colosseum_enemy",
    "bot_by_id",
    "bot_owner_index",
]

# ------------------------------------------------------------------ 常量
DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "pvp_bots.json"
)
ENV_CONFIG_PATH = "BD2_PVP_BOTS_CONFIG"
SCHEMA_VERSION = 1
LOG_PREFIX = "[pvp_bots]"

MODES = ("pvp", "colosseum")
MATCHMAKING_SOURCES = ("auto", "bots_first", "bots_only", "players_only")
ROTATION_STRATEGIES = ("weighted", "round_robin")

# 合成 owner_index 保留区间：真实账号从 32xxxxxx 起，99xxxxxx 段不会与真实账号冲突。
BOT_OWNER_INDEX_MIN = 99000000
BOT_OWNER_INDEX_MAX = 99999999

MAX_BOTS = 64
MAX_DECK_SIZE = 5
MAX_EQUIPS_PER_CHAR = 5
DEFAULT_PORTRAIT_COSTUME_ID = 64701
_SEED_MIN = 1
_SEED_MAX = 2147483647
_INT32_MAX = 2147483647

_BOT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

# 结构校验用的字段白名单（所有层级均允许以 "_" 开头的注释键）。
_ROOT_KEYS = {"schema_version", "enabled", "defaults", "matchmaking", "bots"}
_DEFAULTS_KEYS = {"rotation", "buff_stats", "battle_seed"}
_MATCHMAKING_KEYS = {"pvp", "colosseum"}
_MATCHMAKING_MODE_KEYS = {"source"}
_BOT_KEYS = {
    "id", "name", "enabled", "owner_index", "user_id", "enemy_exp", "vp", "rank",
    "guild", "portrait_costume_id", "portrait_costume_design_id", "top_percent",
    "bless_id", "battle_seed", "buff_stats", "match", "lineups",
}
_GUILD_KEYS = {"Id", "Name", "Icon", "IconColor", "Grade"}
_MATCH_KEYS = {"modes", "vp_min", "vp_max", "weight", "preferred_for", "preferred"}
_LINEUP_KEYS = {"weight", "characters"}
_CHAR_KEYS = {
    "char_id", "costume_id", "level", "costume_level", "talent_level",
    "solidarity_reward", "hp", "awake", "equips",
}
_AWAKE_KEYS = {"is_awake", "imprint_slot_1_level", "imprint_slot_2_level", "imprint_slot_3_level"}
_EQUIP_KEYS = {"equip_id", "level", "main_options", "sub_options", "private_option", "ranks"}
_OPTION_KEYS = {"GroupId", "Id"}
_SEED_KEYS = {"strategy", "min", "max", "value"}
_BUFF_KEYS = {"BuffCategory", "StatType", "StatValue"}

_DEFAULT_BATTLE_SEED: dict = {"strategy": "random", "min": 10000, "max": 999999}
_DEFAULT_DEFAULTS: dict = {
    "rotation": "weighted",
    "buff_stats": "caller",
    "battle_seed": dict(_DEFAULT_BATTLE_SEED),
}
_DEFAULT_MATCHMAKING: dict = {
    "pvp": {"source": "bots_first"},
    "colosseum": {"source": "bots_first"},
}
_DEFAULT_GUILD: dict = {"Id": 0, "Name": "", "Icon": 0, "IconColor": "", "Grade": 0}


# ------------------------------------------------------------------ 结果对象与缓存
@dataclass(frozen=True)
class LoadedConfig:
    """一次配置加载的不可变结果。

    ``source``:
      - ``"file"``     : 成功读取并通过完整校验（含 gamedata 一致性校验）；
      - ``"fallback"`` : 读取/校验失败，已回退内置安全默认，``errors`` 记录原因；
      - ``"builtin"``  : 仅供内置默认缓存内部使用。
    """

    bots: tuple[dict, ...] = ()
    defaults: dict = field(default_factory=lambda: copy.deepcopy(_DEFAULT_DEFAULTS))
    matchmaking: dict = field(default_factory=lambda: copy.deepcopy(_DEFAULT_MATCHMAKING))
    enabled: bool = True
    schema_version: int = SCHEMA_VERSION
    path: str = ""
    source: str = "file"
    errors: tuple[str, ...] = ()

    def bot_by_id(self, bot_id: str) -> dict | None:
        for bot in self.bots:
            if bot.get("id") == str(bot_id or ""):
                return copy.deepcopy(bot)
        return None

    def to_dict(self) -> dict:
        """CLI / 调试用 JSON 友好视图（深拷贝，修改不会污染缓存）。"""
        return {
            "path": self.path,
            "source": self.source,
            "errors": list(self.errors),
            "enabled": self.enabled,
            "schema_version": self.schema_version,
            "defaults": copy.deepcopy(self.defaults),
            "matchmaking": copy.deepcopy(self.matchmaking),
            "bots": copy.deepcopy(list(self.bots)),
        }


_CACHE_LOCK = threading.RLock()
_CACHE: dict = {"key": None, "config": None}
_SAFE_CFG_CACHE: LoadedConfig | None = None
_BLESS_IDS_CACHE: set[int] | None = None
_EQUIP_GROUP_ROWS_CACHE: dict[int, tuple[dict, ...]] | None = None


# ------------------------------------------------------------------ 基础工具
def _log(message: str) -> None:
    print(f"{LOG_PREFIX} {message}")


def _add_error(errors: list[str], path: str, message: str) -> None:
    errors.append(f"{path}: {message}")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _check_keys(obj: dict, path: str, allowed: set[str], errors: list[str]) -> None:
    for key in obj:
        if not isinstance(key, str):
            _add_error(errors, path, f"键必须为字符串，当前为 {key!r}")
            continue
        if key.startswith("_"):
            continue
        if key not in allowed:
            _add_error(errors, f"{path}.{key}", "未知字段（可用 _ 开头的键写注释）")


def _int_value(obj: dict, key: str, path: str, errors: list[str], default, *,
               minimum: int | None = None, maximum: int | None = None, required: bool = False):
    if key not in obj or obj[key] is None:
        if required:
            _add_error(errors, f"{path}.{key}", "必填整数")
            return None
        return default
    value = obj[key]
    if not _is_int(value):
        _add_error(errors, f"{path}.{key}", f"必须为整数，当前为 {value!r}")
        return default
    if minimum is not None and value < minimum:
        _add_error(errors, f"{path}.{key}", f"必须 >= {minimum}，当前为 {value}")
        return default
    if maximum is not None and value > maximum:
        _add_error(errors, f"{path}.{key}", f"必须 <= {maximum}，当前为 {value}")
        return default
    return int(value)


def _bool_value(obj: dict, key: str, path: str, errors: list[str], default: bool) -> bool:
    if key not in obj or obj[key] is None:
        return default
    value = obj[key]
    if not isinstance(value, bool):
        _add_error(errors, f"{path}.{key}", f"必须为 true / false，当前为 {value!r}")
        return default
    return value


def _normalize_mode(mode) -> str:
    value = str(mode or "").strip().lower()
    if value not in MODES:
        raise ValueError(f"未知模式: {mode!r}（可选: pvp / colosseum）")
    return value


def _resolve_rng(rng=None, seed=None):
    """注入的 random.Random 优先；否则按 seed 构造；否则使用模块级 random。"""
    if rng is not None:
        return rng
    if seed is not None:
        return random.Random(int(seed))
    return random


# ------------------------------------------------------------------ 结构解析与归一化
def _parse_battle_seed(value, path: str, errors: list[str], *, default: dict) -> dict:
    if value is None:
        return copy.deepcopy(default)
    if _is_int(value):
        if _SEED_MIN <= value <= _SEED_MAX:
            return {"strategy": "fixed", "value": int(value)}
        _add_error(errors, path, f"固定随机种子必须在 {_SEED_MIN}..{_SEED_MAX} 之间")
        return copy.deepcopy(default)
    if not isinstance(value, dict):
        _add_error(errors, path, "必须为对象 {strategy, ...} 或固定整数种子")
        return copy.deepcopy(default)
    _check_keys(value, path, _SEED_KEYS, errors)
    strategy = value.get("strategy", "random")
    if not isinstance(strategy, str) or strategy not in ("random", "fixed"):
        _add_error(errors, f"{path}.strategy", "必须为 \"random\" 或 \"fixed\"")
        return copy.deepcopy(default)
    if strategy == "fixed":
        if value.get("value") is None:
            _add_error(errors, f"{path}.value", f"fixed 策略必须提供 {_SEED_MIN}..{_SEED_MAX} 的整数 value")
            return copy.deepcopy(default)
        v = _int_value(value, "value", path, errors, None, minimum=_SEED_MIN, maximum=_SEED_MAX, required=True)
        if v is None:
            return copy.deepcopy(default)
        return {"strategy": "fixed", "value": int(v)}
    lo = _int_value(value, "min", path, errors, 10000, minimum=_SEED_MIN, maximum=_SEED_MAX)
    hi = _int_value(value, "max", path, errors, 999999, minimum=_SEED_MIN, maximum=_SEED_MAX)
    if value.get("value") is not None:
        _add_error(errors, f"{path}.value", "random 策略不使用 value 字段")
    if lo > hi:
        _add_error(errors, path, f"random 策略要求 min <= max（当前 {lo} > {hi}）")
    return {"strategy": "random", "min": int(lo), "max": int(hi)}


def _parse_buff_stats(value, path: str, errors: list[str], *, default):
    if value is None:
        return copy.deepcopy(default)
    if isinstance(value, str):
        if value.strip() == "caller":
            return "caller"
        _add_error(errors, path, "字符串只能是 \"caller\"（继承当前玩家图鉴/增益属性）")
        return copy.deepcopy(default)
    if not isinstance(value, list):
        _add_error(errors, path, "必须为 \"caller\" 或增益条目数组 [{BuffCategory, StatType, StatValue}]")
        return copy.deepcopy(default)
    out: list[dict] = []
    for i, entry in enumerate(value):
        epath = f"{path}[{i}]"
        if not isinstance(entry, dict):
            _add_error(errors, epath, "必须为对象 {BuffCategory, StatType, StatValue}")
            continue
        _check_keys(entry, epath, _BUFF_KEYS, errors)
        cat = _int_value(entry, "BuffCategory", epath, errors, 0, minimum=0)
        st = _int_value(entry, "StatType", epath, errors, 0, minimum=1, required=True)
        sv_raw = entry.get("StatValue")
        if not _is_number(sv_raw):
            _add_error(errors, f"{epath}.StatValue", "必填数值")
            sv = 0.0
        else:
            sv = float(sv_raw)
        if st is None:
            st = 0
        item: dict = {"StatType": int(st), "StatValue": round(sv, 6)}
        if cat:
            item["BuffCategory"] = int(cat)
        out.append(item)
    return out


def _parse_defaults(raw, errors: list[str]) -> dict:
    defaults = copy.deepcopy(_DEFAULT_DEFAULTS)
    if raw is None:
        return defaults
    if not isinstance(raw, dict):
        _add_error(errors, "defaults", "必须为对象")
        return defaults
    _check_keys(raw, "defaults", _DEFAULTS_KEYS, errors)
    if raw.get("rotation") is not None:
        rotation = raw["rotation"]
        if not isinstance(rotation, str) or rotation not in ROTATION_STRATEGIES:
            _add_error(errors, "defaults.rotation", f"必须为 {', '.join(ROTATION_STRATEGIES)} 之一")
        else:
            defaults["rotation"] = rotation
    if "buff_stats" in raw:
        defaults["buff_stats"] = _parse_buff_stats(
            raw.get("buff_stats"), "defaults.buff_stats", errors, default=defaults["buff_stats"]
        )
    if "battle_seed" in raw:
        defaults["battle_seed"] = _parse_battle_seed(
            raw.get("battle_seed"), "defaults.battle_seed", errors, default=defaults["battle_seed"]
        )
    return defaults


def _parse_matchmaking(raw, errors: list[str]) -> dict:
    out = copy.deepcopy(_DEFAULT_MATCHMAKING)
    if raw is None:
        return out
    if not isinstance(raw, dict):
        _add_error(errors, "matchmaking", "必须为对象")
        return out
    _check_keys(raw, "matchmaking", _MATCHMAKING_KEYS, errors)
    for mode in MODES:
        if mode not in raw or raw[mode] is None:
            continue
        mpath = f"matchmaking.{mode}"
        mval = raw[mode]
        if isinstance(mval, str):
            source = mval.strip()
        elif isinstance(mval, dict):
            _check_keys(mval, mpath, _MATCHMAKING_MODE_KEYS, errors)
            source = mval.get("source", "auto")
        else:
            _add_error(errors, mpath, "必须为对象 {\"source\": ...} 或来源字符串")
            continue
        if not isinstance(source, str) or source not in MATCHMAKING_SOURCES:
            _add_error(errors, f"{mpath}.source", f"必须为 {', '.join(MATCHMAKING_SOURCES)} 之一")
            continue
        out[mode] = {"source": source}
    return out


def _parse_guild(raw, path: str, errors: list[str]) -> dict:
    out = dict(_DEFAULT_GUILD)
    if raw is None:
        return out
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return out
    _check_keys(raw, path, _GUILD_KEYS, errors)
    out["Id"] = _int_value(raw, "Id", path, errors, 0, minimum=0)
    out["Icon"] = _int_value(raw, "Icon", path, errors, 0, minimum=0)
    out["Grade"] = _int_value(raw, "Grade", path, errors, 0, minimum=0)
    for key in ("Name", "IconColor"):
        value = raw.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            _add_error(errors, f"{path}.{key}", "必须为字符串")
            value = ""
        out[key] = value.strip()
    return out


def _parse_int_list(raw, path: str, errors: list[str], *, minimum: int = 1, max_items: int = 32) -> list[int]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        _add_error(errors, path, "必须为整数数组")
        return []
    out: list[int] = []
    for i, value in enumerate(raw):
        if not _is_int(value) or value < minimum:
            _add_error(errors, f"{path}[{i}]", f"必须为 >= {minimum} 的整数")
            continue
        if int(value) not in out:
            out.append(int(value))
    if len(out) > max_items:
        _add_error(errors, path, f"最多 {max_items} 项，当前 {len(out)} 项")
        out = out[:max_items]
    return out


def _parse_match(raw, path: str, errors: list[str]) -> dict:
    out = {
        "modes": list(MODES),
        "vp_min": 0,
        "vp_max": None,
        "weight": 1.0,
        "preferred_for": [],
        "preferred": False,
    }
    if raw is None:
        return out
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return out
    _check_keys(raw, path, _MATCH_KEYS, errors)
    if raw.get("modes") is not None:
        modes = raw["modes"]
        if not isinstance(modes, list) or not modes:
            _add_error(errors, f"{path}.modes", "必须为非空数组，元素为 \"pvp\" / \"colosseum\"")
        else:
            norm_modes: list[str] = []
            for i, mode in enumerate(modes):
                if not isinstance(mode, str) or mode.strip().lower() not in MODES:
                    _add_error(errors, f"{path}.modes[{i}]", "必须为 \"pvp\" 或 \"colosseum\"")
                    continue
                norm = mode.strip().lower()
                if norm not in norm_modes:
                    norm_modes.append(norm)
            if norm_modes:
                out["modes"] = norm_modes
    out["vp_min"] = _int_value(raw, "vp_min", path, errors, 0, minimum=0, maximum=_INT32_MAX)
    if "vp_max" in raw:
        if raw.get("vp_max") is None:
            out["vp_max"] = None
        else:
            out["vp_max"] = _int_value(raw, "vp_max", path, errors, 0, minimum=0, maximum=_INT32_MAX)
    if out["vp_max"] is not None and out["vp_max"] < out["vp_min"]:
        _add_error(errors, f"{path}.vp_max", f"必须 >= vp_min（{out['vp_min']}），当前为 {out['vp_max']}")
    weight = raw.get("weight", 1.0)
    if not _is_number(weight) or float(weight) <= 0:
        _add_error(errors, f"{path}.weight", "必须为 > 0 的数值")
    else:
        out["weight"] = float(weight)
    if raw.get("preferred_for") is not None:
        out["preferred_for"] = _parse_int_list(raw["preferred_for"], f"{path}.preferred_for", errors, minimum=1, max_items=64)
    out["preferred"] = _bool_value(raw, "preferred", path, errors, False)
    return out


def _parse_awake(raw, path: str, errors: list[str]) -> dict:
    out = {
        "is_awake": False,
        "imprint_slot_1_level": 0,
        "imprint_slot_2_level": 0,
        "imprint_slot_3_level": 0,
    }
    if raw is None:
        return out
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return out
    _check_keys(raw, path, _AWAKE_KEYS, errors)
    out["is_awake"] = _bool_value(raw, "is_awake", path, errors, False)
    for slot in (1, 2, 3):
        key = f"imprint_slot_{slot}_level"
        out[key] = _int_value(raw, key, path, errors, 0, minimum=0, maximum=100)
    return out


def _parse_option(raw, path: str, errors: list[str], *, allow_zero: bool = False) -> dict | None:
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象 {\"GroupId\": int, \"Id\": int}")
        return None
    _check_keys(raw, path, _OPTION_KEYS, errors)
    gid = _int_value(raw, "GroupId", path, errors, 0, minimum=0, required=True)
    oid = _int_value(raw, "Id", path, errors, 0, minimum=0, required=True)
    if gid is None or oid is None:
        return None
    if int(gid) == 0 and int(oid) == 0 and allow_zero:
        return {"GroupId": 0, "Id": 0}
    if int(gid) <= 0 or int(oid) <= 0:
        _add_error(errors, path, "GroupId 与 Id 必须为 > 0 的整数" + ("（或同时为 0）" if allow_zero else ""))
        return None
    return {"GroupId": int(gid), "Id": int(oid)}


def _parse_equip(raw, path: str, errors: list[str]) -> dict | None:
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return None
    _check_keys(raw, path, _EQUIP_KEYS, errors)
    equip_id = _int_value(raw, "equip_id", path, errors, 0, minimum=1, maximum=_INT32_MAX, required=True)
    if equip_id is None:
        return None
    level = _int_value(raw, "level", path, errors, 0, minimum=0, maximum=1000)

    ranks = [0, 0, 0]
    if raw.get("ranks") is not None:
        ranks_raw = raw["ranks"]
        if not isinstance(ranks_raw, list) or not (1 <= len(ranks_raw) <= 3):
            _add_error(errors, f"{path}.ranks", "必须为 1~3 个非负整数的数组，如 [2, 1, 0]")
        else:
            padded = [0, 0, 0]
            for i, value in enumerate(ranks_raw):
                if not _is_int(value) or value < 0 or value > 1000:
                    _add_error(errors, f"{path}.ranks[{i}]", "必须为 0~1000 的整数")
                else:
                    padded[i] = int(value)
            ranks = padded

    main_options = None
    if raw.get("main_options") is not None:
        if not isinstance(raw["main_options"], list):
            _add_error(errors, f"{path}.main_options", "必须为对象数组")
        else:
            main_options = []
            for i, opt in enumerate(raw["main_options"]):
                parsed = _parse_option(opt, f"{path}.main_options[{i}]", errors)
                if parsed is not None:
                    main_options.append(parsed)

    sub_options = None
    if raw.get("sub_options") is not None:
        if not isinstance(raw["sub_options"], list):
            _add_error(errors, f"{path}.sub_options", "必须为对象数组")
        elif len(raw["sub_options"]) > 3:
            _add_error(errors, f"{path}.sub_options", "最多 3 个副词条槽位")
        else:
            sub_options = []
            for i, opt in enumerate(raw["sub_options"]):
                parsed = _parse_option(opt, f"{path}.sub_options[{i}]", errors)
                if parsed is not None:
                    sub_options.append(parsed)

    private_option = None
    if raw.get("private_option") is not None:
        private_option = _parse_option(raw["private_option"], f"{path}.private_option", errors, allow_zero=True)

    return {
        "equip_id": int(equip_id),
        "level": int(level),
        "main_options": main_options,
        "sub_options": sub_options,
        "private_option": private_option,
        "ranks": ranks,
    }


def _parse_character(raw, path: str, errors: list[str]) -> dict | None:
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return None
    _check_keys(raw, path, _CHAR_KEYS, errors)
    char_id = _int_value(raw, "char_id", path, errors, 0, minimum=1, maximum=_INT32_MAX, required=True)
    if char_id is None:
        return None
    costume_id = _int_value(raw, "costume_id", path, errors, None, minimum=1, maximum=_INT32_MAX)
    level = _int_value(raw, "level", path, errors, 1, minimum=1, maximum=_INT32_MAX)
    costume_level = _int_value(raw, "costume_level", path, errors, 1, minimum=1, maximum=1000)
    talent_level = _int_value(raw, "talent_level", path, errors, 1, minimum=1, maximum=1000)
    solidarity_reward = _int_value(raw, "solidarity_reward", path, errors, 1, minimum=0, maximum=_INT32_MAX)
    hp = None
    if raw.get("hp") is not None:
        hp = _int_value(raw, "hp", path, errors, None, minimum=1, maximum=_INT32_MAX)
    awake = _parse_awake(raw.get("awake"), f"{path}.awake", errors)
    equips: list[dict] = []
    if raw.get("equips") is not None:
        if not isinstance(raw["equips"], list):
            _add_error(errors, f"{path}.equips", "必须为对象数组")
        elif len(raw["equips"]) > MAX_EQUIPS_PER_CHAR:
            _add_error(errors, f"{path}.equips", f"每个角色最多 {MAX_EQUIPS_PER_CHAR} 件装备")
        else:
            for i, eq_raw in enumerate(raw["equips"]):
                parsed = _parse_equip(eq_raw, f"{path}.equips[{i}]", errors)
                if parsed is not None:
                    equips.append(parsed)
    return {
        "char_id": int(char_id),
        "costume_id": int(costume_id) if costume_id is not None else None,
        "level": int(level),
        "costume_level": int(costume_level),
        "talent_level": int(talent_level),
        "solidarity_reward": int(solidarity_reward),
        "hp": int(hp) if hp is not None else None,
        "awake": awake,
        "equips": equips,
    }


def _parse_lineup(raw, path: str, errors: list[str]) -> dict | None:
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return None
    _check_keys(raw, path, _LINEUP_KEYS, errors)
    weight = raw.get("weight", 1.0)
    if not _is_number(weight) or float(weight) <= 0:
        _add_error(errors, f"{path}.weight", "必须为 > 0 的数值")
        weight = 1.0
    chars_raw = raw.get("characters")
    characters: list[dict] = []
    if not isinstance(chars_raw, list) or not chars_raw:
        _add_error(errors, f"{path}.characters", f"必须为非空数组（1~{MAX_DECK_SIZE} 名角色）")
    elif len(chars_raw) > MAX_DECK_SIZE:
        _add_error(errors, f"{path}.characters", f"最多 {MAX_DECK_SIZE} 名角色，当前 {len(chars_raw)} 名")
    else:
        seen: set[int] = set()
        for i, char_raw in enumerate(chars_raw):
            parsed = _parse_character(char_raw, f"{path}.characters[{i}]", errors)
            if parsed is None:
                continue
            cid = parsed["char_id"]
            if cid in seen:
                _add_error(errors, f"{path}.characters[{i}].char_id", f"同一阵容中角色 {cid} 重复")
            seen.add(cid)
            characters.append(parsed)
    return {"weight": float(weight), "characters": characters}


def _parse_bot(raw, idx: int, errors: list[str], defaults: dict, seen: dict) -> dict | None:
    path = f"bots[{idx}]"
    if not isinstance(raw, dict):
        _add_error(errors, path, "必须为对象")
        return None
    _check_keys(raw, path, _BOT_KEYS, errors)

    bot_id_raw = raw.get("id")
    bot_id = None
    if not isinstance(bot_id_raw, str) or not _BOT_ID_RE.match(bot_id_raw.strip()):
        _add_error(errors, f"{path}.id", "必填；1~64 位，只能包含字母、数字、下划线、点、连字符")
    else:
        bot_id = bot_id_raw.strip()
        if bot_id in seen["ids"]:
            _add_error(errors, f"{path}.id", f"id 重复: {bot_id}")
        else:
            seen["ids"].add(bot_id)
    norm_id = bot_id or f"invalid_bot_{idx}"

    name_raw = raw.get("name")
    if not isinstance(name_raw, str) or not name_raw.strip():
        _add_error(errors, f"{path}.name", "必填非空字符串")
        name = norm_id
    else:
        name = name_raw.strip()
        if len(name) > 64:
            _add_error(errors, f"{path}.name", "最多 64 个字符")

    enabled = _bool_value(raw, "enabled", path, errors, True)
    owner_index = _int_value(
        raw, "owner_index", path, errors, None,
        minimum=BOT_OWNER_INDEX_MIN, maximum=BOT_OWNER_INDEX_MAX, required=True,
    )
    if owner_index is not None:
        if owner_index in seen["owners"]:
            _add_error(errors, f"{path}.owner_index", f"owner_index 重复: {owner_index}")
        else:
            seen["owners"].add(owner_index)

    user_id_raw = raw.get("user_id")
    if user_id_raw is None:
        user_id = f"Bot_{norm_id}"
    elif not isinstance(user_id_raw, str) or not user_id_raw.strip() or len(user_id_raw.strip()) > 64:
        _add_error(errors, f"{path}.user_id", "必须为 1~64 字符的非空字符串")
        user_id = f"Bot_{norm_id}"
    else:
        user_id = user_id_raw.strip()
    if user_id in seen["user_ids"]:
        _add_error(errors, f"{path}.user_id", f"user_id 重复: {user_id}")
    else:
        seen["user_ids"].add(user_id)

    enemy_exp = _int_value(raw, "enemy_exp", path, errors, 1000, minimum=0, maximum=_INT32_MAX)
    vp = _int_value(raw, "vp", path, errors, 1000, minimum=0, maximum=_INT32_MAX)
    rank = _int_value(raw, "rank", path, errors, 1, minimum=1, maximum=_INT32_MAX)
    guild = _parse_guild(raw.get("guild"), f"{path}.guild", errors)
    portrait_costume_id = _int_value(
        raw, "portrait_costume_id", path, errors, DEFAULT_PORTRAIT_COSTUME_ID, minimum=1, maximum=_INT32_MAX
    )
    portrait_design_id = _int_value(
        raw, "portrait_costume_design_id", path, errors, 0, minimum=0, maximum=_INT32_MAX
    )

    top_percent = raw.get("top_percent", 20.0)
    if not _is_number(top_percent) or not (0.0 <= float(top_percent) <= 100.0):
        _add_error(errors, f"{path}.top_percent", "必须为 0~100 的数值（Colosseum 历史展示用百分比）")
        top_percent = 20.0
    bless_id = _parse_int_list(raw.get("bless_id"), f"{path}.bless_id", errors, minimum=1, max_items=16)
    battle_seed = _parse_battle_seed(
        raw.get("battle_seed"), f"{path}.battle_seed", errors, default=defaults["battle_seed"]
    )
    buff_stats = _parse_buff_stats(
        raw.get("buff_stats"), f"{path}.buff_stats", errors, default=defaults["buff_stats"]
    )
    match = _parse_match(raw.get("match"), f"{path}.match", errors)

    lineups_raw = raw.get("lineups")
    lineups: list[dict] = []
    if not isinstance(lineups_raw, list) or not lineups_raw:
        _add_error(errors, f"{path}.lineups", "必填非空数组（至少 1 套阵容）")
    else:
        for i, lineup_raw in enumerate(lineups_raw):
            parsed = _parse_lineup(lineup_raw, f"{path}.lineups[{i}]", errors)
            if parsed is not None:
                lineups.append(parsed)

    return {
        "id": norm_id,
        "name": name,
        "enabled": enabled,
        "owner_index": int(owner_index) if owner_index is not None else 0,
        "user_id": user_id,
        "enemy_exp": int(enemy_exp),
        "vp": int(vp),
        "rank": int(rank),
        "guild": guild,
        "portrait_costume_id": int(portrait_costume_id),
        "portrait_costume_design_id": int(portrait_design_id),
        "top_percent": float(top_percent),
        "bless_id": bless_id,
        "battle_seed": battle_seed,
        "buff_stats": buff_stats,
        "match": match,
        "lineups": lineups,
    }


# ------------------------------------------------------------------ gamedata 一致性校验
def _equip_option_rows(group_id: int) -> tuple[dict, ...]:
    """按 GroupId 取 EquipmentOptionTable 全部行（按 Id 升序）；懒加载一次并缓存。

    返回不可变元组，供确定性默认词条选择与 gamedata 校验复用，避免每次校验重复解析大表。
    """
    global _EQUIP_GROUP_ROWS_CACHE
    gid = int(group_id or 0)
    if gid <= 0:
        return ()
    if _EQUIP_GROUP_ROWS_CACHE is None:
        try:
            mapping = gamedata._load_group_list_map("EquipmentOptionTable.jsonl")
        except Exception:
            mapping = {}
        cache: dict[int, tuple[dict, ...]] = {}
        for key, rows in mapping.items():
            ordered = sorted((dict(r) for r in rows), key=lambda r: int(r.get("Id") or 0))
            cache[int(key)] = tuple(ordered)
        _EQUIP_GROUP_ROWS_CACHE = cache
    return _EQUIP_GROUP_ROWS_CACHE.get(gid, ())


def _first_equip_option(group_id: int) -> dict | None:
    """取该词条组 Id 最小的可用词条：让默认装备快照完全确定，不依赖随机 roll。"""
    gid = int(group_id or 0)
    rows = _equip_option_rows(gid)
    if not rows:
        return None
    oid = int(rows[0].get("Id") or 0)
    if oid <= 0:
        return None
    return {"GroupId": gid, "Id": oid}


def _valid_bless_ids() -> set[int]:
    global _BLESS_IDS_CACHE
    if _BLESS_IDS_CACHE is not None:
        return _BLESS_IDS_CACHE
    out: set[int] = set()
    try:
        path = os.path.join(gamedata.COMMON_TABLE_DIR, "ColosseumBlessTable.jsonl")
        for row in gamedata._load_jsonl(path):
            bid = int(row.get("Id") or 0)
            if bid > 0:
                out.add(bid)
    except Exception:
        out = set()
    _BLESS_IDS_CACHE = out
    return out


def _validate_equip_gamedata(eq: dict, path: str, errors: list[str]) -> None:
    eid = int(eq.get("equip_id") or 0)
    row = gamedata.equip_row(eid)
    if not row:
        _add_error(errors, f"{path}.equip_id", f"装备 {eid} 不存在于 EquipmentTable")
        return
    max_level = int(row.get("MaxLevel") or 0)
    if not (0 <= int(eq.get("level") or 0) <= max_level):
        _add_error(errors, f"{path}.level", f"装备 {eid} 等级必须在 0..{max_level}，当前 {eq.get('level')}")
    main_groups = [int(g or 0) for g in (row.get("MainOptionGroupId") or [])]
    sub_groups = [int(g or 0) for g in (row.get("SubOptionGroupId") or [])]
    priv_groups = [int(g or 0) for g in (row.get("PrivateUniqueOptionGroupId") or [])]

    provided_main = eq.get("main_options")
    if provided_main is None:
        for g in main_groups:
            if not _equip_option_rows(g):
                _add_error(errors, f"{path}.equip_id", f"装备 {eid} 的主词条组 {g} 在 EquipmentOptionTable 中无可用词条")
    else:
        if len(provided_main) != len(main_groups):
            _add_error(
                errors, f"{path}.main_options",
                f"装备 {eid} 需要 {len(main_groups)} 个主词条（与 MainOptionGroupId 对齐），当前 {len(provided_main)} 个",
            )
        for i, opt in enumerate(provided_main):
            if i < len(main_groups) and opt["GroupId"] != main_groups[i]:
                _add_error(
                    errors, f"{path}.main_options[{i}].GroupId",
                    f"应为 {main_groups[i]}（EquipmentTable.MainOptionGroupId[{i}]）",
                )
            if not gamedata.equip_option_valid(opt["GroupId"], opt["Id"]):
                _add_error(
                    errors, f"{path}.main_options[{i}]",
                    f"词条 ({opt['GroupId']}, {opt['Id']}) 不在 EquipmentOptionTable 中",
                )

    ranks = eq.get("ranks") or [0, 0, 0]
    provided_sub = eq.get("sub_options")
    if provided_sub is not None:
        if len(provided_sub) > len(sub_groups):
            _add_error(errors, f"{path}.sub_options", f"装备 {eid} 最多 {len(sub_groups)} 个副词条槽位")
        for i, opt in enumerate(provided_sub):
            if opt["GroupId"] not in sub_groups:
                _add_error(
                    errors, f"{path}.sub_options[{i}].GroupId",
                    f"必须属于装备 {eid} 的 SubOptionGroupId 之一: {sub_groups}",
                )
            elif not gamedata.equip_option_valid(opt["GroupId"], opt["Id"]):
                _add_error(
                    errors, f"{path}.sub_options[{i}]",
                    f"词条 ({opt['GroupId']}, {opt['Id']}) 不在 EquipmentOptionTable 中",
                )
    else:
        unlocked = sum(1 for r in ranks[:3] if int(r) > 0)
        if unlocked > len(sub_groups):
            _add_error(
                errors, f"{path}.ranks",
                f"装备 {eid} 只有 {len(sub_groups)} 个副词条槽位，但 ranks 解锁了 {unlocked} 个",
            )
        for i in range(min(unlocked, len(sub_groups))):
            if not _equip_option_rows(sub_groups[i]):
                _add_error(
                    errors, f"{path}.equip_id",
                    f"装备 {eid} 的副词条组 {sub_groups[i]} 在 EquipmentOptionTable 中无可用词条",
                )

    provided_priv = eq.get("private_option")
    if provided_priv is not None:
        pg = int(provided_priv.get("GroupId") or 0)
        po = int(provided_priv.get("Id") or 0)
        if pg == 0 and po == 0:
            pass
        elif not priv_groups:
            _add_error(
                errors, f"{path}.private_option",
                f"装备 {eid} 没有专属词条组（PrivateUniqueOptionGroupId 为空），只能省略或写 0/0",
            )
        elif pg not in priv_groups:
            _add_error(
                errors, f"{path}.private_option.GroupId",
                f"必须属于装备 {eid} 的 PrivateUniqueOptionGroupId 之一: {priv_groups}",
            )
        elif not gamedata.equip_option_valid(pg, po):
            _add_error(
                errors, f"{path}.private_option",
                f"词条 ({pg}, {po}) 不在 EquipmentOptionTable 中",
            )
    elif priv_groups and not _equip_option_rows(priv_groups[0]):
        _add_error(
            errors, f"{path}.equip_id",
            f"装备 {eid} 的专属词条组 {priv_groups[0]} 在 EquipmentOptionTable 中无可用词条",
        )


def _validate_bot_gamedata(bot: dict, path: str, errors: list[str]) -> None:
    guild = bot.get("guild") or {}
    if int(guild.get("Id") or 0) != 0:
        _add_error(
            errors, f"{path}.guild.Id",
            "脚本对手不属于真实公会，guild.Id 必须为 0（Name/Icon/IconColor/Grade 可自由展示）",
        )
    portrait_id = int(bot.get("portrait_costume_id") or 0)
    portrait_row = gamedata.costume_row(portrait_id)
    if not portrait_row:
        _add_error(errors, f"{path}.portrait_costume_id", f"头像服装 {portrait_id} 不存在于 CostumeTable")
    elif int(portrait_row.get("MaxLevel") or 0) <= 0:
        _add_error(errors, f"{path}.portrait_costume_id", f"头像服装 {portrait_id} 不是可战斗服装（MaxLevel=0）")
    design_id = int(bot.get("portrait_costume_design_id") or 0)
    if design_id > 0:
        skin = gamedata.prestige_skin_row(design_id)
        if not skin:
            _add_error(
                errors, f"{path}.portrait_costume_design_id",
                f"至臻皮肤设计 {design_id} 不存在于 PrestigeSkinTable",
            )
        elif int(skin.get("CostumeId") or 0) != portrait_id:
            _add_error(
                errors, f"{path}.portrait_costume_design_id",
                f"至臻皮肤设计 {design_id} 属于服装 {skin.get('CostumeId')}，与头像服装 {portrait_id} 不匹配",
            )

    bless_ids = list(bot.get("bless_id") or [])
    if bless_ids:
        valid_bless = _valid_bless_ids()
        if not valid_bless:
            _add_error(errors, f"{path}.bless_id", "无法读取 ColosseumBlessTable，不能校验祝福 ID")
        else:
            for i, bid in enumerate(bless_ids):
                if int(bid) not in valid_bless:
                    _add_error(errors, f"{path}.bless_id[{i}]", f"Colosseum 祝福 {bid} 不存在于 ColosseumBlessTable")

    for li, lineup in enumerate(bot.get("lineups") or []):
        for ci, ch in enumerate(lineup.get("characters") or []):
            cpath = f"{path}.lineups[{li}].characters[{ci}]"
            cid = int(ch.get("char_id") or 0)
            crow = gamedata.char_row(cid)
            if not crow:
                _add_error(errors, f"{cpath}.char_id", f"角色 {cid} 不存在于 CharTable")
                continue
            if gamedata.is_temp_char(cid):
                _add_error(errors, f"{cpath}.char_id", f"角色 {cid} 是剧情临时角色（Type=1），不能作为脚本对手")
            uid = int(gamedata.unique_char_id(cid) or 0)
            coid = ch.get("costume_id")
            if coid is None:
                coid = int(crow.get("DefaultCostumeId") or 0)
                ch["costume_id"] = coid
                if coid <= 0:
                    _add_error(errors, f"{cpath}.costume_id", f"角色 {cid} 没有默认服装，请显式指定 costume_id")
            co_row = None
            if int(coid or 0) > 0:
                co_row = gamedata.costume_row(int(coid))
                if not co_row:
                    _add_error(errors, f"{cpath}.costume_id", f"服装 {coid} 不存在于 CostumeTable")
                else:
                    if int(co_row.get("MaxLevel") or 0) <= 0:
                        _add_error(errors, f"{cpath}.costume_id", f"服装 {coid} 不是可战斗服装（MaxLevel=0）")
                    if int(co_row.get("UseUniqueCharId") or 0) != uid:
                        _add_error(
                            errors, f"{cpath}.costume_id",
                            f"服装 {coid} 属于 UniqueCharId={co_row.get('UseUniqueCharId')}，与角色 {cid}（UniqueCharId={uid}）不匹配",
                        )
            max_lv = gamedata.max_level_for_char(cid)
            if not (1 <= int(ch.get("level") or 1) <= max_lv):
                _add_error(errors, f"{cpath}.level", f"角色 {cid} 等级必须在 1..{max_lv}，当前 {ch.get('level')}")
            if co_row is not None:
                max_co_lv = int(co_row.get("MaxLevel") or 0)
                if not (1 <= int(ch.get("costume_level") or 1) <= max_co_lv):
                    _add_error(
                        errors, f"{cpath}.costume_level",
                        f"服装 {coid} 等级必须在 1..{max_co_lv}，当前 {ch.get('costume_level')}",
                    )
            max_talent = gamedata.char_max_talent_level(cid)
            if not (1 <= int(ch.get("talent_level") or 1) <= max_talent):
                _add_error(
                    errors, f"{cpath}.talent_level",
                    f"角色 {cid} 才能等级必须在 1..{max_talent}，当前 {ch.get('talent_level')}",
                )
            awake = ch.get("awake") or {}
            awake_levels = [int(awake.get(f"imprint_slot_{s}_level") or 0) for s in (1, 2, 3)]
            if awake.get("is_awake") or any(level > 0 for level in awake_levels):
                awake_row = gamedata.char_awake_row(uid) if uid > 0 else None
                if not awake_row:
                    _add_error(
                        errors, f"{cpath}.awake",
                        f"角色 {cid}（UniqueCharId={uid}）在 CharAwakeTable 中无觉醒数据",
                    )
                else:
                    max_levels = gamedata.char_imprint_max_levels(uid)
                    for slot, level in enumerate(awake_levels, start=1):
                        if level > int(max_levels[slot - 1] or 0):
                            _add_error(
                                errors, f"{cpath}.awake.imprint_slot_{slot}_level",
                                f"刻印槽 {slot} 最大等级为 {max_levels[slot - 1]}，当前 {level}",
                            )
            for ei, eq in enumerate(ch.get("equips") or []):
                _validate_equip_gamedata(eq, f"{cpath}.equips[{ei}]", errors)


# ------------------------------------------------------------------ 配置校验入口
def validate_config(raw, *, check_gamedata: bool = True) -> tuple[list[str], dict | None]:
    """校验并归一化配置。

    返回 ``(errors, normalized)``：
    - ``errors`` 为空时 ``normalized`` 为可直接用于选择/构建的规范配置；
    - 任一错误时 ``normalized`` 为 ``None``，调用方应拒绝（CLI）或回退安全默认（服务端）。
    本函数不抛异常；任何内部异常都会转成错误信息返回。
    """
    errors: list[str] = []
    try:
        if not isinstance(raw, dict):
            return ["$: 配置根节点必须为对象"], None
        _check_keys(raw, "$", _ROOT_KEYS, errors)
        sv = raw.get("schema_version")
        if not _is_int(sv):
            _add_error(errors, "$.schema_version", f"必填整数（当前仅支持 {SCHEMA_VERSION}）")
        elif int(sv) != SCHEMA_VERSION:
            _add_error(errors, "$.schema_version", f"不支持的版本 {sv}（当前仅支持 {SCHEMA_VERSION}）")
        enabled = _bool_value(raw, "enabled", "$", errors, True)
        defaults = _parse_defaults(raw.get("defaults"), errors)
        matchmaking = _parse_matchmaking(raw.get("matchmaking"), errors)

        bots: list[dict] = []
        seen = {"ids": set(), "owners": set(), "user_ids": set()}
        bots_raw = raw.get("bots")
        if not isinstance(bots_raw, list) or not bots_raw:
            _add_error(errors, "$.bots", "必填非空数组（至少 1 个对手）")
        elif len(bots_raw) > MAX_BOTS:
            _add_error(errors, "$.bots", f"最多 {MAX_BOTS} 个对手，当前 {len(bots_raw)} 个")
        else:
            for idx, bot_raw in enumerate(bots_raw):
                bot = _parse_bot(bot_raw, idx, errors, defaults, seen)
                if bot is not None:
                    bots.append(bot)

        if check_gamedata and not errors:
            for idx, bot in enumerate(bots):
                _validate_bot_gamedata(bot, f"bots[{idx}]", errors)

        if errors:
            return errors, None
        return [], {
            "schema_version": SCHEMA_VERSION,
            "enabled": bool(enabled),
            "defaults": defaults,
            "matchmaking": matchmaking,
            "bots": bots,
        }
    except Exception as exc:  # 校验器自身绝不向接口抛异常
        errors.append(f"$: 校验内部错误: {type(exc).__name__}: {exc}")
        return errors, None


def validate_config_file(path=None, *, check_gamedata: bool = True) -> tuple[list[str], dict | None]:
    """读取指定（或环境变量/默认）配置并校验；文件错误也会作为错误字符串返回。"""
    target = config_path(path)
    try:
        with open(target, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return [f"配置文件不存在: {target}"], None
    except json.JSONDecodeError as exc:
        return [f"JSON 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}"], None
    except UnicodeDecodeError as exc:
        return [f"配置文件编码错误（需为 UTF-8）: {exc}"], None
    except OSError as exc:
        return [f"读取配置文件失败: {exc}"], None
    except Exception as exc:
        return [f"读取配置文件失败: {type(exc).__name__}: {exc}"], None
    return validate_config(raw, check_gamedata=check_gamedata)


# ------------------------------------------------------------------ 内置安全默认（文件缺失/损坏时的最后防线）
_SAFE_FALLBACK_RAW: dict = {
    "schema_version": SCHEMA_VERSION,
    "_comment": "内置安全默认：不依赖 server/config/pvp_bots.json 内容，仅依赖 gamedata 中的初始 5 人。",
    "enabled": True,
    "defaults": copy.deepcopy(_DEFAULT_DEFAULTS),
    "matchmaking": copy.deepcopy(_DEFAULT_MATCHMAKING),
    "bots": [
        {
            "id": "fallback_rookie",
            "name": "训练用脚本对手",
            "owner_index": 99000001,
            "user_id": "Bot_FallbackRookie",
            "enemy_exp": 300,
            "vp": 1000,
            "rank": 10,
            "guild": {"Id": 0, "Name": "AI Guild", "Icon": 1, "IconColor": "#FFFFFF", "Grade": 1},
            "portrait_costume_id": DEFAULT_PORTRAIT_COSTUME_ID,
            "portrait_costume_design_id": 0,
            "top_percent": 50.0,
            "bless_id": [],
            "match": {
                "modes": ["pvp", "colosseum"],
                "vp_min": 0,
                "vp_max": None,
                "weight": 1.0,
                "preferred_for": [],
            },
            "lineups": [
                {
                    "weight": 1,
                    "characters": [
                        {"char_id": 6470, "costume_id": 64701, "level": 5},
                        {"char_id": 6480, "costume_id": 64801, "level": 5},
                        {"char_id": 6490, "costume_id": 64901, "level": 5},
                        {"char_id": 6500, "costume_id": 65001, "level": 5},
                        {"char_id": 6010, "costume_id": 60101, "level": 5},
                    ],
                }
            ],
        }
    ],
}


def _safe_default_config(errors: tuple[str, ...] | list[str] = (), *, path: str = "") -> LoadedConfig:
    """构造内置安全默认 LoadedConfig（``source="fallback"``）。"""
    global _SAFE_CFG_CACHE
    if _SAFE_CFG_CACHE is None:
        errs, normalized = validate_config(copy.deepcopy(_SAFE_FALLBACK_RAW), check_gamedata=False)
        if errs or normalized is None:
            raise RuntimeError("内置 pvp_bots 安全默认校验失败: " + "; ".join(errs))
        _SAFE_CFG_CACHE = LoadedConfig(
            bots=tuple(normalized["bots"]),
            defaults=normalized["defaults"],
            matchmaking=normalized["matchmaking"],
            enabled=normalized["enabled"],
            schema_version=normalized["schema_version"],
            path="<builtin>",
            source="builtin",
            errors=(),
        )
    base = _SAFE_CFG_CACHE
    return LoadedConfig(
        bots=base.bots,
        defaults=base.defaults,
        matchmaking=base.matchmaking,
        enabled=base.enabled,
        schema_version=base.schema_version,
        path=path or "<builtin>",
        source="fallback",
        errors=tuple(errors),
    )


# ------------------------------------------------------------------ 配置路径 / 加载 / 热加载
def config_path(explicit=None) -> str:
    """配置路径解析顺序：显式参数 → 环境变量 BD2_PVP_BOTS_CONFIG → server/config/pvp_bots.json。"""
    if explicit is not None and str(explicit).strip():
        return os.path.abspath(os.path.expanduser(os.fspath(explicit)))
    env = os.environ.get(ENV_CONFIG_PATH, "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.abspath(DEFAULT_CONFIG_PATH)


def _empty_fallback(errors: list[str], target: str) -> LoadedConfig:
    """极端兜底：连内置默认也无法构造时返回空对手集合（调用方回退 legacy 镜像），保证不抛异常。"""
    return LoadedConfig(
        bots=(),
        defaults=copy.deepcopy(_DEFAULT_DEFAULTS),
        matchmaking=copy.deepcopy(_DEFAULT_MATCHMAKING),
        enabled=True,
        schema_version=SCHEMA_VERSION,
        path=target,
        source="fallback",
        errors=tuple(errors),
    )


def load_config(path=None, *, force: bool = False, check_gamedata: bool = True, log: bool = True) -> LoadedConfig:
    """加载脚本对手配置（带热加载缓存）。

    - 每次调用都会 stat 目标文件；路径 / mtime_ns / 大小 / 校验模式未变时直接返回缓存。
      因此用户编辑并保存 JSON 后，下一次 PvP 匹配请求即自动生效，无需重启服务端。
    - 文件缺失、JSON 非法、结构/gamedata 校验失败、读取异常 → 打印清晰 ``[pvp_bots]`` 日志并回退
      内置安全默认，不向调用方抛异常。
    - ``force=True`` 可跳过缓存强制重读（等价于 ``reload_config``）。
    """
    target = config_path(path)
    try:
        st = os.stat(target)
        signature = (target, int(st.st_mtime_ns), int(st.st_size), bool(check_gamedata))
    except OSError:
        st = None
        signature = (target, None, None, bool(check_gamedata))

    with _CACHE_LOCK:
        if not force and _CACHE["key"] == signature and _CACHE["config"] is not None:
            return _CACHE["config"]

        errors: list[str] = []
        raw = None
        if st is None:
            errors.append(f"配置文件不存在: {target}")
        else:
            try:
                with open(target, "r", encoding="utf-8-sig") as fh:
                    raw = json.load(fh)
            except json.JSONDecodeError as exc:
                errors.append(f"JSON 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}")
            except UnicodeDecodeError as exc:
                errors.append(f"配置文件编码错误（需为 UTF-8）: {exc}")
            except OSError as exc:
                errors.append(f"读取配置文件失败: {exc}")
            except Exception as exc:
                errors.append(f"读取配置文件失败: {type(exc).__name__}: {exc}")

        config: LoadedConfig | None = None
        if not errors:
            v_errors, normalized = validate_config(raw, check_gamedata=check_gamedata)
            if v_errors:
                errors.extend(v_errors)
            elif normalized is not None:
                config = LoadedConfig(
                    bots=tuple(normalized["bots"]),
                    defaults=normalized["defaults"],
                    matchmaking=normalized["matchmaking"],
                    enabled=normalized["enabled"],
                    schema_version=normalized["schema_version"],
                    path=target,
                    source="file",
                    errors=(),
                )

        if config is None:
            try:
                config = _safe_default_config(errors, path=target)
            except Exception as exc:
                errors.append(f"内置安全默认不可用: {type(exc).__name__}: {exc}")
                config = _empty_fallback(errors, target)
            if log:
                _log(
                    f"配置不可用，已回退内置安全默认（{len(config.bots)} 个对手）: {target}"
                )
                for msg in errors[:20]:
                    _log(f"  - {msg}")
                if len(errors) > 20:
                    _log(f"  - ... 其余 {len(errors) - 20} 条问题已省略")
        elif log:
            _log(f"已加载 {len(config.bots)} 个脚本对手: {target}")

        _CACHE["key"] = signature
        _CACHE["config"] = config
        return config


def reload_config(path=None, *, check_gamedata: bool = True, log: bool = True) -> LoadedConfig:
    """清空当前缓存并强制重读配置文件。"""
    return load_config(path, force=True, check_gamedata=check_gamedata, log=log)


# ------------------------------------------------------------------ 匹配来源与选择
def matchmaking_source(mode: str, config: LoadedConfig | None = None) -> str:
    """返回该模式的对手来源策略；``enabled=false`` 时等价于 ``players_only``。"""
    mode_norm = _normalize_mode(mode)
    cfg = config if config is not None else load_config()
    if not cfg.enabled:
        return "players_only"
    entry = (cfg.matchmaking or {}).get(mode_norm) or {}
    return str(entry.get("source") or "auto")


def eligible_bots(mode: str, caller_vp: int, *, caller_owner_index: int = 0,
                  config: LoadedConfig | None = None) -> list[dict]:
    """返回当前调用者可见的候选对手（已应用模式、分数段、权重/启用与首选规则）。

    规则顺序:
    1. 过滤 ``enabled``、权重 > 0、``match.modes`` 包含当前模式；
    2. 按 ``caller_vp`` 落在 ``[match.vp_min, match.vp_max]`` 过滤；若分数段过滤后为空，
       回退到所有模式可用对手（避免自定义分数段留空导致无对手可选；文档已说明）；
    3. 若候选中存在"指定首选"（``preferred: true`` 或 ``caller_owner_index`` 在
       ``preferred_for`` 中），只在首选集合内选择；否则使用全部候选；
    4. 返回深拷贝列表，按配置顺序排列（轮换模式依赖此顺序）。
    """
    mode_norm = _normalize_mode(mode)
    cfg = config if config is not None else load_config()
    if not cfg.enabled:
        return []
    vp = max(0, int(caller_vp or 0))
    owner = int(caller_owner_index or 0)

    usable: list[dict] = []
    for bot in cfg.bots:
        match = bot.get("match") or {}
        weight = float(match.get("weight") or 0.0)
        if not bot.get("enabled") or weight <= 0.0:
            continue
        if mode_norm not in (match.get("modes") or []):
            continue
        usable.append(bot)
    if not usable:
        return []

    in_bracket: list[dict] = []
    for bot in usable:
        match = bot.get("match") or {}
        vp_min = int(match.get("vp_min") or 0)
        vp_max = match.get("vp_max")
        if vp >= vp_min and (vp_max is None or vp <= int(vp_max)):
            in_bracket.append(bot)
    pool = in_bracket or usable

    preferred: list[dict] = []
    for bot in pool:
        match = bot.get("match") or {}
        if match.get("preferred") or owner in (match.get("preferred_for") or []):
            preferred.append(bot)
    return copy.deepcopy(preferred or pool)


def select_opponent(mode: str, caller_vp: int, *, caller_owner_index: int = 0,
                    rng=None, seed=None, rotation_index: int = 0,
                    config: LoadedConfig | None = None) -> dict | None:
    """按配置选择一名脚本对手；无可用对手时返回 ``None``。

    - 加权模式（默认）: 使用 ``rng``（可传 ``random.Random``）/ ``seed``；两者都未提供时用模块级
      ``random``。同一 seed 与同一配置/调用者状态得到确定结果。
    - 轮换模式: 忽略随机数，按 ``rotation_index % len(pool)`` 取候选；调用方通常传入
      已结算对局数（``win_count + lose_count``），实现跨重启的确定性轮换。
    - 首选规则、分数段与模式过滤由 ``eligible_bots`` 完成；返回值是深拷贝。
    """
    mode_norm = _normalize_mode(mode)
    cfg = config if config is not None else load_config()
    if not cfg.enabled:
        return None
    pool = eligible_bots(mode_norm, caller_vp, caller_owner_index=caller_owner_index, config=cfg)
    if not pool:
        return None
    strategy = str((cfg.defaults or {}).get("rotation") or "weighted")
    if strategy == "round_robin":
        index = int(rotation_index or 0) % len(pool)
        return copy.deepcopy(pool[index])
    r = _resolve_rng(rng, seed)
    weights = [float((bot.get("match") or {}).get("weight") or 0.0) for bot in pool]
    try:
        picked = r.choices(pool, weights=weights, k=1)[0]
    except Exception:
        # 极端情况下（注入对象不支持 choices）退回按权重累加，仍保持确定性顺序。
        total = sum(weights)
        roll = (r.random() if hasattr(r, "random") else 0.5) * total
        acc = 0.0
        picked = pool[-1]
        for bot, w in zip(pool, weights):
            acc += w
            if roll <= acc:
                picked = bot
                break
    return copy.deepcopy(picked)


def bot_by_id(bot_id: str, *, config: LoadedConfig | None = None) -> dict | None:
    """按 id 读取已归一化的对手配置（调试 / CLI 用）；不存在返回 ``None``。"""
    cfg = config if config is not None else load_config()
    return cfg.bot_by_id(bot_id)


def bot_owner_index(bot: dict) -> int:
    """读取对手 owner_index；越界（非 99000000-99999999）返回 0，供调用方防御。"""
    owner = int((bot or {}).get("owner_index") or 0)
    return owner if BOT_OWNER_INDEX_MIN <= owner <= BOT_OWNER_INDEX_MAX else 0


# ------------------------------------------------------------------ 快照构建
def _default_char_hp(char_id: int, level: int) -> int:
    """按 gamedata 公式计算基础 HP：HealthValue * (1 + CharLevelTable[level].Health)。

    与初始角色真实 HP 对齐（例如卡森 6470 Lv1 = 220 * 1.2 = 264）；不含装备/图鉴/觉醒加成。
    用户可通过 ``hp`` 字段显式覆盖。
    """
    crow = gamedata.char_row(int(char_id)) or {}
    raw_base = float(crow.get("HealthValue") or 100.0)
    growth_id = int(crow.get("CharGrowthId") or 0)
    lv_row = gamedata.char_level_row(growth_id, int(level)) if growth_id > 0 else None
    growth = float((lv_row or {}).get("Health") or 0.0)
    return max(1, int(round(raw_base * (1.0 + growth))))


def _pick_lineup(bot: dict, rng) -> dict:
    lineups = list(bot.get("lineups") or [])
    if not lineups:
        raise ValueError(f"脚本对手 {bot.get('id')!r} 没有可用阵容")
    if len(lineups) == 1:
        return lineups[0]
    weights = [float((lineup or {}).get("weight") or 1.0) for lineup in lineups]
    return rng.choices(lineups, weights=weights, k=1)[0]


def _build_equip(cfg: dict, inven_index: int, char_inven: int) -> dict:
    """把已校验的装备配置展开为 EquipDBInfo（BaseInfo 字段对齐 EquipBaseInfo 协议）。"""
    eid = int(cfg.get("equip_id") or 0)
    row = gamedata.equip_row(eid) or {}
    main_groups = [int(g or 0) for g in (row.get("MainOptionGroupId") or [])]
    provided_main = cfg.get("main_options")
    if provided_main is not None:
        mains = [{"GroupId": int(o["GroupId"]), "Id": int(o["Id"])} for o in provided_main]
    else:
        mains = [m for m in (_first_equip_option(g) for g in main_groups) if m]

    sub_groups = [int(g or 0) for g in (row.get("SubOptionGroupId") or [])]
    ranks = [int(x) for x in (cfg.get("ranks") or [0, 0, 0])]
    provided_sub = cfg.get("sub_options")
    if provided_sub is not None:
        subs = [{"GroupId": int(o["GroupId"]), "Id": int(o["Id"])} for o in provided_sub]
    else:
        unlocked = sum(1 for r in ranks[:3] if r > 0)
        subs = [s for s in (_first_equip_option(sub_groups[i]) for i in range(min(unlocked, len(sub_groups)))) if s]
    norm_ranks = gamedata.normalize_equip_ranks(ranks, int(row.get("RankGroupId") or 0), sub_opt_count=len(subs))

    provided_priv = cfg.get("private_option")
    if provided_priv is not None:
        priv = {"GroupId": int(provided_priv.get("GroupId") or 0), "Id": int(provided_priv.get("Id") or 0)}
    else:
        priv_groups = [int(g or 0) for g in (row.get("PrivateUniqueOptionGroupId") or [])]
        priv = _first_equip_option(priv_groups[0]) if priv_groups else None
        if priv is None:
            priv = {"GroupId": 0, "Id": 0}

    return {
        "InvenIndex": int(inven_index),
        "UseChar": int(char_inven),
        "KeepFlag": 0,
        "LockFlag": 0,
        "BaseInfo": {
            "Id": eid,
            "Level": int(cfg.get("level") or 0),
            "MainOption": mains,
            "SubOption": subs,
            "PrivateOption": priv,
            "Rank": list(norm_ranks),
        },
    }


def _build_roster(bot: dict, lineup: dict) -> dict:
    """根据对手配置和选定阵容构造 Char/Costume/Equip/Awake 与两套 DeckInfo。"""
    owner = int(bot.get("owner_index") or 0)
    base = owner * 100
    chars: list[dict] = []
    costumes: list[dict] = []
    equips: list[dict] = []
    awakes: list[dict] = []
    deck_pvp: list[dict] = []
    deck_colosseum: list[dict] = []
    equip_ordinal = 0

    for slot, ch_cfg in enumerate(lineup.get("characters") or []):
        cid = int(ch_cfg.get("char_id") or 0)
        crow = gamedata.char_row(cid) or {}
        coid = ch_cfg.get("costume_id")
        if coid is None:
            coid = int(crow.get("DefaultCostumeId") or 0)
        coid = int(coid or 0)
        if cid <= 0 or coid <= 0:
            raise ValueError(f"脚本对手 {bot.get('id')!r} 的第 {slot + 1} 名角色缺少有效 char_id / costume_id")
        level = int(ch_cfg.get("level") or 1)
        char_inven = base + 1 + slot
        costume_inven = base + 11 + slot
        hp = ch_cfg.get("hp")
        if hp is None:
            hp = _default_char_hp(cid, level)

        chars.append({
            "InvenIndex": char_inven,
            "Id": cid,
            "Hp": int(hp),
            "Level": level,
            "UseCostume": costume_inven,
            "TalentLevel": int(ch_cfg.get("talent_level") or 1),
            "SolidarityReward": int(ch_cfg.get("solidarity_reward") if ch_cfg.get("solidarity_reward") is not None else 1),
            "ConnectPotentialCostume": coid,
            "ExpiryTime": 0,
        })
        costumes.append({
            "InvenIndex": costume_inven,
            "Id": coid,
            "Level": int(ch_cfg.get("costume_level") or 1),
            "UseChar": char_inven,
        })

        for eq_cfg in (ch_cfg.get("equips") or []):
            equip_inven = base + 21 + equip_ordinal
            equip_ordinal += 1
            if equip_inven >= base + 100:
                raise ValueError(f"脚本对手 {bot.get('id')!r} 的装备槽位超出合成区间")
            equips.append(_build_equip(eq_cfg, equip_inven, char_inven))

        awake = ch_cfg.get("awake") or {}
        awake_levels = [int(awake.get(f"imprint_slot_{s}_level") or 0) for s in (1, 2, 3)]
        if awake.get("is_awake") or any(level > 0 for level in awake_levels):
            uid = int(gamedata.unique_char_id(cid) or 0) or cid
            awakes.append({
                "UniqueCharId": uid,
                "ImprintSlot1Level": awake_levels[0],
                "ImprintSlot2Level": awake_levels[1],
                "ImprintSlot3Level": awake_levels[2],
                "IsAwake": bool(awake.get("is_awake")),
                "OwnerIndex": owner,
            })

        deck_pvp.append({
            "CharInvenIndex": char_inven,
            "Position": slot,
            "Sequence": slot,
            "CostumeInvenIndex": costume_inven,
            "CostumeSeq": [],
            "PrioritySkill": [],
        })
        deck_colosseum.append({
            "CharInvenIndex": char_inven,
            "Position": slot,
            "Sequence": slot,
            "CostumeInvenIndex": costume_inven,
        })

    awakes.sort(key=lambda item: int(item.get("UniqueCharId") or 0))
    return {
        "chars": chars,
        "costumes": costumes,
        "equips": equips,
        "awakes": awakes,
        "deck_pvp": deck_pvp,
        "deck_colosseum": deck_colosseum,
    }


def _roll_battle_seed(spec: dict, rng) -> int:
    seed_spec = spec or _DEFAULT_BATTLE_SEED
    if str(seed_spec.get("strategy") or "random") == "fixed":
        return int(seed_spec.get("value") or 123456)
    lo = int(seed_spec.get("min") or 10000)
    hi = int(seed_spec.get("max") or 999999)
    if hi < lo:
        lo, hi = hi, lo
    return int(rng.randint(lo, hi))


def build_enemy(mode: str, bot: dict, *, caller_buff_stats=None, rng=None, seed=None) -> dict:
    """把已选中的脚本对手展开为匹配/战斗快照（PvP 或 Colosseum）。

    返回 dict 包含对应协议中的全部 Enemy* 字段，另带内部标记 ``BotId`` / ``is_ai``
    （PvpBattleMatchingResponse 不会下发它们；Colosseum 的协议编码会自动忽略未知字段）。
    Colosseum 协议没有 EnemyEquipInfo / EnemyRank，但内部快照仍保留这两个键：
    - ``EnemyEquipInfo`` 供 ``colosseum_battle_end`` 写入回放；
    - ``EnemyRank`` 供历史展示使用（协议编码忽略）。
    """
    mode_norm = _normalize_mode(mode)
    if not isinstance(bot, dict) or not bot.get("lineups"):
        raise ValueError("build_enemy 需要已校验的对手配置（由 select_opponent 返回）")
    r = _resolve_rng(rng, seed)
    lineup = _pick_lineup(bot, r)
    roster = _build_roster(bot, lineup)

    if bot.get("buff_stats") == "caller":
        buffs = [copy.deepcopy(x) for x in (caller_buff_stats or [])]
    else:
        buffs = [copy.deepcopy(x) for x in (bot.get("buff_stats") or [])]
    battle_seed = _roll_battle_seed(bot.get("battle_seed") or {}, r)
    owner = int(bot.get("owner_index") or 0)

    common = {
        "EnemyOwnerIndex": owner,
        "EnemyUserId": str(bot.get("user_id") or f"Bot_{bot.get('id')}"),
        "EnemyExp": int(bot.get("enemy_exp") or 0),
        "EnemyVp": int(bot.get("vp") or 0),
        "EnemyGuildBaseInfo": copy.deepcopy(bot.get("guild") or dict(_DEFAULT_GUILD)),
        "EnemyPortraitCostumeId": int(bot.get("portrait_costume_id") or DEFAULT_PORTRAIT_COSTUME_ID),
        "EnemyPortraitCostumeDesignId": int(bot.get("portrait_costume_design_id") or 0),
        "BattleRandomSeed": battle_seed,
        "EnemyBuffStatInfo": buffs,
        "BotId": str(bot.get("id") or ""),
        "is_ai": True,
    }

    if mode_norm == "pvp":
        return {
            **common,
            "EnemyRank": int(bot.get("rank") or 1),
            "EnemyDeckInfo": roster["deck_pvp"],
            "EnemyCharInfo": roster["chars"],
            "EnemyCostumeInfo": roster["costumes"],
            "EnemyEquipInfo": roster["equips"],
            "EnemyAwakeInfo": roster["awakes"],
        }

    return {
        **common,
        "EnemyRank": int(bot.get("rank") or 1),
        "EnemyDeckInfo": roster["deck_colosseum"],
        "EnemyCharInfo": roster["chars"],
        "EnemyCostumeInfo": roster["costumes"],
        "EnemyEquipInfo": roster["equips"],
        "EnemyAwakeInfo": roster["awakes"],
        "EnemyBlessId": [int(x) for x in (bot.get("bless_id") or [])],
        "EnemyTopPercent": float(bot.get("top_percent", 20.0)),
    }


def build_pvp_enemy(bot: dict, *, caller_buff_stats=None, rng=None, seed=None) -> dict:
    """PvP 快照便捷入口（等价于 ``build_enemy("pvp", ...)``）。"""
    return build_enemy("pvp", bot, caller_buff_stats=caller_buff_stats, rng=rng, seed=seed)


def build_colosseum_enemy(bot: dict, *, caller_buff_stats=None, rng=None, seed=None) -> dict:
    """Colosseum 快照便捷入口（等价于 ``build_enemy("colosseum", ...)``）。"""
    return build_enemy("colosseum", bot, caller_buff_stats=caller_buff_stats, rng=rng, seed=seed)

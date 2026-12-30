# -*- coding: utf-8 -*-
"""PvP / Colosseum 脚本对手配置只读 CLI（不启动服务、不读写数据库/真实存档）。

用法（在项目根目录或任意目录执行均可）:
    python server/tools/pvp_bots_cli.py validate [--config PATH] [--json]
    python server/tools/pvp_bots_cli.py list [--mode pvp|colosseum] [--config PATH] [--json]
    python server/tools/pvp_bots_cli.py match --mode pvp --vp 1650 [--owner-index N] [--seed N]
                                             [--rotation-index N] [--config PATH] [--json]

退出码:
    0  成功（list / match 成功；validate 配置有效）
    1  validate 发现配置错误；match 在当前配置/分数段下选不到对手；参数/IO 异常
    2  命令行参数错误（argparse 约定）

行为约定:
- ``validate`` 是严格校验：文件缺失、JSON 非法、字段/gamedata 校验失败都返回 1 并逐条打印问题；
- ``list`` / ``match`` 展示服务端运行时的"实际生效"配置：如果配置文件坏了，会显示内置安全默认
  （``source=fallback``，JSON 中带 errors），与 PvP 接口的热加载回退行为一致；
- 配置路径解析顺序: ``--config`` → 环境变量 ``BD2_PVP_BOTS_CONFIG`` → ``server/config/pvp_bots.json``。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from domain import pvp_bots  # noqa: E402


def _line(char: str = "-", width: int = 78) -> str:
    return char * width


def _seed_text(spec: dict) -> str:
    if str(spec.get("strategy") or "") == "fixed":
        return f"fixed:{spec.get('value')}"
    return f"random[{spec.get('min')}..{spec.get('max')}]"


def _print_validate(payload: dict) -> None:
    if payload["valid"]:
        print(f"[OK] 配置有效: {payload['path']}")
        print(f"     schema_version={payload['schema_version']} 对手数={payload['bot_count']} 对手={', '.join(payload['bot_ids'])}")
    else:
        print(f"[ERROR] 配置无效: {payload['path']}（共 {len(payload['errors'])} 条问题）")
        for i, msg in enumerate(payload["errors"], 1):
            print(f"  {i:>2}. {msg}")


def _print_bot_line(bot: dict) -> None:
    match = bot.get("match") or {}
    modes = "/".join(match.get("modes") or [])
    vp_max = match.get("vp_max")
    bracket = f"{match.get('vp_min', 0)}..{vp_max if vp_max is not None else '∞'}"
    preferred = []
    if match.get("preferred"):
        preferred.append("全体首选")
    if match.get("preferred_for"):
        preferred.append("首选给 " + ",".join(str(x) for x in match["preferred_for"]))
    pref_text = ("; " + " / ".join(preferred)) if preferred else ""
    lineup_sizes = sorted({len(lu.get("characters") or []) for lu in (bot.get("lineups") or [])})
    size_text = "/".join(str(x) for x in lineup_sizes)
    print(
        f"  - {bot.get('id'):<20} {bot.get('name')} | owner={bot.get('owner_index')} "
        f"vp={bot.get('vp')} rank={bot.get('rank')} exp={bot.get('enemy_exp')} | modes={modes} "
        f"VP段={bracket} 权重={match.get('weight')} 生效={'是' if bot.get('enabled') else '否'}{pref_text}"
    )
    print(
        f"    {'':<20} 阵容={len(bot.get('lineups') or [])}套(每套{size_text}人) "
        f"种子={_seed_text(bot.get('battle_seed') or {})} 祝福={bot.get('bless_id') or []} "
        f"ColosseumTop%={bot.get('top_percent')} 增益={'继承玩家(caller)' if bot.get('buff_stats') == 'caller' else str(len(bot.get('buff_stats') or [])) + '条显式'}"
    )


def _print_list(payload: dict) -> None:
    cfg_source = payload["source"]
    if cfg_source != "file":
        print(f"[WARN] 配置文件无效，当前显示的是内置安全默认（source={cfg_source}）: {payload['path']}")
        for msg in payload["errors"]:
            print(f"       - {msg}")
        print("       修复配置后可用 validate 子命令复查；服务端同样会回退到该默认，不会崩溃。")
    else:
        print(f"[OK] 配置文件: {payload['path']}  (schema_version={payload['schema_version']})")
    mm = payload.get("matchmaking") or {}
    print(
        f"     enabled={payload.get('enabled')} | pvp.source={(mm.get('pvp') or {}).get('source')} "
        f"| colosseum.source={(mm.get('colosseum') or {}).get('source')} "
        f"| defaults.rotation={(payload.get('defaults') or {}).get('rotation')}"
    )
    mode = payload.get("mode_filter")
    bots = payload.get("bots") or []
    if mode:
        bots = [b for b in bots if mode in ((b.get("match") or {}).get("modes") or [])]
        print(f"     仅显示 mode={mode} 的对手: {len(bots)} 个")
    print(f"     对手数量: {len(bots)}（owner_index 保留区间 {pvp_bots.BOT_OWNER_INDEX_MIN}-{pvp_bots.BOT_OWNER_INDEX_MAX}）")
    if not bots:
        print("     （没有可用对手：该模式下所有对手都未启用或未包含该模式；匹配会回退旧逻辑）")
        return
    for bot in bots:
        _print_bot_line(bot)


def _print_match(payload: dict) -> None:
    bot = payload["bot"]
    snapshot = payload.get("snapshot") or {}
    print(f"[OK] 模式={payload['mode']} 调用者VP={payload['caller_vp']} 调用者owner_index={payload['caller_owner_index']} "
          f"rotation_index={payload['rotation_index']} seed={payload['seed']}")
    if payload.get("config_source") != "file":
        print(f"[WARN] 配置无效，已按运行时回退逻辑使用内置安全默认（source={payload['config_source']}）")
    print(f"     命中对手: {bot['id']} / {bot['name']} | owner={bot['owner_index']} userId={bot['user_id']} "
          f"vp={bot['vp']} rank={bot['rank']} exp={bot['enemy_exp']}")
    print(f"     战斗随机种子: {snapshot.get('BattleRandomSeed')} | 头像服装={bot.get('portrait_costume_id')} | "
          f"增益={'继承调用者(CLI 预览为空)' if bot.get('buff_stats') == 'caller' else bot.get('buff_stats')}")
    if "EnemyTopPercent" in snapshot:
        print(f"     Colosseum 祝福={snapshot.get('EnemyBlessId')} EnemyTopPercent={snapshot.get('EnemyTopPercent')}")
    try:
        import gamedata
    except Exception:  # 仅影响人类可读名称展示，不影响退出码/JSON
        gamedata = None
    for deck, char in zip(snapshot.get("EnemyDeckInfo") or [], snapshot.get("EnemyCharInfo") or []):
        cid = int(char.get("Id") or 0)
        crow = None
        name = "?"
        if gamedata is not None:
            try:
                crow = gamedata.char_row(cid)
                if crow:
                    name = gamedata.char_name(cid)
            except Exception:
                name = "?"
        eq_ids = [
            int(((e.get("BaseInfo") or {}).get("Id") or 0))
            for e in (snapshot.get("EnemyEquipInfo") or [])
            if int(e.get("UseChar") or 0) == int(char.get("InvenIndex") or 0)
        ]
        print(f"     - [{int(deck.get('Position') or 0) + 1}] 角色 {cid} {name} Lv{char.get('Level')} "
              f"HP={char.get('Hp')} 服装={char.get('ConnectPotentialCostume')} 装备={eq_ids or '无'}")
    print("     提示: 加 --json 可查看完整快照；本命令只读，不写入任何存档或服务端状态。")


def _cmd_validate(args) -> int:
    errors, normalized = pvp_bots.validate_config_file(args.config, check_gamedata=True)
    target = pvp_bots.config_path(args.config)
    bot_ids = [b["id"] for b in (normalized or {}).get("bots", [])]
    payload = {
        "valid": not errors,
        "path": target,
        "errors": errors,
        "schema_version": int((normalized or {}).get("schema_version") or 0),
        "bot_count": len(bot_ids),
        "bot_ids": bot_ids,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_validate(payload)
    return 0 if payload["valid"] else 1


def _cmd_list(args) -> int:
    cfg = pvp_bots.load_config(args.config, log=False)
    payload = cfg.to_dict()
    payload["valid"] = cfg.source == "file"
    payload["mode_filter"] = args.mode
    if args.mode:
        payload["bots"] = [
            b for b in payload["bots"] if args.mode in ((b.get("match") or {}).get("modes") or [])
        ]
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_list(payload)
    return 0


def _cmd_match(args) -> int:
    cfg = pvp_bots.load_config(args.config, log=False)
    target = pvp_bots.config_path(args.config)
    bot = pvp_bots.select_opponent(
        args.mode,
        args.vp,
        caller_owner_index=args.owner_index,
        rotation_index=args.rotation_index,
        seed=args.seed,
        config=cfg,
    )
    if bot is None:
        payload = {
            "ok": False,
            "mode": args.mode,
            "caller_vp": args.vp,
            "caller_owner_index": args.owner_index,
            "config_path": target,
            "config_source": cfg.source,
            "errors": list(cfg.errors),
            "error": "当前配置/分数段下没有可用脚本对手（服务端将回退旧的真实玩家/镜像逻辑）",
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[ERROR] {payload['error']}")
            if cfg.errors:
                for msg in cfg.errors:
                    print(f"  - {msg}")
        return 1
    snapshot = pvp_bots.build_enemy(
        args.mode,
        bot,
        caller_buff_stats=[],
        seed=args.seed,
    )
    payload = {
        "ok": True,
        "mode": args.mode,
        "caller_vp": args.vp,
        "caller_owner_index": args.owner_index,
        "rotation_index": args.rotation_index,
        "seed": args.seed,
        "config_path": target,
        "config_source": cfg.source,
        "config_errors": list(cfg.errors),
        "bot": bot,
        "snapshot": snapshot,
        "note": "buff_stats=caller 时 CLI 以空增益预览；服务端会传入调用者真实图鉴增益。",
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_match(payload)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=None, help="配置文件路径（默认 BD2_PVP_BOTS_CONFIG 或 server/config/pvp_bots.json）")
    common.add_argument("--json", action="store_true", help="输出 JSON（便于自动化）")

    parser = argparse.ArgumentParser(
        prog="pvp_bots_cli.py",
        description="BD2 本地 PvP / Colosseum 脚本对手配置只读工具（不启动服务、不读写数据库）",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", parents=[common], help="严格校验配置（非法时退出码 1）")
    p_val.set_defaults(func=_cmd_validate)

    p_list = sub.add_parser("list", parents=[common], help="列出当前生效的脚本对手")
    p_list.add_argument("--mode", choices=list(pvp_bots.MODES), default=None, help="只显示适用于该模式的对手")
    p_list.set_defaults(func=_cmd_list)

    p_match = sub.add_parser("match", parents=[common], help="按指定条件预览一次确定性选人（不写库）")
    p_match.add_argument("--mode", choices=list(pvp_bots.MODES), required=True)
    p_match.add_argument("--vp", type=int, required=True, help="调用者当前 VP（用于分数段规则）")
    p_match.add_argument("--owner-index", type=int, default=0, help="调用者 owner_index（用于 preferred_for 首选规则）")
    p_match.add_argument("--rotation-index", type=int, default=0, help="轮换序号（round_robin 模式；通常为已结算场数）")
    p_match.add_argument("--seed", type=int, default=None, help="注入 RNG 种子（同 seed + 同配置 → 确定性结果）")
    p_match.set_defaults(func=_cmd_match)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "vp", 0) is not None and getattr(args, "vp", 0) < 0:
        print("[ERROR] --vp 必须 >= 0", file=sys.stderr)
        return 2
    try:
        return int(args.func(args))
    except Exception as exc:  # CLI 顶层兜底：给出清晰错误与非零退出码
        print(f"[ERROR] 执行失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

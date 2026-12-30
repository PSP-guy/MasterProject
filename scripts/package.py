# -*- coding: utf-8 -*-
"""构建可分发绿色包（不包含玩家存档/官方 DLL/日志/本机配置）。

用法:
    python scripts/package.py
    python scripts/package.py --out C:\\temp\\BD2LocalSuite.zip
    python scripts/package.py --list-only

打包原则（给维护者）:
  * 只打包源码、静态数据、离线运行时与本地私服所需工具；
  * 明确排除 backups/、client/state/、client/profiles/、server/state 数据、server/logs/、
    server/cdn/、server/gamedata 生成物、work/、artifacts/、launcher/config.json；
  * 排除任何 Assembly-CSharp.dll / 游戏 exe 等官方客户端二进制（只在用户本机存在）；
  * 打包后打印 SHA-256、文件数与 zip 大小，并生成 dist/ 下的清单。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "BD2LocalSuite"

TOP_FILES = [
    "BD2Launcher.exe",
    "BD2SaveEditor.exe",
    "VERSION",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "ATTRIBUTION.md",
    "README.md",
    "INDEX.md",
]

# 目录 → 需要排除的相对路径前缀/片段（使用 / 分隔，小写比较）
DIR_RULES = {
    "scripts": [],
    "docs": [],
    "data": [],
    "client": [
        "client/state/", "client/profiles/", "client/scratch/",
        "client/plugins/traffic", "client/bepinex-base/BepInEx/config/BepInEx.cfg",
        "client/bepinex-base/BepInEx/plugins/",
    ],
    "launcher": ["launcher/config.json", "launcher/crash.log", "launcher/logs/"],
    "server": [
        "server/state/backups/", "server/logs/", "server/cdn/", "server/cert/",
    ],
    "tools": ["tools/work/", "tools/logs/", "tools/__pycache__/", "tools/dump_spine_polygons.exe"],
    "mods": [],
    "analysis": [],
    "runtime": [],
}

# 必须保留的匹配项（覆盖上面的目录排除）
INCLUDE_OVERRIDES = [
    "server/gamedata/*.py",
]

# 绝对禁止进入发行包的内容（发布前断言）
FORBIDDEN_PARTS = [
    "/backups/", "/client/state/", "/client/profiles/", "/work/", "/artifacts/",
    "/server/logs/", "/server/cdn/", "/server/state/bd2.sqlite3",
    "/launcher/config.json", "/Assembly-CSharp.dll", "/BrownDust II.exe",
    "/runtime/",  # runtime 允许；此条仅用于测试时覆盖，请勿在正常打包时命中
]


def _norm(rel: str) -> str:
    return rel.replace("\\", "/")


def _excluded(rel: str) -> bool:
    low = "/" + _norm(rel).lower().strip("/") + "/"
    parts = _norm(rel).lower().split("/")
    name = parts[-1]
    # 通用排除
    if any(x in parts for x in ("__pycache__", ".git", ".idea", ".vs")):
        return True
    if name.endswith((".pyc", ".pyo", ".log", ".lnk", ".tmp", ".bak", ".zip", ".7z")):
        return True
    if name == "thumbs.db" or name == "desktop.ini":
        return True
    for rule in DIR_RULES.get(parts[0], []):
        r = rule.lower()
        if r.endswith("/") and ("/" + _norm(rel).lower() + "/").startswith("/" + r):
            return True
        if not r.endswith("/") and _norm(rel).lower() == r:
            return True
    # server/gamedata 只保留 .py
    if rel.lower().startswith("server/gamedata/") and not name.endswith(".py"):
        return True
    # server/state 只保留 .py；其余（DB/WAL/用户/覆盖率/备份）绝不打包
    if rel.lower().startswith("server/state/") and not name.endswith(".py"):
        return True
    return False


def collect() -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    for name in TOP_FILES:
        p = ROOT / name
        if p.is_file():
            out.append((p, name))
    for d in DIR_RULES:
        base = ROOT / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel = _norm(str(p.relative_to(ROOT)))
            if _excluded(rel):
                continue
            out.append((p, rel))
    # 去重并排序
    seen = set()
    uniq = []
    for p, rel in out:
        if rel.lower() in seen:
            continue
        seen.add(rel.lower())
        uniq.append((p, rel))
    return sorted(uniq, key=lambda x: x[1].lower())


def assert_safe(entries: list[tuple[Path, str]], allow_no_runtime: bool = False) -> None:
    bad = []
    for p, rel in entries:
        low = "/" + _norm(rel).lower()
        name = p.name.lower()
        if name in ("assembly-csharp.dll", "brown dust ii.exe", "unityplayer.dll"):
            bad.append((rel, "official binary"))
        for pat in (
            "/backups/", "/client/state/", "/client/profiles/", "/work/", "/artifacts/",
            "/server/logs/", "/server/cdn/", "/server/cert/", "/server/state/bd2.sqlite3",
            "/server/state/users.json", "/server/state/coverage.json",
        ):
            if pat in low:
                bad.append((rel, f"forbidden {pat}"))
                break
        if re_match_launcher_config(low):
            bad.append((rel, "local launcher config"))
    if not allow_no_runtime:
        names = {rel.lower() for _, rel in entries}
        for needed in ("runtime/python/python.exe", "client/manifest.json", "server/app.py"):
            if needed not in names:
                bad.append((needed, "required file missing"))
    if bad:
        raise SystemExit("发布包包含禁止/缺失项:\n" + "\n".join(f"  {r}: {why}" for r, why in bad))


def re_match_launcher_config(low: str) -> bool:
    return low == "/launcher/config.json"


def build(out: Path, entries: list[tuple[Path, str]]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        for p, rel in entries:
            arc = f"{PREFIX}/{rel}"
            z.write(p, arc)
        z.writestr(
            f"{PREFIX}/PACKAGE_INFO.txt",
            "\n".join([
                "BD2LocalSuite portable package",
                f"built_at={stamp}",
                "source=BD2SelfHost v1.3.21 fork + local enhancements",
                "license=PolyForm Noncommercial 1.0.0 (see LICENSE, ATTRIBUTION.md)",
                "excluded=backups, client/state, client/profiles, server/state data, server/logs, server/cdn, server/gamedata generated, server/cert private key, launcher/config.json, official game binaries",
                "first_run=double-click BD2Launcher.exe or run scripts\\bootstrap.ps1 / scripts\\play.ps1",
                "",
            ]),
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist" / "BD2LocalSuite-2.41.13-v1.3.21-win64.zip"))
    ap.add_argument("--list-only", action="store_true")
    ap.add_argument("--allow-missing-runtime", action="store_true")
    args = ap.parse_args()
    entries = collect()
    assert_safe(entries, allow_no_runtime=args.allow_missing_runtime)
    total = sum(p.stat().st_size for p, _ in entries)
    print(f"files={len(entries)} uncompressed={total/1024/1024:.1f} MB")
    if args.list_only:
        for _, rel in entries:
            print(rel)
        return 0
    out = Path(args.out)
    build(out, entries)
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"zip={out} size={out.stat().st_size/1024/1024:.1f} MB sha256={sha}")
    manifest = out.parent / (out.stem + ".files.txt")
    manifest.write_text("\n".join(rel for _, rel in entries) + "\n", encoding="utf-8")
    (out.parent / (out.stem + ".sha256.txt")).write_text(f"{sha}  {out.name}\n", encoding="utf-8")
    print(f"manifest={manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""检查模板渲染结果与现网 Surge 主用/应急 profile 是否一致（防手改现网后无痕漂移）。

模板 -> surge/build.py --dry-run -> surge/out/Surge_Optimized.conf 是唯一真相；
现网 Surge_Optimized.conf（eco 主用）和 Surge_Optimized_Cord.conf（Cord 备用）都必须与渲染结果一致。

用法:
    python3 surge/check_drift.py                 # 只检查，漂移则 exit 1
    python3 surge/check_drift.py --repair        # 漂移则用 build.py 重写现网并 reload
    python3 surge/check_drift.py --repair --notify --quiet   # 定时任务用：只在不一致/失败时出声

退出码:
    0  一致（或已修复，或本机不适用而跳过）
    1  有漂移但未修复，或渲染/校验失败

调用方:
    .githooks/pre-commit   提交时跑 --repair（暂存区动了 surge/ 配置才触发）
    DSH 定时任务「Surge 巡检」每天 18:30 跑 --repair，有修复/异常才推 Bark
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "surge" / "build.py"
OUT_DIR = REPO / "surge" / "out"
LIVE_DIR = Path.home() / "Library/Application Support/Surge/Profiles"
PROFILE_NAMES = ("Surge_Optimized.conf", "Surge_Optimized_Cord.conf")
LIVE = LIVE_DIR / PROFILE_NAMES[0]
LOON_CFG = Path.home() / (
    "Library/Mobile Documents/iCloud~com~ruikq~decar/Documents/Configs/default-optimized.lcf"
)
BARK = Path.home() / ".config/bark/bark.json"
CLI_CANDIDATES = ("/opt/homebrew/bin/surge-cli", "/Applications/Surge.app/Contents/Applications/surge-cli")


def stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def surge_cli() -> str | None:
    for c in CLI_CANDIDATES:
        if Path(c).exists():
            return c
    return None


def sections(path: Path) -> dict[str, list[str]]:
    """按 [段] 切分并规范化：去注释/空行、去引号、压空格。段顺序不参与比较，段内顺序参与。"""
    data: dict[str, list[str]] = {}
    cur = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        m = re.match(r"^\[(.+?)\]", line)
        if m:
            cur = m.group(1)
            data.setdefault(cur, [])
            continue
        if not cur or not line.strip() or line.lstrip().startswith("#"):
            continue
        data[cur].append(line.replace('"', "").replace(", ", ","))
    return data


def diff(a: dict[str, list[str]], b: dict[str, list[str]]) -> list[str]:
    out = []
    for sec in sorted(set(a) | set(b)):
        la, lb = a.get(sec, []), b.get(sec, [])
        if la == lb:
            continue
        only_tpl = [x for x in la if x not in lb]
        only_live = [x for x in lb if x not in la]
        if not only_tpl and not only_live:
            out.append(f"[{sec}] 段内顺序不同")
            continue
        for x in only_tpl:
            out.append(f"[{sec}] 模板有而现网没有: {x[:110]}")
        for x in only_live:
            out.append(f"[{sec}] 现网有而模板没有: {x[:110]}")
    return out


def notify(title: str, body: str, level: str) -> None:
    try:
        cfg = json.loads(BARK.read_text(encoding="utf-8"))
        payload = {
            "title": title,
            "body": body,
            "group": "Surge",
            "level": level,
            "icon": "https://nssurge.com/_astro/surge-icon.Deis1Buj.png",
        }
        req = urllib.request.Request(
            f"{cfg['server'].rstrip('/')}/{cfg['key']}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=8) as r:
            resp = json.loads(r.read().decode() or "{}")
            if resp.get("code") != 200:
                print(f"Bark 推送失败: {resp}", file=sys.stderr)
    except Exception as e:  # 推送失败不影响主流程
        print(f"Bark 推送异常: {e}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repair", action="store_true")
    ap.add_argument("--notify", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    def say(msg: str) -> None:
        print(f"{stamp()} {msg}") if not args.quiet else None

    # 非 macOS / 没装 Surge：跳过（PC 上只做仓库侧提交，不涉及现网）
    if not LIVE.exists():
        say("跳过：本机没有现网 Surge profile")
        return 0
    if not LOON_CFG.exists():
        # iCloud 里 Loon 配置不可用时无法渲染；不阻塞提交，只在手动运行时提示
        say("跳过：Loon 配置不可达（iCloud 未同步？）")
        if args.notify:
            notify("[Surge] 漂移检查跳过", "Loon 配置不可达，未校验现网 profile", "active")
        return 0

    r = subprocess.run([sys.executable, str(BUILD), "--dry-run"], capture_output=True, text=True)
    if r.returncode != 0:
        msg = (r.stdout + r.stderr).strip().splitlines()
        detail = msg[-1] if msg else f"exit={r.returncode}"
        print(f"{stamp()} 渲染失败: {detail}", file=sys.stderr)
        if args.notify:
            notify("[Surge] 渲染失败", detail[:180], "timeSensitive")
        return 1
    drift: list[str] = []
    for name in PROFILE_NAMES:
        out = OUT_DIR / name
        live = LIVE_DIR / name
        if not out.exists():
            print(f"渲染产物缺失: {out}", file=sys.stderr)
            return 1
        if not live.exists():
            drift.append(f"[{name}] 现网 profile 缺失")
            continue
        for line in diff(sections(out), sections(live)):
            drift.append(f"[{name}] {line}")
    if not drift:
        print(f"{stamp()} 一致：{len(PROFILE_NAMES)} 份现网 profile 与模板渲染结果相同（未改动）")
        return 0

    keys = {(line.split("] ", 1)[0], line.split(": ", 1)[-1].split(" = ")[0] if " = " in line else line.split(": ", 1)[-1]) for line in drift}
    print(f"{stamp()} 漂移 {len(keys)} 个配置项（{len(drift)} 行差异）：")
    for line in drift:
        print("  " + line)

    if not args.repair:
        if args.notify:
            notify("[Surge] 现网 profile 有漂移", drift[0][:180] + ("…" if len(drift) > 1 else ""), "timeSensitive")
        return 1

    fix = subprocess.run([sys.executable, str(BUILD)], capture_output=True, text=True)
    if fix.returncode != 0:
        msg = (fix.stdout + fix.stderr).strip().splitlines()
        detail = msg[-1] if msg else f"exit={fix.returncode}"
        print(f"{stamp()} 修复失败（build.py）: {detail}", file=sys.stderr)
        if args.notify:
            notify("[Surge] 漂移修复失败", detail[:180], "timeSensitive")
        return 1

    cli = surge_cli()
    if cli:
        rel = subprocess.run([cli, "reload"], capture_output=True, text=True, timeout=120)
        if rel.returncode != 0 or "success" not in (rel.stdout or "").lower():
            detail = (rel.stdout + rel.stderr).strip()[:180]
            print(f"{stamp()} 已重写现网但 reload 失败: {detail}", file=sys.stderr)
            if args.notify:
                notify("[Surge] profile 已重写但 reload 失败", detail, "timeSensitive")
            return 1

    for name in PROFILE_NAMES:
        if not (LIVE_DIR / name).exists() or diff(sections(OUT_DIR / name), sections(LIVE_DIR / name)):
            print(f"{stamp()} 修复后仍有漂移: {name}", file=sys.stderr)
            return 1

    print(f"{stamp()} 已修复：{len(PROFILE_NAMES)} 份现网 profile 按模板重写并 reload")
    if args.notify:
        head = drift[0][:160] + ("…" if len(drift) > 1 else "")
        notify("[Surge] profile 漂移已自动修复", f"{len(drift)} 处，已按模板重写并 reload：{head}", "active")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

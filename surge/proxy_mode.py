#!/usr/bin/env python3
"""Surge 整机出口源切换：eco 主用 / cord 应急。

用法:
    proxy-mode status   # 查看当前用的是哪个 profile
    proxy-mode cord     # 整机所有代理流量切到 Cord 应急 profile
    proxy-mode eco      # 切回 eco 主用 profile

切换的是整个 Surge profile（同一套规则/分组），不是某个域名或策略组。
"""
from __future__ import annotations

import subprocess
import sys
import time

CLI = "/opt/homebrew/bin/surge-cli"
PROFILES = {
    "eco": ("Surge_Optimized", "eco 主用"),
    "cord": ("Surge_Optimized_Cord", "Cord 应急"),
}


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([CLI, *args], capture_output=True, text=True, timeout=120)


def current() -> str:
    res = run("profile", "current")
    if res.returncode != 0:
        raise RuntimeError((res.stdout + res.stderr).strip() or f"exit={res.returncode}")
    for line in res.stdout.splitlines():
        if line.startswith("Current Profile:"):
            return line.split(":", 1)[1].strip()
    raise RuntimeError(f"无法解析 profile current 输出: {res.stdout.strip()!r}")


def label(name: str) -> str:
    for profile, desc in PROFILES.values():
        if name == profile:
            return desc
    return "未知"


def status() -> int:
    name = current()
    print(f"{name} · {label(name)}")
    return 0


def switch(mode: str) -> int:
    target, desc = PROFILES[mode]
    before = current()
    if before == target:
        print(f"已是 {target} · {desc}")
        return 0
    res = run("profile", "switch", target)
    out = (res.stdout + res.stderr).strip()
    if res.returncode != 0:
        print(f"切换失败: {out}", file=sys.stderr)
        return 1
    after = ""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        after = current()
        if after == target:
            break
        time.sleep(0.2)
    if after != target:
        print(f"切换后校验失败: 期望 {target}，实际 {after}", file=sys.stderr)
        return 1
    print(f"{target} · {desc}")
    return 0


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "status"
    if mode not in ("status", "eco", "cord"):
        print("用法: proxy-mode status|eco|cord", file=sys.stderr)
        return 2
    try:
        return status() if mode == "status" else switch(mode)
    except Exception as exc:
        print(f"proxy-mode 失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

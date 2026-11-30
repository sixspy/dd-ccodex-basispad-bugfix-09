#!/usr/bin/env python3
"""duel_null_limit_pack：通配限额互斥 · 双路并发复现命令。

跑 tests/bug_null_race.py 下的两条争用用例：
  1) 两路并发超通配名义限额 → 不得双成，正式委托零增；
  2) 「通配限额互斥」被他人持有时，委托侧 409 且零增。

用法：python scripts/duel_null_limit_pack.py
退出码 0 表示互斥成立（三红已转绿），非 0 表示仍有双成 / 绕锁。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = "tests/bug_null_race.py"


def main() -> int:
    cmd = [sys.executable, "-m", "pytest", TARGET, "-q", "-p", "no:cacheprovider"]
    print("duel command:", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode == 0:
        print("duel_null_limit_pack: PASS — 通配限额互斥单点持有，败方零增")
    else:
        print("duel_null_limit_pack: FAIL — 出现双成或绕锁")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())

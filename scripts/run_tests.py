#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键回归：强制 sandbox 文件模式，逐个以子进程运行 tests/ 下脚本式测试。

用法：
    python scripts/run_tests.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"


def main() -> int:
    env = dict(os.environ)
    env["WORKPET_FS_MODE"] = "sandbox"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    passed: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []

    for test in sorted(TESTS_DIR.glob("test_*.py")):
        proc = subprocess.run(
            [sys.executable, "-B", str(test)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0:
            passed.append(test.name)
            print(f"[PASS] {test.name}")
            continue

        combined = (proc.stdout or "") + (proc.stderr or "")
        if "No module named 'PySide6'" in combined:
            skipped.append(test.name)
            print(f"[SKIP-GUI] {test.name}（当前解释器无 PySide6）")
        else:
            failed.append(test.name)
            print(f"[FAIL] {test.name}")
            tail = "\n".join(combined.splitlines()[-12:])
            if tail:
                print(tail)

    print("-" * 60)
    print(f"通过 {len(passed)}；GUI 依赖跳过 {len(skipped)}：{', '.join(skipped) or '无'}")
    if failed:
        print(f"失败 {len(failed)}：{', '.join(failed)}")
        return 1
    print("其余用例全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

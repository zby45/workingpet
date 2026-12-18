# -*- coding: utf-8 -*-
"""回滚机制验证脚本：python test_rollback.py

验证链路：移动文件 -> 重命名文件 -> 逆序回滚 -> 工作区恢复原状。
"""
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.execution.actions import exec_move_files, exec_rename_files  # noqa: E402
from workingpet.core.safety import BackupJournal  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "demo_data"


def reset():
    if ROOT.exists():
        shutil.rmtree(ROOT)
    (ROOT / "a").mkdir(parents=True)
    (ROOT / "a" / "1.txt").write_text("x", encoding="utf-8")
    (ROOT / "a" / "2.txt").write_text("y", encoding="utf-8")


def main():
    reset()
    journal = BackupJournal()
    print("① 初始文件：", sorted(p.name for p in (ROOT / "a").iterdir()))

    # 1. 移动 a/*.txt -> b/
    res = exec_move_files({"source": str(ROOT / "a"), "pattern": "*.txt",
                           "dest": str(ROOT / "b")})
    journal.record("move_files", res)
    print("② 移动后 b/：", sorted(p.name for p in (ROOT / "b").iterdir()))

    # 2. 重命名 b/ 下文件（日期前缀）
    res = exec_rename_files({"directory": str(ROOT / "b"), "rule": "日期_原名"})
    journal.record("rename_files", res)
    today = date.today().isoformat()
    print(f"③ 重命名后 b/：{sorted(p.name for p in (ROOT / 'b').iterdir())}"
          f"（前缀 {today}）")

    # 3. 逆序回滚
    errors = journal.rollback()
    print("④ 回滚错误：", errors or "无")
    a_now = sorted(p.name for p in (ROOT / "a").iterdir())
    b_empty = not any((ROOT / "b").iterdir())
    print("⑤ 回滚后 a/：", a_now, "| b/ 是否为空：", b_empty)

    ok = a_now == ["1.txt", "2.txt"] and b_empty and not errors
    print("\n验证结论：", "PASS ✔ 回滚正确恢复工作区" if ok else "FAIL ✘ 回滚未完全恢复")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""CLI 交互层：步骤预览 / 用户确认 / 执行报告。"""
from typing import List

from workingpet.brain.schema import steps_to_text


def preview_steps(steps: List[dict]) -> None:
    print("=" * 60)
    print("【执行计划预览】")
    print(steps_to_text(steps))
    print("=" * 60)


def ask_confirm() -> bool:
    while True:
        ans = input("确认执行以上步骤？(y/n): ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("请输入 y 或 n")


def print_report(results: List[dict]) -> None:
    print("\n【执行报告】")
    for r in results:
        if r["status"] == "ok":
            flag = "[OK]"
        elif r["status"] == "skipped":
            flag = "[SKIP]"
        else:
            flag = "[FAIL]"
        print(f"{flag} 第{r['index']}步 [{r['action']}] 尝试{r['attempts']}次：{r['detail']}")
    if any(r["status"] == "failed" for r in results):
        rollback_errors = results[-1].get("rollback_errors") or []
        if rollback_errors:
            print("回滚过程中存在问题：")
            for e in rollback_errors:
                print("  -", e)
        else:
            print("已回滚全部已生效操作，工作区恢复到执行前状态。")
        print(">>> 任务失败")
    else:
        print(">>> 全部步骤执行成功")

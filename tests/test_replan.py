# -*- coding: utf-8 -*-
"""自我重规划（self-replanning）调度逻辑测试。

用临时注册的假动作驱动 runner：
- 某步重试耗尽后，repln_callback 返回新剩余步骤 → 从断点继续，不回滚；
- 重规划次数用尽 / 回调返回空 → 退回原有逆序回滚。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "pet_shell"))

from workingpet.execution.actions import ACTIONS
from workingpet.core.events import CallbackListener
from workingpet.execution.runner import run_steps

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


class FakeJournal:
    def __init__(self):
        self.records = []
        self.rolled = False

    def record(self, action, res):
        self.records.append(action)

    def rollback(self):
        self.rolled = True
        return []


def _ok(detail):
    def exec_fn(params):
        return {"detail": detail}

    def verify_fn(params, res):
        return True, ""

    return {"exec": exec_fn, "verify": verify_fn, "rollback": None}


def _flaky(msg):
    def exec_fn(params):
        raise RuntimeError(msg)

    def verify_fn(params, res):
        return False, msg

    return {"exec": exec_fn, "verify": verify_fn, "rollback": None}


_orig = dict(ACTIONS)
ACTIONS["ok_a"] = _ok("做了A")
ACTIONS["ok_c"] = _ok("做了C")
ACTIONS["ok_d"] = _ok("改做D")
ACTIONS["flaky_b"] = _flaky("B目标不存在")
ACTIONS["flaky_d"] = _flaky("D目标不存在")

try:
    # 场景1：失败一次后重规划 → 从断点用新动作完成，不回滚
    fj = FakeJournal()
    ll = CallbackListener()
    steps = [{"action": "ok_a", "params": {}},
             {"action": "flaky_b", "params": {}},
             {"action": "ok_c", "params": {}}]

    def cb1(completed, failed_step, error):
        return [{"action": "ok_d", "params": {}},
                {"action": "ok_c", "params": {}}]

    res = run_steps(steps, journal=fj, listener=ll, replan_callback=cb1)
    seq = [r["action"] for r in res]
    check("场景1：全部成功", all(r["status"] == "ok" for r in res))
    check("场景1：失败动作被新动作替换", seq == ["ok_a", "ok_d", "ok_c"])
    check("场景1：已完成步骤被保留在日志", fj.records == ["ok_a", "ok_d", "ok_c"])
    check("场景1：发出 replanning/replanned 事件",
          "replanning" in ll.names() and "replanned" in ll.names())
    check("场景1：未发生回滚", "rollback_started" not in ll.names()
          and fj.rolled is False)

    # 场景2：重规划次数用尽 → 回滚
    fj2 = FakeJournal()
    ll2 = CallbackListener()

    def cb2(completed, failed_step, error):
        return [{"action": "flaky_d", "params": {}}]

    steps2 = [{"action": "ok_a", "params": {}},
              {"action": "flaky_b", "params": {}}]
    res2 = run_steps(steps2, journal=fj2, listener=ll2, replan_callback=cb2)
    n_replan = ll2.names().count("replanning")
    check("场景2：最终存在失败步", any(r["status"] == "failed" for r in res2))
    check("场景2：最多重规划2次后回滚", n_replan == 2 and "rollback_started" in ll2.names())
    check("场景2：已完成步骤被回滚", fj2.rolled is True)

    # 场景3：回调返回空 → 尝试过一次重规划但没成功（无 replanned），直接回滚
    fj3 = FakeJournal()
    ll3 = CallbackListener()
    res3 = run_steps([{"action": "ok_a", "params": {}},
                      {"action": "flaky_b", "params": {}}],
                     journal=fj3, listener=ll3, replan_callback=lambda *a: [])
    check("场景3：回调为空→无 replanned 且回滚",
          "rollback_started" in ll3.names()
          and "replanned" not in ll3.names()
          and fj3.rolled is True)

    # 场景4：不传 replan_callback → 旧行为（失败即回滚）不受影响
    fj4 = FakeJournal()
    ll4 = CallbackListener()
    res4 = run_steps([{"action": "ok_a", "params": {}},
                      {"action": "flaky_b", "params": {}}],
                     journal=fj4, listener=ll4)
    check("场景4：无回调时旧回滚行为不变",
          "rollback_started" in ll4.names() and fj4.rolled is True)

    # 情绪事件映射
    from emotion import emotion_for_event, THINKING, WORKING, SAD
    check("replanning→THINKING", emotion_for_event("replanning") == THINKING)
    check("replanned→WORKING", emotion_for_event("replanned") == WORKING)
    check("step_failed→SAD 仍保持", emotion_for_event("step_failed") == SAD)
finally:
    ACTIONS.clear()
    ACTIONS.update(_orig)

print()
print("失败数:", len(fails))
sys.exit(1 if fails else 0)

# -*- coding: utf-8 -*-
"""任务停止/取消机制离线测试。

直接运行：python test_cancellation.py
也可被 pytest 收集。全部使用临时注册的内存动作，不触碰真实文件系统。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.core.cancellation import CancelToken
from workingpet.core.events import CallbackListener
from workingpet.execution import runner as runner_mod
from workingpet.execution.actions import ACTIONS
from workingpet.execution.runner import run_steps
from workingpet.brain.agent import DesktopAgent


class _NoopJournal:
    """取消路径不回滚；成功路径的 record 也做空实现，避免落盘。"""

    def record(self, *args, **kwargs):
        return None

    def rollback(self):
        return []


def _register_ok_action(calls):
    def _exec(params):
        calls.append(params)
        return {"ok": True, "detail": "done", "undo": None}

    def _verify(params, result):
        return True, "ok"

    ACTIONS["_cancel_probe_ok"] = {"exec": _exec, "verify": _verify}
    return [{"action": "_cancel_probe_ok", "params": {}},
            {"action": "_cancel_probe_ok", "params": {}},
            {"action": "_cancel_probe_ok", "params": {}}]


def test_pre_cancelled_runs_nothing():
    calls = []
    steps = _register_ok_action(calls)
    token = CancelToken()
    token.cancel("开始前就取消")
    listener = CallbackListener()

    results = run_steps(steps, journal=_NoopJournal(), listener=listener,
                        cancel_token=token)

    assert calls == [], "预取消时不应执行任何动作"
    assert results == []
    names = listener.names()
    assert "run_cancelled" in names
    assert names[-1] == "run_finished"
    fin = [p for n, p in listener.events if n == "run_finished"][-1]
    assert fin["success"] is False
    print("[PASS] 预取消：0 步执行，发出 run_cancelled/run_finished")


def test_cancel_after_first_step():
    calls = []
    steps = _register_ok_action(calls)
    token = CancelToken()

    class _L(CallbackListener):
        def step_succeeded(self, index, action, detail, attempts):
            super().step_succeeded(index, action, detail, attempts)
            if index == 1:
                token.cancel("第一步后停止")

    listener = _L()
    results = run_steps(steps, journal=_NoopJournal(), listener=listener,
                        cancel_token=token)

    assert len(calls) == 1, f"应只执行第一步，实际 {len(calls)}"
    assert len(results) == 1 and results[0]["status"] == "ok"
    assert any(n == "run_cancelled" for n in listener.names())
    print("[PASS] 步骤边界取消：完成第 1 步后停止，后续不执行且不回滚")


def test_retry_wait_interrupted_immediately():
    attempts = {"n": 0}
    token = CancelToken()

    def _bad_exec(params):
        attempts["n"] += 1
        # 模拟阻塞动作刚返回时用户已点停止：失败后不应再等满 0.3s 重试退避。
        token.cancel("动作返回即停止")
        raise RuntimeError("模拟动作失败")

    def _verify(params, result):
        return False, "不应走到校验"

    ACTIONS["_cancel_probe_bad"] = {"exec": _bad_exec, "verify": _verify}
    steps = [{"action": "_cancel_probe_bad", "params": {}}]
    listener = CallbackListener()

    t0 = time.monotonic()
    results = run_steps(steps, journal=_NoopJournal(), listener=listener,
                        cancel_token=token)
    elapsed = time.monotonic() - t0

    assert attempts["n"] == 1, "取消后不应进行第二次重试"
    assert elapsed < 0.25, f"重试等待应被立即唤醒，实际耗时 {elapsed:.2f}s"
    assert results == [], "取消时失败步尚未定稿，不追加失败结果"
    assert "run_cancelled" in listener.names()
    print(f"[PASS] 重试等待可中断：仅 1 次尝试、{elapsed:.2f}s 内退出")


def test_agent_returns_task_stopped():
    calls = []
    steps = _register_ok_action(calls)

    class _StopAfterFirst(CallbackListener):
        def __init__(self, agent):
            super().__init__()
            self.agent = agent

        def step_succeeded(self, index, action, detail, attempts):
            super().step_succeeded(index, action, detail, attempts)
            if index == 1:
                self.agent.cancel_current_task()

    agent = DesktopAgent(llm=object(), enable_memory=False)
    listener = _StopAfterFirst(agent)
    agent.listener = listener
    agent._pending = {"request": "测试任务", "plan": {"steps": steps}}

    resp = agent.proceed(True)

    assert resp["type"] == "task_stopped", resp.get("type")
    assert resp["stopped"] is True
    assert resp["completed_count"] == 1
    assert len(resp["results"]) == 1
    assert calls and len(calls) == 1
    assert agent.cancel_current_task() is False, "结束后应无运行中任务"
    print("[PASS] Agent 端到端：proceed 返回 task_stopped，已完成 1 步保留")


def test_cancel_without_running_task():
    agent = DesktopAgent(llm=object(), enable_memory=False)
    assert agent.cancel_current_task() is False
    print("[PASS] 无执行任务时 cancel_current_task 返回 False")


def _main():
    test_pre_cancelled_runs_nothing()
    test_cancel_after_first_step()
    test_retry_wait_interrupted_immediately()
    test_agent_returns_task_stopped()
    test_cancel_without_running_task()
    print("\ntest_cancellation 全部断言通过")


if __name__ == "__main__":
    _main()

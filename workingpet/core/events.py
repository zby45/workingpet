# -*- coding: utf-8 -*-
"""执行事件接口（与具体 UI 解耦）。

设计目的：
- 核心执行器（runner）在「规划→执行→校验→回滚」各节点发出事件；
- CLI、未来的桌宠 GUI、日志器等各自实现一个 Listener 订阅即可，
  核心代码不 import 任何界面库（PySide6 等），从而保持可测试、可替换。

用法：
    class MyListener(Listener):
        def step_succeeded(self, index, action, detail, attempts): ...

    run_steps(steps, listener=MyListener())

不提供 listener 时使用 NullListener（全部空操作），行为与旧版完全一致。
"""
from typing import Any, Dict, List, Optional


class Listener:
    """事件订阅基类：默认全部空操作，子类按需覆盖关心的事件。"""

    # —— 整次运行 ——
    def run_started(self, total: int) -> None: ...

    def run_finished(self, results: List[Dict], success: bool) -> None: ...

    def run_cancelled(self, results: List[Dict], reason: str) -> None:
        """用户主动取消，执行器在步骤边界停止；已完成步骤保留、不自动回滚。"""
        ...

    # —— 单步骤 ——
    def step_started(self, index: int, action: str, params: Dict) -> None: ...

    def step_attempt(self, index: int, attempt: int, action: str) -> None: ...

    def step_retry(self, index: int, attempt: int, reason: str) -> None: ...

    def step_succeeded(self, index: int, action: str,
                       detail: str, attempts: int) -> None: ...

    def step_skipped(self, index: int, action: str, detail: str) -> None: ...

    def step_failed(self, index: int, action: str,
                    error: str, attempts: int) -> None: ...

    # —— 失败后的自我重规划 ——
    def replanning(self, index: int, action: str, error: str, attempt: int) -> None: ...

    def replanned(self, index: int, new_steps_count: int) -> None: ...

    # —— 回滚 —--
    def rollback_started(self) -> None: ...

    def rollback_finished(self, errors: List[str]) -> None: ...

    # —— 规划/记忆等高层事件（由 Agent 编排器发出，可选） ——
    def info(self, message: str) -> None: ...


class NullListener(Listener):
    """空监听器（默认）：什么都不做。"""


class CallbackListener(Listener):
    """便捷监听器：用一个统一回调接收 (event_name, payload)，便于接线/打印。"""

    def __init__(self, callback: Optional[Any] = None):
        self._cb = callback or (lambda name, payload: None)
        self.events: List[tuple] = []  # 同时留存一份事件记录，方便测试

    def _emit(self, name: str, **payload: Any) -> None:
        self.events.append((name, payload))
        self._cb(name, payload)

    def run_started(self, total: int) -> None:
        self._emit("run_started", total=total)

    def run_finished(self, results: List[Dict], success: bool) -> None:
        self._emit("run_finished", results=results, success=success)

    def run_cancelled(self, results: List[Dict], reason: str) -> None:
        self._emit("run_cancelled", results=results, reason=reason)

    def step_started(self, index: int, action: str, params: Dict) -> None:
        self._emit("step_started", index=index, action=action, params=params)

    def step_attempt(self, index: int, attempt: int, action: str) -> None:
        self._emit("step_attempt", index=index, attempt=attempt, action=action)

    def step_retry(self, index: int, attempt: int, reason: str) -> None:
        self._emit("step_retry", index=index, attempt=attempt, reason=reason)

    def step_succeeded(self, index: int, action: str,
                       detail: str, attempts: int) -> None:
        self._emit("step_succeeded", index=index, action=action,
                   detail=detail, attempts=attempts)

    def step_failed(self, index: int, action: str,
                    error: str, attempts: int) -> None:
        self._emit("step_failed", index=index, action=action,
                   error=error, attempts=attempts)

    def step_skipped(self, index: int, action: str, detail: str) -> None:
        self._emit("step_skipped", index=index, action=action, detail=detail)

    def replanning(self, index: int, action: str, error: str, attempt: int) -> None:
        self._emit("replanning", index=index, action=action,
                   error=error, attempt=attempt)

    def replanned(self, index: int, new_steps_count: int) -> None:
        self._emit("replanned", index=index, new_steps_count=new_steps_count)

    def rollback_started(self) -> None:
        self._emit("rollback_started")

    def rollback_finished(self, errors: List[str]) -> None:
        self._emit("rollback_finished", errors=errors)

    def info(self, message: str) -> None:
        self._emit("info", message=message)

    # 测试辅助
    def names(self) -> List[str]:
        return [n for n, _ in self.events]

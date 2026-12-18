# -*- coding: utf-8 -*-
"""任务取消令牌：线程安全的协作式停止信号。

为什么不是“一键强杀”：
    桌面动作（鼠标键盘、WPS/Office COM、阻塞式网络或子进程）一旦进入执行，
    Python 无法安全地从外部强行终止该调用，强杀线程还可能留下半完成的文件
    操作或未释放的 COM 资源。因此取消采用协作式：

    - 执行器在「下一步开始前」「下一次重试前」「可中断等待」等检查点轮询信号；
    - 已经进入执行的单个动作会在其返回后停止，不再继续后续步骤；
    - 尚未开始的排队步骤/任务由上层队列直接丢弃。

UI 应明确提示“将在当前动作结束后停止”，避免用户误以为点击后瞬间中断。
"""
import threading


class CancelToken:
    """一次性取消信号；set() 后不可复位（每个任务新建一个）。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason: str = ""

    def cancel(self, reason: str = "用户手动停止") -> None:
        """发出取消信号。重复调用只保留第一次原因。"""
        if not self._event.is_set():
            self.reason = reason
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float) -> bool:
        """等待 timeout 秒；期间被取消则立即唤醒并返回 True，超时返回 False。"""
        return self._event.wait(timeout)

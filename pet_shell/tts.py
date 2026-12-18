# -*- coding: utf-8 -*-
"""本地语音播报（Windows SAPI，零第三方依赖、离线）。

- 单一后台守护线程 + 队列：COM 只在该线程初始化，SAPI voice 只创建一次，
  文本串行朗读，绝不阻塞 Qt 界面；
- 引擎缺失（非 Windows / 无语音）时 available=False，所有调用静默降级；
- 默认关闭，由设置面板 tts_enabled 开关控制；
- 只念最新一条：新文本进入前排空积压队列，避免“话痨”堆积。
"""
import queue
import threading


class Speaker:
    def __init__(self, max_len=60):
        self._q = queue.Queue()
        self._enabled = False
        self._max_len = max_len
        self.available = None  # None=尚未探测，True/False=探测结果
        self._voice = None  # SAPI 引用，供 stop() 中断当前朗读
        self._rate = 0      # SAPI 语速 -10~10，0 为正常
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---------------- 对外接口 ----------------
    def set_enabled(self, on: bool):
        self._enabled = bool(on)
        if not self._enabled:
            self._drain()

    def set_rate(self, rate: int):
        """设置语速（SAPI -10 慢 ~ 10 快），越界自动钳制。"""
        try:
            self._rate = max(-10, min(10, int(rate)))
        except (TypeError, ValueError):
            self._rate = 0
        if self._voice is not None:
            try:
                self._voice.Rate = self._rate
            except Exception:  # noqa: BLE001
                pass

    @property
    def enabled(self):
        return self._enabled

    def speak(self, text: str):
        if not self._enabled:
            return
        cleaned = self.clean(text, self._max_len)
        if not cleaned:
            return
        self.stop()            # 先打断上一段正在朗读的内容
        self._q.put(cleaned)

    def stop(self):
        """打断当前朗读并清空积压队列（新输入抢先开口）。"""
        self._drain()
        voice = self._voice
        if voice is not None:
            try:
                # 15：异步 + 朗读前清空队列，中断当前语音
                voice.Speak(None, 15)
            except Exception:  # noqa: BLE001
                pass

    def shutdown(self):
        self._enabled = False
        self._drain()
        self._q.put(None)      # 哨兵，结束后台线程

    @staticmethod
    def clean(text: str, max_len: int = 60) -> str:
        """把气泡文本清洗成适合朗读的一句话：去符号/换行、限长。"""
        if not text:
            return ""
        s = str(text)
        for a, b in (("\n", "，"), ("\r", "，"), ("*", ""), ("#", ""),
                     ("【", ""), ("】", ""), ("（", "，"), ("）", "")):
            s = s.replace(a, b)
        s = "，".join(seg.strip() for seg in s.split("，") if seg.strip())
        s = s.strip(" ，。,.!！?？")
        if len(s) > max_len:
            s = s[:max_len].rstrip() + "……"
        return s

    # ---------------- 内部 ----------------
    def _drain(self):
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def _run(self):
        voice = None
        try:
            import pythoncom  # pywin32
            pythoncom.CoInitialize()
            try:
                import win32com.client
                voice = win32com.client.Dispatch("SAPI.SpVoice")
                voice.Rate = self._rate
                self._voice = voice
                self.available = True
            except Exception:  # noqa: BLE001
                self.available = False
        except Exception:  # noqa: BLE001
            self.available = False

        while True:
            text = self._q.get()
            if text is None:
                break
            if self._enabled and voice is not None:
                try:
                    voice.Speak(text, 0)  # 同步朗读，队列天然串行
                except Exception:  # noqa: BLE001
                    pass


# 进程级单例
speaker = Speaker()

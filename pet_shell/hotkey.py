# -*- coding: utf-8 -*-
"""Windows 全局热键（不引入第三方库）。

用 user32.RegisterHotKey 注册系统级热键，通过 Qt 的原生事件过滤器
接收 WM_HOTKEY 消息。默认热键 Ctrl+Alt+P，任意程序前台时都能呼出桌宠。

注意：RegisterHotKey 由调用线程的消息循环派发，Qt 主线程事件循环即可接收，
因此过滤器必须安装在 QApplication 上（主线程）。
"""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

# ---- Win32 常量 ----
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

# 虚拟键码（设置面板下拉用）
VK_CODES = {
    "P": 0x50, "Q": 0x51, "W": 0x57, "E": 0x45, "R": 0x52,
    "T": 0x54, "A": 0x41, "S": 0x53, "D": 0x44, "F": 0x46,
    "G": 0x47, "Z": 0x5A, "X": 0x58, "C": 0x43, "V": 0x56,
    "Space": 0x20, "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
}

_user32 = ctypes.windll.user32


class _HotkeyEventFilter(QAbstractNativeEventFilter):
    """把 WM_HOTKEY 消息转成 Qt 信号。"""

    def __init__(self, hotkey_id, callback):
        super().__init__()
        self._id = hotkey_id
        self._cb = callback

    def nativeEventFilter(self, eventType, message):
        # Windows 平台 eventType 为 b"windows_generic_MSG"
        if eventType in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
            except Exception:
                return False, 0
            if msg.message == WM_HOTKEY and int(msg.wParam) == self._id:
                self._cb()
                return True, 0
        return False, 0


class GlobalHotkey(QObject):
    """全局热键控制器。

    用法：
        hk = GlobalHotkey()
        hk.triggered.connect(show_or_focus)
        hk.register()          # 默认 Ctrl+Alt+P
        hk.unregister()        # 退出前注销
    """

    triggered = Signal()
    register_failed = Signal(str)

    def __init__(self, modifiers=MOD_CONTROL | MOD_ALT, vk=VK_CODES["P"],
                 hotkey_id: int = 0xB001, parent=None):
        super().__init__(parent)
        self._mods = modifiers
        self._vk = vk
        self._id = hotkey_id
        self._registered = False
        self._filter = _HotkeyEventFilter(self._id, self.triggered.emit)

    def register(self, modifiers=None, vk=None) -> bool:
        """注册热键；已注册则先注销旧的。返回是否成功。"""
        if modifiers is not None:
            self._mods = modifiers
        if vk is not None:
            self._vk = vk
        self.unregister()
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        app.installNativeEventFilter(self._filter)
        ok = _user32.RegisterHotKey(
            None, self._id, self._mods | MOD_NOREPEAT, self._vk)
        self._registered = bool(ok)
        if not ok:
            err = ctypes.get_last_error()
            self.register_failed.emit(
                f"热键注册失败（错误码 {err}），可能已被其他软件占用，"
                "请在设置中换一个组合键。")
        return self._registered

    def unregister(self):
        if not self._registered:
            return
        try:
            _user32.UnregisterHotKey(None, self._id)
        except Exception:
            pass
        self._registered = False
        try:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._filter)
        except Exception:
            pass

    @property
    def is_registered(self) -> bool:
        return self._registered

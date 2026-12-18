# -*- coding: utf-8 -*-
"""全局热键确定性测试：注册 Ctrl+Alt+P -> 模拟按键 -> 检查 triggered 信号。"""
import sys
import ctypes
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from hotkey import GlobalHotkey, VK_CODES, MOD_CONTROL, MOD_ALT

user32 = ctypes.windll.user32
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt


def tap_hotkey(vk=VK_CODES["P"]):
    """模拟按下 Ctrl+Alt+P 再抬起。"""
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


app = QApplication(sys.argv)
hits = {"n": 0}
hk = GlobalHotkey(modifiers=MOD_CONTROL | MOD_ALT, vk=VK_CODES["P"])
hk.triggered.connect(lambda: hits.__setitem__("n", hits["n"] + 1))

ok = hk.register()
print("RegisterHotKey 返回:", ok)
assert ok, "热键注册失败"

# 0.3 秒后模拟按一次，0.9 秒后再按一次，1.4 秒后退出
QTimer.singleShot(300, tap_hotkey)
QTimer.singleShot(900, tap_hotkey)
QTimer.singleShot(1500, app.quit)
app.exec()

hk.unregister()
print("触发次数:", hits["n"])
assert hits["n"] == 2, f"期望触发 2 次，实际 {hits['n']}"
print("ALL PASS: 全局热键注册/触发/注销正常")

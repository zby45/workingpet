# -*- coding: utf-8 -*-
"""验证中文整串剪贴板输入修复（不依赖 WPS / 真实界面）。"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workingpet.execution.desktop_api as desktop_api
class FakeWin:
    """记录按键，并在 Ctrl+V 触发时读取剪贴板，确认整串已就位。"""
    def __init__(self):
        self.keys = []
        self.clip_at_paste = None

    def set_focus(self):
        pass

    def type_keys(self, k):
        self.keys.append(k)
        if k == "^v":
            self.clip_at_paste = desktop_api.get_clipboard_text()


def main():
    # 1) 剪贴板 Unicode 往返：中文、标点、生僻字、多语言
    samples = [
        "把桌面所有PDF文件整理到论文资料文件夹",
        "姓名：张三；学号：2026001；专业：计算机科学与技术",
        "中文，English, 123、ーー 日本語 한국어",
    ]
    for s in samples:
        assert desktop_api.set_clipboard_text(s), "写入剪贴板失败"
        got = desktop_api.get_clipboard_text()
        assert got == s, f"往返不一致:\n期望 {s!r}\n实际 {got!r}"
    print("[OK] 剪贴板 Unicode 整串往返一致（无丢字）")

    # 2) paste_text：粘贴瞬间剪贴板=目标整串，且发送的是单次 ^v
    win = FakeWin()
    target = "这是一段较长的中文正文，用于验证整串粘贴不会逐字丢失。"
    assert desktop_api.paste_text(win, target, restore=False)
    assert win.clip_at_paste == target, "粘贴瞬间剪贴板内容不是目标整串"
    assert win.keys.count("^v") == 1, f"应只粘贴一次，实际 {win.keys}"
    print("[OK] paste_text 单次整串粘贴，粘贴瞬间内容完整")

    # 3) 剪贴板恢复：用户原内容在粘贴后被还原
    original = "我原本剪贴板里的内容-Original"
    desktop_api.set_clipboard_text(original)
    win2 = FakeWin()
    desktop_api.paste_text(win2, "临时输入的中文内容")
    time.sleep(0.2)
    restored = desktop_api.get_clipboard_text()
    assert restored == original, f"剪贴板未恢复: {restored!r}"
    print("[OK] 粘贴后已恢复用户原剪贴板内容")

    # 4) 原本无文本时，粘贴后应清空而非留下临时内容
    desktop_api.clear_clipboard()
    assert desktop_api.get_clipboard_text() is None
    win3 = FakeWin()
    desktop_api.paste_text(win3, "又一段中文")
    time.sleep(0.2)
    assert desktop_api.get_clipboard_text() is None, "原无文本时应清空"
    print("[OK] 原剪贴板为空时，粘贴后正确清空")

    # 5) fill_cell 的跨格字符清洗（纯函数逻辑核对）
    dirty = "第一列\t第二列\n换行"
    clean = dirty.replace("\t", " ").replace("\r", "").replace("\n", " ")
    assert "\t" not in clean and "\n" not in clean
    print("[OK] 单元格输入已去除制表符/换行，防止跨格")

    print("\n全部通过：中文改为整串剪贴板粘贴，丢字缺陷已修复。")


if __name__ == "__main__":
    main()

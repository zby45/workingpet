# -*- coding: utf-8 -*-
"""PetCharacter 程序化轻动画控件测试（offscreen，不依赖 OpenGL）。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "pet_shell"))

from PySide6.QtGui import QPixmap, QColor
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from pet_character import PetCharacter
from emotion import IDLE, THINKING, WAITING, WORKING, HAPPY, SAD
from workingpet.core.app_paths import PET_PNG

app = QApplication.instance() or QApplication(sys.argv)
fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


base = QPixmap(str(PET_PNG))
check("底图加载成功", not base.isNull() and base.width() > 0)

w = PetCharacter(base, None)
check("无闭眼贴图时 has_blink=False", w.has_blink is False)
check("几何在底图四周留出变换余量",
      w.width() == base.width() + 2 * PetCharacter.MARGIN_X
      and w.height() == base.height() + PetCharacter.MARGIN_TOP)
check("初始状态为 IDLE", w.state == IDLE)
check("初始帧已生成且非空", not w._frames["open"].isNull())

# 各状态切换都不应崩溃，并刷新帧
for emo in (THINKING, WAITING, WORKING, HAPPY, SAD, IDLE):
    w.set_state(emo)
check("六种情绪状态切换安全", w.state == IDLE)
check("重复设置同一状态安全", (w.set_state(IDLE) is None))

# 说话开关
check("set_speaking(True/False) 安全",
      (w.set_speaking(True) is None and w.speaking is True
       and w.set_speaking(False) is None and w.speaking is False))

# hop / shake 结束后必须触发 after 回调
hop_done = {"v": False}
shake_done = {"v": False}
w.hop(after=lambda: hop_done.__setitem__("v", True))
QTest.qWait(650)
check("hop 特效结束并回调", hop_done["v"] is True and w._fx is None)
w.shake(after=lambda: shake_done.__setitem__("v", True))
QTest.qWait(700)
check("shake 特效结束并回调", shake_done["v"] is True and w._fx is None)

# 确实绘制出了不透明的角色像素
w.set_state(IDLE)
QTest.qWait(120)
grab = w.grab().toImage()
opaque = 0
for y in range(0, grab.height(), 6):
    for x in range(0, grab.width(), 6):
        if QColor(grab.pixel(x, y)).alpha() > 40:
            opaque += 1
check("画面中存在角色不透明像素", opaque > 50)

# 提供同尺寸闭眼贴图时自动启用眨眼
blink = QPixmap(base.size())
blink.fill(QColor(0, 0, 0, 0))
w2 = PetCharacter(base, blink)
check("提供闭眼贴图后 has_blink=True", w2.has_blink is True)
check("闭眼帧已生成", "blink" in w2._frames)
w2.shutdown()

# 尺寸不一致的闭眼贴图会被缩放对齐，不崩
blink_big = QPixmap(base.width() + 20, base.height() + 20)
blink_big.fill(QColor(0, 0, 0, 0))
w3 = PetCharacter(base, blink_big)
check("尺寸不一致闭眼贴图被安全对齐", w3.has_blink is True)
w3.shutdown()
w.shutdown()

print()
print("失败数:", len(fails))
sys.exit(1 if fails else 0)

# -*- coding: utf-8 -*-
"""F1 表情渲染离屏测试（QT_QPA_PLATFORM=offscreen）。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pet_shell"))

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtGui import QPixmap, QPainter, QColor  # noqa: E402
from PySide6.QtCore import Qt, QPointF  # noqa: E402

from emotion_face import render_face  # noqa: E402
from emotion import IDLE, THINKING, WAITING, WORKING, HAPPY, SAD  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def make_base(w=140, h=200):
    """构造一个角色只占左下区域的透明立绘，右上保持透明用于检测徽章。"""
    pix = QPixmap(w, h)
    pix.fill(Qt.transparent)
    pt = QPainter(pix)
    pt.setBrush(QColor(90, 140, 220))
    pt.setPen(Qt.NoPen)
    pt.drawEllipse(QPointF(w * 0.35, h * 0.72), w * 0.28, h * 0.26)  # 身体
    pt.drawEllipse(QPointF(w * 0.35, h * 0.30), w * 0.20, h * 0.16)  # 头
    pt.end()
    return pix


def alpha_at(pix, x, y):
    img = pix.toImage()
    return (img.pixelColor(x, y).alpha() > 0)


base = make_base()
W, H = base.width(), base.height()

# 渲染前右上角应为透明
check("基线：右上角初始透明", not alpha_at(base, W - 4, 4))

for emo in (IDLE, THINKING, WAITING, WORKING, HAPPY, SAD):
    out = render_face(base, emo)
    check(f"{emo} 渲染不崩且尺寸一致",
          out.width() == W and out.height() == H and not out.isNull())

# 有徽章的情绪：右上角应出现不透明徽章像素
for emo in (THINKING, WAITING, WORKING, HAPPY, SAD):
    out = render_face(base, emo)
    check(f"{emo} 右上角出现徽章", alpha_at(out, W - 16, 16))

# IDLE 不应加徽章
idle_out = render_face(base, IDLE)
check("IDLE 右上角保持透明（无徽章）", not alpha_at(idle_out, W - 16, 16))

# 原图不被修改（render 不改 base）
check("渲染不改原图", not alpha_at(base, W - 16, 16))

# 空 pixmap 安全
empty = render_face(QPixmap(0, 0), THINKING)
check("空图安全", empty.isNull())

print()
print("失败数:", len(fails))
sys.exit(1 if fails else 0)

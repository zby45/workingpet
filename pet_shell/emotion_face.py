# -*- coding: utf-8 -*-
"""程序化表情渲染：在角色立绘上叠加情绪色调与状态徽章。

不依赖多张美术素材、不需要定位五官——对任意立绘都通用：
- 淡色蒙版只作用于角色不透明像素（用 mask 裁剪），表达整体情绪；
- 右上角几何“状态徽章”表达当前状态（思考?/等待!/忙碌点/成功对勾/失败叉）。
"""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPixmap, QPainter, QColor, QPen, QBrush, QFont, QRegion

from emotion import IDLE, THINKING, WAITING, WORKING, HAPPY, SAD

# 每种情绪：徽章底色 / 符号类型 / 整图淡染蒙版色（None=不染色）
_STYLE = {
    THINKING: (QColor(64, 120, 220), "question", QColor(120, 160, 240, 26)),
    WAITING: (QColor(138, 92, 214), "bang", None),
    WORKING: (QColor(238, 150, 36), "dots", None),
    HAPPY: (QColor(52, 168, 96), "check", QColor(250, 200, 90, 30)),
    SAD: (QColor(214, 78, 78), "cross", QColor(120, 120, 130, 34)),
}


def render_face(base: QPixmap, emotion: str) -> QPixmap:
    """返回叠加了情绪表现的新 QPixmap（不改原图）。IDLE 返回原图副本。"""
    canvas = QPixmap(base)
    pw, ph = canvas.width(), canvas.height()
    if pw == 0 or ph == 0 or emotion == IDLE:
        return canvas

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.Antialiasing, True)
    try:
        style = _STYLE.get(emotion)
        if style is None:
            return canvas
        badge_color, glyph, tint = style

        # 1) 情绪淡染：只染角色不透明像素，避免出现矩形色块
        if tint is not None:
            painter.save()
            painter.setClipRegion(QRegion(base.mask()))
            painter.fillRect(0, 0, pw, ph, tint)
            painter.restore()

        # 2) 右上角状态徽章
        r = max(13, int(min(pw, ph) * 0.16))
        cx, cy = pw - r - 3, r + 3
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(badge_color))
        painter.drawEllipse(QPointF(cx, cy), r, r)
        # 白色细边
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 2))
        painter.drawEllipse(QPointF(cx, cy), r - 1, r - 1)

        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.setBrush(QBrush(QColor(255, 255, 255)))
        line_pen = QPen(QColor(255, 255, 255), max(3, r * 0.2),
                        Qt.SolidLine, Qt.RoundCap)
        if glyph == "question":
            # 几何问号：近整圆弧（底部留口）+ 小竖 + 点，不依赖字体
            painter.setPen(line_pen)
            arc = QRectF(cx - r * 0.42, cy - r * 0.48, r * 0.84, r * 0.8)
            painter.drawArc(arc, int(-20 * 16), int(260 * 16))
            painter.drawLine(QPointF(cx, cy + r * 0.02),
                             QPointF(cx, cy + r * 0.2))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(255, 255, 255)))
            painter.drawEllipse(QPointF(cx, cy + r * 0.42), r * 0.12, r * 0.12)
        elif glyph == "bang":
            # 几何叹号：圆头竖线 + 点
            painter.setPen(line_pen)
            painter.drawLine(QPointF(cx, cy - r * 0.46),
                             QPointF(cx, cy + r * 0.12))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(255, 255, 255)))
            painter.drawEllipse(QPointF(cx, cy + r * 0.42), r * 0.12, r * 0.12)
        elif glyph == "dots":
            gap = r * 0.55
            for i in (-1, 0, 1):
                painter.drawEllipse(QPointF(cx + i * gap, cy), r * 0.16, r * 0.16)
        elif glyph == "check":
            pen = QPen(QColor(255, 255, 255), max(3, r * 0.22),
                       Qt.SolidLine, Qt.RoundCap)
            painter.setPen(pen)
            painter.drawLine(QPointF(cx - r * 0.45, cy + r * 0.05),
                             QPointF(cx - r * 0.1, cy + r * 0.4))
            painter.drawLine(QPointF(cx - r * 0.1, cy + r * 0.4),
                             QPointF(cx + r * 0.5, cy - r * 0.35))
        elif glyph == "cross":
            pen = QPen(QColor(255, 255, 255), max(3, r * 0.2),
                       Qt.SolidLine, Qt.RoundCap)
            painter.setPen(pen)
            d = r * 0.42
            painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
            painter.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))
    finally:
        painter.end()
    return canvas

# -*- coding: utf-8 -*-
"""原形象（静态 PNG）程序化轻动画控件。

不依赖 Live2D / Cubism，也不需要分层原画：直接用 QPainter 对整张立绘做
平滑的二维变换，让原来的男孩“活起来”，形象像素 100% 不变。

围绕“脚底中心”做锚点，呼吸 / 摇摆 / 点头时脚不会打滑：
  · 呼吸：周期性轻微缩放 + 上下起伏；
  · 待机：身体缓慢左右轻摆；
  · 思考：更明显的左右“张望”；
  · 等待：固定微微歪头；
  · 干活：较快、有节奏的起伏（像在动手）；
  · 说话：叠加小幅点头节奏；
  · 开心：一次挤压—拉伸的卡通跳（hop）；
  · 失败：垂头（缩小下沉 + 侧倾）配合衰减摇头（shake）。

眨眼为可选增强：在 assets 目录放一张与 pet.png 同姿势、同尺寸的透明
闭眼图 pet_blink.png，即自动随机眨眼；没有该文件时不做任何眼部处理，
绝不会在原图上乱画导致穿帮。

情绪徽章仍由 emotion_face.render_face 叠加，随整体一起变换。
"""
import math
import random
import time

from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from emotion import IDLE, THINKING, WAITING, WORKING, HAPPY, SAD
from emotion_face import render_face

# 每种状态的运动参数：
#   T 呼吸周期(秒)  ba 呼吸缩放幅度  bob 呼吸上下幅度(px)
#   sway 摇摆角度(度) swayT 摇摆周期(秒)  fix 固定倾角(度)
#   base_sy 纵向基线(难过时略缩小)  dy0 纵向基线偏移(px)
_PROFILE = {
    IDLE:     dict(T=2.6, ba=0.018, bob=1.6, sway=1.3, swayT=3.4,
                   fix=0.0, base_sy=1.00, dy0=0.0),
    THINKING: dict(T=2.1, ba=0.012, bob=1.0, sway=2.6, swayT=2.2,
                   fix=0.0, base_sy=1.00, dy0=0.0),
    WAITING:  dict(T=3.0, ba=0.015, bob=1.2, sway=0.0, swayT=3.0,
                   fix=4.0, base_sy=1.00, dy0=0.0),
    WORKING:  dict(T=0.72, ba=0.030, bob=4.2, sway=0.8, swayT=0.72,
                   fix=0.0, base_sy=1.00, dy0=0.0),
    HAPPY:    dict(T=1.1, ba=0.020, bob=2.0, sway=0.0, swayT=1.0,
                   fix=0.0, base_sy=1.00, dy0=0.0),
    SAD:      dict(T=3.4, ba=0.008, bob=0.6, sway=0.0, swayT=3.4,
                   fix=-4.0, base_sy=0.97, dy0=3.0),
}

HOP_MS = 420
SHAKE_MS = 460
BLINK_MS = 130


class PetCharacter(QWidget):
    MARGIN_X = 40      # 左右留给旋转 / 摇头的余量
    MARGIN_TOP = 30    # 上方留给跳起 / 呼吸的余量

    def __init__(self, base_pix: QPixmap, blink_pix: QPixmap = None,
                 parent=None):
        super().__init__(parent)
        self.base = base_pix
        self.pw = base_pix.width()
        self.ph = base_pix.height()
        self.setFixedSize(self.pw + 2 * self.MARGIN_X,
                          self.ph + self.MARGIN_TOP)
        # 鼠标事件整体穿透给父窗口，拖动 / 双击 / 右键完全沿用外壳逻辑
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

        self.state = IDLE
        self.speaking = False
        self._fx = None  # 一次性特效 dict

        self.has_blink = (blink_pix is not None and not blink_pix.isNull())
        if self.has_blink and blink_pix.size() != base_pix.size():
            blink_pix = blink_pix.scaled(
                base_pix.size(), Qt.IgnoreAspectRatio,
                Qt.SmoothTransformation)
        self.blink = blink_pix if self.has_blink else None
        self._frames = {}
        self._rebuild_frames()

        self._t0 = time.monotonic()
        self._next_blink = self._t0 + random.uniform(1.6, 4.0)
        self._blink_end = 0.0

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)  # 约 30fps

    # ---------------- 对外接口 ----------------
    def set_state(self, emo):
        if emo == self.state:
            return
        self.state = emo
        self._rebuild_frames()

    def set_speaking(self, on: bool):
        self.speaking = bool(on)

    def hop(self, after=None):
        self._fx = {"kind": "hop", "start": time.monotonic(),
                    "dur": HOP_MS / 1000.0, "after": after}

    def shake(self, after=None):
        self._fx = {"kind": "shake", "start": time.monotonic(),
                    "dur": SHAKE_MS / 1000.0, "after": after}

    def punch(self, after=None):
        """单步完成的短促轻跳（比 hop 轻、不打断正在进行的 hop/shake）。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "punch", "start": time.monotonic(),
                    "dur": 0.28, "after": after}

    def greet(self):
        """欢迎：左右轻摆两下并小跳，像打招呼。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "greet", "start": time.monotonic(), "dur": 0.9}

    def nod(self):
        """确认：快速上下点两下头。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "nod", "start": time.monotonic(), "dur": 0.5}

    def boing(self):
        """弹性蹦：水平压扁再回弹，像被逗得开心。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "boing", "start": time.monotonic(), "dur": 0.6}

    def wave_no(self):
        """摆手：被取消时左右摆两下，表示“好的不做了”。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "wave_no", "start": time.monotonic(), "dur": 0.8}

    def excited(self):
        """兴奋：连续跳两下，用于大任务一次成功。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "excited", "start": time.monotonic(), "dur": 0.8}

    def yawn(self):
        """犯困：身体慢慢下沉再轻轻回正。"""
        if self._fx is not None:
            return
        self._fx = {"kind": "yawn", "start": time.monotonic(), "dur": 1.6}

    def shutdown(self):
        self.timer.stop()

    # ---------------- 内部 ----------------
    def _rebuild_frames(self):
        self._frames["open"] = render_face(self.base, self.state)
        if self.has_blink:
            self._frames["blink"] = render_face(self.blink, self.state)

    def _tick(self):
        now = time.monotonic()
        if self.has_blink:
            if self._blink_end and now > self._blink_end:
                self._blink_end = 0.0
            elif not self._blink_end and now > self._next_blink:
                self._blink_end = now + BLINK_MS / 1000.0
                self._next_blink = now + random.uniform(2.0, 4.8)
        if self._fx is not None and now > self._fx["start"] + self._fx["dur"]:
            after = self._fx.get("after")
            self._fx = None
            if after is not None:
                after()
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if not self.timer.isActive():
            self.timer.start(33)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    def paintEvent(self, _e):
        now = time.monotonic()
        tau = now - self._t0
        p = _PROFILE.get(self.state, _PROFILE[IDLE])

        breath = math.sin(2.0 * math.pi * tau / p["T"])
        sy = p["base_sy"] * (1.0 + p["ba"] * breath)
        sx = 1.0 - p["ba"] * 0.6 * breath
        dy = p["dy0"] + p["bob"] * breath
        angle = p["fix"] + p["sway"] * math.sin(
            2.0 * math.pi * tau / p["swayT"])

        # 说话：叠加小幅点头节奏
        if self.speaking:
            sp = math.sin(2.0 * math.pi * tau * 2.6)
            dy += 2.0 * sp
            sy *= 1.0 + 0.008 * sp

        # 一次性特效
        if self._fx is not None:
            f = self._fx
            prog = min(1.0, max(0.0, (now - f["start"]) / f["dur"]))
            if f["kind"] == "hop":
                dy += -22.0 * math.sin(math.pi * prog)
                k = 0.06 * math.sin(2.0 * math.pi * prog)
                sy *= 1.0 + k
                sx *= 1.0 - k
            elif f["kind"] == "punch":
                dy += -9.0 * math.sin(math.pi * prog)
            elif f["kind"] == "greet":
                angle += 5.0 * math.sin(2.0 * math.pi * prog * 2.0)
                dy += -6.0 * math.sin(math.pi * prog)
            elif f["kind"] == "nod":
                dy += -5.0 * abs(math.sin(2.0 * math.pi * prog * 2.0))
                sy *= 1.0 + 0.01 * math.sin(2.0 * math.pi * prog * 2.0)
            elif f["kind"] == "boing":
                k = math.sin(math.pi * prog)
                sx *= 1.0 - 0.14 * k
                sy *= 1.0 + 0.06 * k
                dy += -4.0 * k
            elif f["kind"] == "wave_no":
                angle += 7.0 * math.sin(2.0 * math.pi * prog * 2.0)
                dy += -4.0 * math.sin(math.pi * prog)
            elif f["kind"] == "excited":
                dy += -18.0 * abs(math.sin(2.0 * math.pi * prog))
            elif f["kind"] == "yawn":
                k = math.sin(math.pi * prog)
                sy *= 1.0 - 0.05 * k
                dy += 9.0 * k
                angle += 2.0 * math.sin(math.pi * prog)
            else:  # shake：衰减摇头
                angle += 8.0 * math.sin(2.0 * math.pi * prog * 3.0) \
                    * (1.0 - prog)

        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.translate(self.width() / 2.0,
                              self.height() + dy)   # 锚点：脚底中心
            painter.rotate(angle)
            painter.scale(sx, sy)
            use_blink = self.has_blink and self._blink_end > 0
            frame = self._frames["blink"] if use_blink \
                else self._frames["open"]
            painter.drawPixmap(QPointF(-self.pw / 2.0, -self.ph), frame)
        finally:
            painter.end()

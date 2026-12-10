"""森林小屋 + 团团：只用缓慢出现、呼吸、开心跳三种动画。

全部用 QPainter 程序绘制，不依赖美术资源；颜色低饱和，避免强刺激。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

CREAM = QColor("#FBF6EA")
INK = QColor("#4A3B2A")
GREEN_DARK = QColor("#5F8A63")
GREEN = QColor("#7FA980")
GREEN_LIGHT = QColor("#A9C99B")
WOOD = QColor("#C89B6A")
WOOD_DARK = QColor("#A9764F")
BODY = QColor("#F3C77B")
BODY_LINE = QColor("#D9A85F")
BLUSH = QColor(238, 150, 130, 80)
ACCENT = QColor("#E6B96A")


class ForestScene(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "idle"
        self.reduce_motion = False
        self.phase = 0.0
        self.mode_started = time.monotonic()
        self.appear_started = 0.0
        self.happy_started = 0.0
        self.happy_until = 0.0
        self.glow_until = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.setMinimumHeight(280)

    # ------------------------------------------------------------ 控制
    def set_mode(self, mode: str) -> None:
        now = time.monotonic()
        if mode in ("cards_keep", "subtitle_flash"):
            return
        if mode in ("hint_glow", "help_glow"):
            self.glow_until = now + 1.2
            self.mode = "breathe"
            self.update()
            return
        if mode == "appear":
            self.appear_started = now
        elif mode == "happy":
            self.happy_started = now
            self.happy_until = now + 1.3
        self.mode = mode
        self.mode_started = now
        self.update()

    def set_reduce_motion(self, reduce_motion: bool) -> None:
        self.reduce_motion = bool(reduce_motion)
        if self.reduce_motion:
            self.phase = 0.0
        self.update()

    # ------------------------------------------------------------ 动画
    def _tick(self) -> None:
        if not self.reduce_motion:
            self.phase += 0.055
        # 开心跳结束后自动回到呼吸，避免一直跳动
        if self.mode == "happy" and time.monotonic() > self.happy_until + 0.4:
            self.mode = "breathe"
        self.update()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w = max(1, self.width())
        h = max(1, self.height())
        self._paint_background(painter, w, h)
        self._paint_trees(painter, w, h)
        self._paint_hut(painter, w, h)
        if self.mode == "stub":
            self._paint_basket(painter, w, h, 1.0)
        elif self.mode == "transition":
            t = min(1.0, max(0.0, (time.monotonic() - self.mode_started) / 0.9))
            self._paint_tuantuan(painter, w, h, alpha=1.0 - 0.65 * t)
            self._paint_basket(painter, w, h, t)
        else:
            self._paint_tuantuan(painter, w, h)
        # 前景草地
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#CFE3BB"))
        painter.drawEllipse(QRectF(-w * 0.1, h * 0.88, w * 0.55, h * 0.25))
        painter.drawEllipse(QRectF(w * 0.62, h * 0.90, w * 0.55, h * 0.22))
        painter.end()

    def _paint_background(self, painter: QPainter, w: int, h: int) -> None:
        gradient = QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, QColor("#EAF4E4"))
        gradient.setColorAt(0.65, QColor("#F7F3E3"))
        gradient.setColorAt(1.0, QColor("#FBF6EA"))
        painter.fillRect(self.rect(), gradient)

        # 太阳
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(250, 226, 160, 170))
        sun_r = h * 0.075
        painter.drawEllipse(QPointF(w * 0.84, h * 0.18), sun_r, sun_r)
        painter.setBrush(QColor(255, 240, 196, 90))
        painter.drawEllipse(QPointF(w * 0.84, h * 0.18), sun_r * 1.5, sun_r * 1.5)

        # 远山
        painter.setBrush(QColor("#D7E6C9"))
        painter.drawEllipse(QRectF(-w * 0.15, h * 0.55, w * 0.75, h * 0.52))
        painter.setBrush(QColor("#C7DCB8"))
        painter.drawEllipse(QRectF(w * 0.42, h * 0.60, w * 0.85, h * 0.48))
        # 草地
        painter.setBrush(QColor("#DDEBCF"))
        painter.drawRect(QRectF(0, h * 0.72, w, h * 0.28))

    def _paint_trees(self, painter: QPainter, w: int, h: int) -> None:
        self._tree(painter, w * 0.08, h * 0.78, h * 0.30)
        self._tree(painter, w * 0.17, h * 0.80, h * 0.22)
        self._tree(painter, w * 0.93, h * 0.80, h * 0.26)
        self._tree(painter, w * 0.82, h * 0.82, h * 0.18)

    def _tree(self, painter: QPainter, x: float, base_y: float, size: float) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(WOOD_DARK)
        painter.drawRoundedRect(QRectF(x - size * 0.06, base_y - size * 0.45,
                                      size * 0.12, size * 0.45), 3, 3)
        painter.setBrush(GREEN_DARK)
        painter.drawEllipse(QRectF(x - size * 0.34, base_y - size * 0.95,
                                   size * 0.68, size * 0.60))
        painter.setBrush(GREEN)
        painter.drawEllipse(QRectF(x - size * 0.42, base_y - size * 0.75,
                                   size * 0.84, size * 0.50))
        painter.setBrush(GREEN_LIGHT)
        painter.drawEllipse(QRectF(x - size * 0.26, base_y - size * 1.02,
                                   size * 0.52, size * 0.40))

    def _paint_hut(self, painter: QPainter, w: int, h: int) -> None:
        hw = w * 0.19
        hh = h * 0.27
        hx = w * 0.20
        hy = h * 0.72 - hh
        body = QRectF(hx, hy, hw, hh)
        painter.setPen(QPen(QColor("#B98A5E"), 4))
        painter.setBrush(QColor("#E8C79A"))
        painter.drawRoundedRect(body, 10, 10)

        roof = QPolygonF([
            QPointF(hx - hw * 0.12, hy + 4),
            QPointF(hx + hw * 1.12, hy + 4),
            QPointF(hx + hw * 0.50, hy - hh * 0.62),
        ])
        painter.setBrush(QColor("#C08A5A"))
        painter.setPen(QPen(QColor("#9E6C42"), 4))
        painter.drawPolygon(roof)

        # 门
        door = QRectF(hx + hw * 0.38, hy + hh * 0.46, hw * 0.24, hh * 0.54)
        painter.setBrush(QColor("#A9764F"))
        painter.setPen(QPen(QColor("#8B5E3C"), 3))
        painter.drawRoundedRect(door, 6, 6)
        painter.setBrush(ACCENT)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(door.right() - hw * 0.05, door.center().y()), 3, 3)

        # 窗
        win = QRectF(hx + hw * 0.10, hy + hh * 0.20, hw * 0.20, hh * 0.28)
        painter.setBrush(QColor("#F7E7B0"))
        painter.setPen(QPen(QColor("#B98A5E"), 3))
        painter.drawRoundedRect(win, 4, 4)
        painter.setPen(QPen(QColor("#B98A5E"), 2))
        painter.drawLine(win.center().x(), win.top(), win.center().x(), win.bottom())
        painter.drawLine(win.left(), win.center().y(), win.right(), win.center().y())

        # 烟囱
        chimney = QRectF(hx + hw * 0.72, hy - hh * 0.48, hw * 0.10, hh * 0.30)
        painter.setBrush(QColor("#B98A5E"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(chimney, 3, 3)

    def _paint_tuantuan(self, painter: QPainter, w: int, h: int,
                        alpha: float = 1.0) -> None:
        now = time.monotonic()
        s = min(w, h) * 0.42
        cx = w * 0.63
        cy = h * 0.56
        scale = 1.0
        offset_x = 0.0
        offset_y = 0.0

        if self.mode == "appear" and not self.reduce_motion:
            t = (now - self.appear_started) / 1.15
            if t < 1.0:
                t = max(0.0, t)
                alpha *= t
                scale = 0.78 + 0.22 * t
                offset_x = -w * 0.10 * (1.0 - t)
                offset_y = h * 0.03 * (1.0 - t)
        if self.mode == "happy" and now < self.happy_until and not self.reduce_motion:
            t = now - self.happy_started
            jump = math.sin(math.pi * min(1.0, t / 0.65))
            offset_y -= 18.0 * jump
            scale += 0.025 * jump
        if self.mode in ("breathe", "idle", "cards_in", "hint_glow", "help_glow") and not self.reduce_motion:
            scale += 0.014 * math.sin(self.phase)
        if now < self.glow_until:
            self._paint_glow(painter, cx + offset_x, cy + offset_y, s, now)

        painter.save()
        painter.setOpacity(max(0.0, min(1.0, alpha)))
        painter.translate(cx + offset_x, cy + offset_y)
        painter.scale(scale, scale)
        painter.translate(-(cx + offset_x), -(cy + offset_y))

        ears_y = cy - s * 0.58
        painter.setBrush(BODY)
        painter.setPen(QPen(BODY_LINE, max(3.0, s * 0.035)))
        painter.drawEllipse(QRectF(cx - s * 0.62, ears_y, s * 0.40, s * 0.46))
        painter.drawEllipse(QRectF(cx + s * 0.22, ears_y, s * 0.40, s * 0.46))
        painter.setBrush(QColor("#F7DDA8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - s * 0.55, ears_y + s * 0.08, s * 0.26, s * 0.30))
        painter.drawEllipse(QRectF(cx + s * 0.29, ears_y + s * 0.08, s * 0.26, s * 0.30))

        # 脸
        painter.setBrush(BODY)
        painter.setPen(QPen(BODY_LINE, max(3.0, s * 0.035)))
        painter.drawEllipse(QRectF(cx - s * 0.58, cy - s * 0.46, s * 1.16, s * 0.96))

        # 眼睛
        eye_y = cy - s * 0.10
        eye_dx = s * 0.21
        painter.setBrush(INK)
        painter.setPen(Qt.PenStyle.NoPen)
        if self.mode in ("rest", "end"):
            painter.setPen(QPen(INK, max(3.0, s * 0.028),
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(QRectF(cx - eye_dx - s * 0.07, eye_y - s * 0.02,
                                   s * 0.14, s * 0.09), 200 * 16, 140 * 16)
            painter.drawArc(QRectF(cx + eye_dx - s * 0.07, eye_y - s * 0.02,
                                   s * 0.14, s * 0.09), 200 * 16, 140 * 16)
        else:
            painter.drawEllipse(QPointF(cx - eye_dx, eye_y), s * 0.045, s * 0.055)
            painter.drawEllipse(QPointF(cx + eye_dx, eye_y), s * 0.045, s * 0.055)

        # 腮红
        painter.setBrush(BLUSH)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx - s * 0.34, cy + s * 0.12), s * 0.09, s * 0.055)
        painter.drawEllipse(QPointF(cx + s * 0.34, cy + s * 0.12), s * 0.09, s * 0.055)

        # 嘴巴
        painter.setPen(QPen(INK, max(3.0, s * 0.028),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.mode == "happy":
            painter.drawArc(QRectF(cx - s * 0.18, cy - s * 0.01, s * 0.36, s * 0.24),
                            200 * 16, 140 * 16)
        else:
            painter.drawArc(QRectF(cx - s * 0.12, cy + s * 0.03, s * 0.24, s * 0.16),
                            200 * 16, 140 * 16)

        # 开心时的小星星
        if self.mode == "happy":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 220, 130, 220))
            for angle, dist, size in ((-2.4, 0.9, 0.05), (-0.5, 1.0, 0.04), (2.6, 0.85, 0.045)):
                sx = cx + math.cos(angle) * s * dist
                sy = cy + math.sin(angle) * s * dist * 0.7
                self._star(painter, sx, sy, s * size)

        painter.restore()

    def _paint_glow(self, painter: QPainter, cx: float, cy: float,
                    s: float, now: float) -> None:
        remain = max(0.0, self.glow_until - now)
        strength = min(1.0, remain / 0.6)
        painter.setPen(Qt.PenStyle.NoPen)
        for factor, alpha in ((1.15, 40), (0.95, 55), (0.75, 70)):
            painter.setBrush(QColor(255, 236, 180, int(alpha * strength)))
            painter.drawEllipse(QPointF(cx, cy), s * factor, s * factor * 0.85)

    def _paint_basket(self, painter: QPainter, w: int, h: int, alpha: float) -> None:
        painter.save()
        painter.setOpacity(max(0.0, min(1.0, alpha)))
        cx = w * 0.66
        cy = h * 0.66
        bw = w * 0.16
        bh = h * 0.16
        # 野餐布
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(240, 190, 170, 190))
        painter.drawEllipse(QRectF(cx - bw * 1.15, cy + bh * 0.55, bw * 2.3, bh * 0.55))
        # 篮子主体
        body = QPolygonF([
            QPointF(cx - bw * 0.62, cy - bh * 0.10),
            QPointF(cx + bw * 0.62, cy - bh * 0.10),
            QPointF(cx + bw * 0.46, cy + bh * 0.72),
            QPointF(cx - bw * 0.46, cy + bh * 0.72),
        ])
        painter.setBrush(QColor("#D8A96B"))
        painter.setPen(QPen(QColor("#A9764F"), 4))
        painter.drawPolygon(body)
        # 空篮子内部
        painter.setBrush(QColor("#8B5E3C"))
        painter.drawEllipse(QRectF(cx - bw * 0.58, cy - bh * 0.20, bw * 1.16, bh * 0.30))
        # 提手
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#A9764F"), max(4.0, bw * 0.05)))
        painter.drawArc(QRectF(cx - bw * 0.52, cy - bh * 0.95, bw * 1.04, bh * 1.10),
                        0, 180 * 16)
        # 编织线
        painter.setPen(QPen(QColor("#B9854F"), 2))
        for i in range(1, 4):
            y = cy + bh * 0.10 * i
            painter.drawLine(QPointF(cx - bw * 0.58 + i * 2, y),
                             QPointF(cx + bw * 0.58 - i * 2, y))
        painter.restore()

        if alpha >= 0.99:
            painter.setPen(QColor("#6B5B4A"))
            font = QFont()
            font.setPointSize(max(12, int(h * 0.035)))
            painter.setFont(font)
            painter.drawText(QRectF(cx - bw * 1.4, cy + bh * 1.15, bw * 2.8, bh * 0.6),
                             Qt.AlignmentFlag.AlignCenter, "野餐篮还空着")

    @staticmethod
    def _star(painter: QPainter, cx: float, cy: float, r: float) -> None:
        points = []
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = r if i % 2 == 0 else r * 0.42
            points.append(QPointF(cx + math.cos(angle) * radius,
                                  cy + math.sin(angle) * radius))
        painter.drawPolygon(QPolygonF(points))

"""阶段二场景：森林野餐篮 + 团团。

QPainter 程序绘制，不依赖美术资源；低饱和森林配色：
- 空野餐篮在画面中间偏左，放进去的苹果/香蕉/饼干会出现在篮口；
- 团团在右侧，只有缓慢呼吸 / 轻微开心跳 / 安静闭眼三种状态；
- 不使用闪烁、红叉、倒计时等刺激元素。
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


class PicnicScene(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items = ()
        self.mode = "basket_in"
        self.reduce_motion = False
        self.phase = 0.0
        self.mode_started = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.setMinimumHeight(280)

    # ------------------------------------------------------------ 控制
    def set_items(self, items) -> None:
        new_items = tuple(items or ())
        if new_items != self.items:
            self.items = new_items
            self.mode_started = time.monotonic()
        self.update()

    def set_mode(self, mode: str) -> None:
        if mode in ("cards_keep", "subtitle_flash", "confirm"):
            return
        if mode == "help_glow":
            self.phase = 0.0
            self.mode = "help"
        else:
            self.mode = mode or "basket_wait"
        self.mode_started = time.monotonic()
        self.update()

    def set_reduce_motion(self, reduce_motion: bool) -> None:
        self.reduce_motion = bool(reduce_motion)
        if self.reduce_motion:
            self.phase = 0.0
        self.update()

    def _tick(self) -> None:
        if not self.reduce_motion:
            self.phase += 0.05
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

        # 野餐布
        blanket = QRectF(w * 0.14, h * 0.70, w * 0.46, h * 0.16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(240, 198, 176, 210))
        painter.drawEllipse(blanket)
        painter.setBrush(QColor(250, 236, 220, 160))
        painter.drawEllipse(QRectF(blanket.center().x() - w * 0.16,
                                   blanket.center().y() - h * 0.05,
                                   w * 0.32, h * 0.10))

        self._paint_tuantuan(painter, w, h)
        self._paint_basket(painter, w, h)
        self._paint_foreground(painter, w, h)
        painter.end()

    def _paint_background(self, painter: QPainter, w: int, h: int) -> None:
        gradient = QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, QColor("#EAF4E4"))
        gradient.setColorAt(0.68, QColor("#F7F3E3"))
        gradient.setColorAt(1.0, QColor("#FBF6EA"))
        painter.fillRect(self.rect(), gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(250, 226, 160, 160))
        painter.drawEllipse(QPointF(w * 0.86, h * 0.16), h * 0.065, h * 0.065)
        painter.setBrush(QColor("#D7E6C9"))
        painter.drawEllipse(QRectF(-w * 0.12, h * 0.56, w * 0.72, h * 0.48))
        painter.setBrush(QColor("#C7DCB8"))
        painter.drawEllipse(QRectF(w * 0.46, h * 0.60, w * 0.80, h * 0.46))
        painter.setBrush(QColor("#DDEBCF"))
        painter.drawRect(QRectF(0, h * 0.72, w, h * 0.28))

    def _paint_trees(self, painter: QPainter, w: int, h: int) -> None:
        self._tree(painter, w * 0.06, h * 0.80, h * 0.30)
        self._tree(painter, w * 0.15, h * 0.82, h * 0.22)
        self._tree(painter, w * 0.95, h * 0.82, h * 0.24)
        self._tree(painter, w * 0.86, h * 0.84, h * 0.17)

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

    # ------------------------------------------------------------ 野餐篮
    def _paint_basket(self, painter: QPainter, w: int, h: int) -> None:
        now = time.monotonic()
        bw = min(w * 0.28, h * 0.46)
        bh = bw * 0.62
        cx = w * 0.38
        cy = h * 0.66
        scale = 1.0
        if self.mode == "basket_in" and not self.reduce_motion:
            t = min(1.0, (now - self.mode_started) / 0.9)
            scale = 0.86 + 0.14 * t
        if self.mode in ("basket_wait", "help") and not self.reduce_motion:
            scale += 0.006 * math.sin(self.phase)

        painter.save()
        painter.translate(cx, cy)
        painter.scale(scale, scale)
        painter.translate(-cx, -cy)

        if self.mode == "help":
            glow = 0.5 + 0.5 * math.sin(self.phase * 0.9)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 238, 190, int(50 + 35 * glow)))
            painter.drawEllipse(QPointF(cx, cy), bw * 0.86, bh * 0.76)

        # 篮底阴影
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(120, 95, 70, 45))
        painter.drawEllipse(QRectF(cx - bw * 0.58, cy + bh * 0.34,
                                   bw * 1.16, bh * 0.30))

        # 篮身
        body = QPolygonF([
            QPointF(cx - bw * 0.50, cy - bh * 0.18),
            QPointF(cx + bw * 0.50, cy - bh * 0.18),
            QPointF(cx + bw * 0.38, cy + bh * 0.48),
            QPointF(cx - bw * 0.38, cy + bh * 0.48),
        ])
        painter.setBrush(QColor("#D8A96B"))
        painter.setPen(QPen(QColor("#A9764F"), 4))
        painter.drawPolygon(body)
        # 篮口内沿
        painter.setBrush(QColor("#8B5E3C"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - bw * 0.48, cy - bh * 0.26,
                                   bw * 0.96, bh * 0.22))
        # 提手
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#A9764F"), max(4.0, bw * 0.045)))
        painter.drawArc(QRectF(cx - bw * 0.44, cy - bh * 0.78,
                               bw * 0.88, bh * 0.86), 0, 180 * 16)
        # 编织线
        painter.setPen(QPen(QColor("#B9854F"), 2))
        for i in range(1, 4):
            y = cy + bh * 0.04 * i
            painter.drawLine(QPointF(cx - bw * 0.46 + i * 2, y),
                             QPointF(cx + bw * 0.46 - i * 2, y))

        self._paint_items(painter, cx, cy, bw, bh, now)
        painter.restore()

        painter.setPen(QColor("#6B5B4A"))
        font = QFont()
        font.setPointSize(max(11, int(h * 0.026)))
        painter.setFont(font)
        label = "野餐篮" if self.items else "野餐篮还空着"
        painter.drawText(QRectF(cx - bw * 0.8, cy + bh * 0.66,
                                bw * 1.6, bh * 0.4),
                         Qt.AlignmentFlag.AlignCenter, label)

    def _paint_items(self, painter: QPainter, cx: float, cy: float,
                     bw: float, bh: float, now: float) -> None:
        if not self.items:
            return
        bounce = 0.0
        if self.mode == "item_added" and not self.reduce_motion:
            t = (now - self.mode_started) / 0.7
            if 0 < t < 1:
                bounce = -bh * 0.10 * math.sin(math.pi * t)
        slots = (
            (-bw * 0.20, bh * 0.02),
            (bw * 0.08, bh * 0.04),
            (bw * 0.32, -bh * 0.02),
        )
        for index, item in enumerate(self.items[:3]):
            dx, dy = slots[index]
            x = cx + dx
            y = cy + dy + bounce
            if item == "apple":
                self._apple(painter, x, y, bh * 0.26)
            elif item == "banana":
                self._banana(painter, x, y, bh * 0.30)
            elif item == "cookie":
                self._cookie(painter, x, y, bh * 0.22)
            else:
                self._generic_item(painter, item, x, y, bh * 0.22)

    def _generic_item(self, painter: QPainter, label: str,
                      x: float, y: float, r: float) -> None:
        """任意物品：奶白标签卡 + 中文名，不依赖美术资源。"""
        rect = QRectF(x - r, y - r * 0.72, r * 2.0, r * 1.44)
        painter.setPen(QPen(WOOD_DARK, max(2.0, r * 0.10)))
        painter.setBrush(QColor("#F7EBD8"))
        painter.drawRoundedRect(rect, r * 0.28, r * 0.28)
        font = QFont()
        font.setPointSizeF(max(7.0, r * 0.42))
        painter.setFont(font)
        painter.setPen(INK)
        text = label if len(label) <= 4 else label[:4]
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _apple(self, painter: QPainter, x: float, y: float, r: float) -> None:
        painter.setPen(QPen(QColor("#B0523F"), max(2.0, r * 0.10)))
        painter.setBrush(QColor("#D96A55"))
        painter.drawEllipse(QPointF(x, y), r, r * 0.94)
        painter.setBrush(QColor(255, 220, 200, 90))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(x - r * 0.30, y - r * 0.28), r * 0.28, r * 0.20)
        painter.setBrush(QColor("#6F9A62"))
        painter.drawEllipse(QRectF(x + r * 0.12, y - r * 1.20, r * 0.55, r * 0.30))
        painter.setPen(QPen(QColor("#7A5A3A"), max(2.0, r * 0.08)))
        painter.drawLine(QPointF(x, y - r * 0.86), QPointF(x, y - r * 1.16))

    def _banana(self, painter: QPainter, x: float, y: float, r: float) -> None:
        painter.save()
        painter.translate(x, y)
        painter.rotate(-18)
        painter.setPen(QPen(QColor("#C99A3E"), max(2.0, r * 0.10)))
        painter.setBrush(QColor("#F2CE6A"))
        path = QPainterPathFactory.crescent(-r * 0.90, -r * 0.55, r * 1.8, r * 1.1)
        painter.drawPath(path)
        painter.restore()

    def _cookie(self, painter: QPainter, x: float, y: float, r: float) -> None:
        painter.setPen(QPen(QColor("#B98A5E"), max(2.0, r * 0.10)))
        painter.setBrush(QColor("#DDBB86"))
        painter.drawEllipse(QPointF(x, y), r, r)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#8B5E3C"))
        for angle, dist in ((0.4, 0.45), (2.1, 0.55), (4.2, 0.38), (5.4, 0.55)):
            painter.drawEllipse(
                QPointF(x + math.cos(angle) * r * dist,
                        y + math.sin(angle) * r * dist),
                r * 0.12, r * 0.12)

    # ------------------------------------------------------------ 团团
    def _paint_tuantuan(self, painter: QPainter, w: int, h: int) -> None:
        s = min(w, h) * 0.32
        cx = w * 0.76
        cy = h * 0.55
        scale = 1.0
        offset_y = 0.0
        now = time.monotonic()
        if not self.reduce_motion:
            scale += 0.012 * math.sin(self.phase)
        if self.mode == "item_added" and not self.reduce_motion:
            t = (now - self.mode_started) / 0.7
            if 0 < t < 1:
                offset_y -= 10.0 * math.sin(math.pi * t)
        if self.mode == "help" and not self.reduce_motion:
            scale += 0.012 * math.sin(self.phase * 1.4 + 1.0)

        painter.save()
        painter.translate(cx, cy + offset_y)
        painter.scale(scale, scale)
        painter.translate(-cx, -(cy + offset_y))

        ears_y = cy - s * 0.58
        painter.setBrush(BODY)
        painter.setPen(QPen(BODY_LINE, max(3.0, s * 0.035)))
        painter.drawEllipse(QRectF(cx - s * 0.62, ears_y, s * 0.40, s * 0.46))
        painter.drawEllipse(QRectF(cx + s * 0.22, ears_y, s * 0.40, s * 0.46))
        painter.setBrush(QColor("#F7DDA8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - s * 0.55, ears_y + s * 0.08, s * 0.26, s * 0.30))
        painter.drawEllipse(QRectF(cx + s * 0.29, ears_y + s * 0.08, s * 0.26, s * 0.30))

        painter.setBrush(BODY)
        painter.setPen(QPen(BODY_LINE, max(3.0, s * 0.035)))
        painter.drawEllipse(QRectF(cx - s * 0.58, cy - s * 0.46, s * 1.16, s * 0.96))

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

        painter.setBrush(BLUSH)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx - s * 0.34, cy + s * 0.12), s * 0.09, s * 0.055)
        painter.drawEllipse(QPointF(cx + s * 0.34, cy + s * 0.12), s * 0.09, s * 0.055)

        painter.setPen(QPen(INK, max(3.0, s * 0.028),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.mode in ("item_added", "help"):
            painter.drawArc(QRectF(cx - s * 0.18, cy - s * 0.01, s * 0.36, s * 0.24),
                            200 * 16, 140 * 16)
        else:
            painter.drawArc(QRectF(cx - s * 0.12, cy + s * 0.03, s * 0.24, s * 0.16),
                            200 * 16, 140 * 16)
        painter.restore()

    def _paint_foreground(self, painter: QPainter, w: int, h: int) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#CFE3BB"))
        painter.drawEllipse(QRectF(-w * 0.10, h * 0.90, w * 0.52, h * 0.22))
        painter.drawEllipse(QRectF(w * 0.64, h * 0.92, w * 0.50, h * 0.20))


class QPainterPathFactory:
    """小工具：生成香蕉的新月形路径。"""

    @staticmethod
    def crescent(x: float, y: float, w: float, h: float):
        from PySide6.QtGui import QPainterPath

        path = QPainterPath()
        path.moveTo(x, y + h * 0.5)
        path.cubicTo(x + w * 0.10, y + h * 0.10,
                     x + w * 0.90, y + h * 0.10,
                     x + w, y + h * 0.5)
        path.cubicTo(x + w * 0.88, y + h * 0.66,
                     x + w * 0.14, y + h * 0.66,
                     x, y + h * 0.5)
        path.closeSubpath()
        return path

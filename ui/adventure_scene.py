"""阶段三~六共用的 QPainter 场景（不依赖美术资源）。

- 阶段三：森林地图，左/中/右三个区域 + 野餐布/树叶/小兔子；
- 阶段四：草地野餐布 + 待放区 + 团团与米米；
- 阶段五：安静的野餐布，团团和米米坐着；休息时闭眼、降低动画；
- 阶段六：完整野餐场景 + 现实延伸提示卡。

统一低饱和森林配色，不使用闪烁、红叉、倒计时。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

INK = QColor("#4A3B2A")
GREEN_DARK = QColor("#5F8A63")
GREEN = QColor("#7FA980")
GREEN_LIGHT = QColor("#A9C99B")
WOOD = QColor("#C89B6A")
WOOD_DARK = QColor("#A9764F")
BODY = QColor("#F3C77B")
BODY_LINE = QColor("#D9A85F")
MIMI = QColor("#F4E3EA")
MIMI_LINE = QColor("#D8BCC8")
BLUSH = QColor(238, 150, 130, 80)
ACCENT = QColor("#E6B96A")

STAGE_TITLES = {
    "S3": "森林地图",
    "S4": "一起布置野餐",
    "S5": "现在，你想怎样？",
    "S6": "彩虹野餐",
}


class AdventureScene(QWidget):
    def __init__(self, stage_id: str = "S3", parent=None):
        super().__init__(parent)
        self.stage_id = stage_id
        self.mode = "map_in"
        self.items = ()
        self.placed = ()
        self.highlight = ""
        self.extension = None
        self.calm = False
        self.reduce_motion = False
        self.phase = 0.0
        self.mode_started = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.setMinimumHeight(280)

    # ------------------------------------------------------------ 控制
    def set_stage(self, stage_id: str) -> None:
        if stage_id != self.stage_id:
            self.stage_id = stage_id
            self.mode_started = time.monotonic()
        self.update()

    def set_data(self, items=(), placed=()) -> None:
        new_items = tuple(items or ())
        new_placed = tuple(placed or ())
        if new_items != self.items or new_placed != self.placed:
            self.items = new_items
            self.placed = new_placed
            self.mode_started = time.monotonic()
        self.update()

    def set_mode(self, mode: str) -> None:
        if mode in ("cards_keep", "subtitle_flash", "confirm"):
            return
        self.mode = mode or "map_in"
        self.mode_started = time.monotonic()
        self.update()

    def set_highlight(self, region: str) -> None:
        region = str(region or "")
        if region != self.highlight:
            self.highlight = region
            self.update()

    def set_extension(self, extension) -> None:
        self.extension = extension
        self.update()

    def set_calm(self, calm: bool) -> None:
        self.calm = bool(calm)
        if self.calm:
            self.phase = 0.0
        self.update()

    def set_reduce_motion(self, reduce_motion: bool) -> None:
        self.reduce_motion = bool(reduce_motion)
        self.update()

    def _tick(self) -> None:
        if not self.reduce_motion and not self.calm:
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
        if self.stage_id == "S3":
            self._paint_map(painter, w, h)
        elif self.stage_id == "S4":
            self._paint_coop(painter, w, h)
        elif self.stage_id == "S5":
            self._paint_mood(painter, w, h)
        else:
            self._paint_life(painter, w, h)
        self._paint_foreground(painter, w, h)
        painter.end()

    def _paint_background(self, painter: QPainter, w: int, h: int) -> None:
        gradient = QLinearGradient(0, 0, 0, h)
        if self.calm:
            gradient.setColorAt(0.0, QColor("#EDF2E8"))
            gradient.setColorAt(0.68, QColor("#F4F2E8"))
            gradient.setColorAt(1.0, QColor("#FAF7EF"))
        else:
            gradient.setColorAt(0.0, QColor("#EAF4E4"))
            gradient.setColorAt(0.68, QColor("#F7F3E3"))
            gradient.setColorAt(1.0, QColor("#FBF6EA"))
        painter.fillRect(self.rect(), gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(250, 226, 160, 150))
        painter.drawEllipse(QPointF(w * 0.86, h * 0.16), h * 0.065, h * 0.065)
        painter.setBrush(QColor("#D7E6C9"))
        painter.drawEllipse(QRectF(-w * 0.12, h * 0.56, w * 0.72, h * 0.48))
        painter.setBrush(QColor("#C7DCB8"))
        painter.drawEllipse(QRectF(w * 0.46, h * 0.60, w * 0.80, h * 0.46))
        painter.setBrush(QColor("#DDEBCF"))
        painter.drawRect(QRectF(0, h * 0.74, w, h * 0.26))

    def _paint_trees(self, painter: QPainter, w: int, h: int) -> None:
        self._tree(painter, w * 0.06, h * 0.82, h * 0.30)
        self._tree(painter, w * 0.15, h * 0.84, h * 0.22)
        self._tree(painter, w * 0.95, h * 0.84, h * 0.24)
        self._tree(painter, w * 0.86, h * 0.86, h * 0.17)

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

    # ------------------------------------------------------------ 阶段三地图
    def _paint_map(self, painter: QPainter, w: int, h: int) -> None:
        rect = QRectF(w * 0.08, h * 0.14, w * 0.58, h * 0.62)
        painter.setPen(QPen(WOOD_DARK, 4))
        painter.setBrush(QColor("#FBF1D9"))
        painter.drawRoundedRect(rect, 22, 22)
        painter.setPen(QPen(QColor("#D9C39B"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(10, 10, -10, -10), 16, 16)

        font = QFont()
        font.setPointSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(INK)
        painter.drawText(QRectF(rect.left(), rect.top() + 6, rect.width(), 26),
                         Qt.AlignmentFlag.AlignCenter, "森林地图")

        zones = (
            ("left", 0.18, "左边"),
            ("center", 0.50, "中间"),
            ("right", 0.82, "右边"),
        )
        zone_rects = {}
        for region, ratio, label in zones:
            cx = rect.left() + rect.width() * ratio
            cy = rect.top() + rect.height() * 0.55
            zone = QRectF(cx - rect.width() * 0.13,
                          cy - rect.height() * 0.23,
                          rect.width() * 0.26, rect.height() * 0.46)
            zone_rects[region] = zone
            highlighted = self.highlight == region
            glow = 0.0
            if highlighted and not self.reduce_motion:
                glow = 0.5 + 0.5 * math.sin(self.phase * 0.9)
            painter.setPen(QPen(GREEN_DARK if highlighted else QColor("#D9C39B"),
                                5 if highlighted else 2))
            painter.setBrush(QColor(255, 244, 205, int(150 + 60 * glow))
                             if highlighted else QColor("#FFF9EC"))
            painter.drawRoundedRect(zone, 16, 16)
            painter.setPen(QColor("#6B5B4A"))
            small = QFont()
            small.setPointSize(10)
            painter.setFont(small)
            painter.drawText(QRectF(zone.left(), zone.bottom() - 26,
                                    zone.width(), 22),
                             Qt.AlignmentFlag.AlignCenter, label)
            icon = {"left": "leaf", "center": "cloth", "right": "rabbit"}[region]
            self._paint_item(painter, icon, zone.center().x(),
                             zone.center().y() - 8, min(zone.width(), zone.height()) * 0.28)

        # 已找到的物品打勾式小标签（不是红叉/失败标记）
        if self.items:
            painter.setFont(font)
            painter.setPen(GREEN_DARK)
            names = "、".join(str(item) for item in self.items[:3])
            painter.drawText(QRectF(rect.left() + 14, rect.bottom() - 34,
                                    rect.width() - 28, 24),
                             Qt.AlignmentFlag.AlignCenter, f"已发现：{names}")

        self._paint_tuantuan(painter, w * 0.78, h * 0.52, min(w, h) * 0.30)

    # ------------------------------------------------------------ 阶段四布置
    def _paint_coop(self, painter: QPainter, w: int, h: int) -> None:
        # 待放区
        tray = QRectF(w * 0.08, h * 0.24, w * 0.20, h * 0.38)
        painter.setPen(QPen(WOOD_DARK, 3))
        painter.setBrush(QColor("#F3E6CE"))
        painter.drawRoundedRect(tray, 16, 16)
        font = QFont()
        font.setPointSize(10)
        painter.setFont(font)
        painter.setPen(QColor("#6B5B4A"))
        painter.drawText(QRectF(tray.left(), tray.bottom() - 26,
                                tray.width(), 22),
                         Qt.AlignmentFlag.AlignCenter, "待放区")
        pending = {"blanket": "cloth", "basket": "basket", "food": "food"}
        for index, item in enumerate(("blanket", "basket", "food")):
            if item in self.placed:
                continue
            self._paint_item(painter, pending[item],
                             tray.center().x(),
                             tray.top() + 44 + index * (tray.height() - 80) / 3,
                             22)

        # 野餐布轮廓 / 已放置
        blanket = QRectF(w * 0.36, h * 0.36, w * 0.40, h * 0.36)
        painter.setPen(QPen(QColor("#8FB3D9"), 4,
                            Qt.PenStyle.DashLine if not self.placed
                            else Qt.PenStyle.SolidLine))
        painter.setBrush(QColor(214, 232, 246, 150))
        painter.drawRoundedRect(blanket, 18, 18)
        labels = {"blanket": "布", "basket": "篮子", "food": "食物"}
        slots = ((0.25, 0.30), (0.50, 0.50), (0.75, 0.70))
        for index, item in enumerate(self.placed[:3]):
            fx, fy = slots[index]
            self._paint_item(painter, pending.get(item, "food"),
                             blanket.left() + blanket.width() * fx,
                             blanket.top() + blanket.height() * fy, 24,
                             label=labels.get(item, ""))
        painter.setPen(QColor("#5C6E80"))
        painter.setFont(font)
        painter.drawText(QRectF(blanket.left(), blanket.bottom() + 4,
                                blanket.width(), 24),
                         Qt.AlignmentFlag.AlignCenter,
                         "我们的野餐布" if self.placed else "一起铺野餐布")

        if self.highlight in ("left", "center", "right"):
            self._zone_marker(painter, w, h, self.highlight)
        self._paint_tuantuan(painter, w * 0.84, h * 0.55, min(w, h) * 0.28)

    def _zone_marker(self, painter: QPainter, w: int, h: int, region: str) -> None:
        ratio = {"left": 0.42, "center": 0.56, "right": 0.70}.get(region, 0.56)
        glow = 0.5 + 0.5 * math.sin(self.phase)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 226, 150, int(60 + 50 * glow)))
        painter.drawEllipse(QPointF(w * ratio, h * 0.52), 42, 42)
        painter.setPen(QPen(ACCENT, 4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(w * ratio, h * 0.52), 34, 34)

    # ------------------------------------------------------------ 阶段五心情
    def _paint_mood(self, painter: QPainter, w: int, h: int) -> None:
        blanket = QRectF(w * 0.18, h * 0.58, w * 0.46, h * 0.22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(240, 198, 176, 200))
        painter.drawEllipse(blanket)
        painter.setBrush(QColor(250, 236, 220, 150))
        painter.drawEllipse(QRectF(blanket.center().x() - w * 0.15,
                                   blanket.center().y() - h * 0.05,
                                   w * 0.30, h * 0.10))
        self._paint_tuantuan(painter, w * 0.42, h * 0.48, min(w, h) * 0.28)
        self._paint_mimi(painter, w * 0.60, h * 0.52, min(w, h) * 0.22)

        font = QFont()
        font.setPointSize(13)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(INK)
        painter.drawText(QRectF(w * 0.10, h * 0.12, w * 0.80, 32),
                         Qt.AlignmentFlag.AlignCenter,
                         "每一种选择都可以")

    # ------------------------------------------------------------ 阶段六完整野餐
    def _paint_life(self, painter: QPainter, w: int, h: int) -> None:
        blanket = QRectF(w * 0.16, h * 0.48, w * 0.56, h * 0.30)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(240, 198, 176, 220))
        painter.drawEllipse(blanket)
        painter.setBrush(QColor(250, 236, 220, 170))
        painter.drawEllipse(QRectF(blanket.center().x() - w * 0.18,
                                   blanket.center().y() - h * 0.06,
                                   w * 0.36, h * 0.12))
        # 篮子里的食物（来自前序阶段）
        basket_x = blanket.left() + blanket.width() * 0.24
        basket_y = blanket.top() + blanket.height() * 0.50
        painter.setPen(QPen(WOOD_DARK, 3))
        painter.setBrush(QColor("#D8A96B"))
        painter.drawRoundedRect(QRectF(basket_x - 34, basket_y - 20, 68, 40),
                                10, 10)
        painter.setBrush(QColor("#8B5E3C"))
        painter.drawEllipse(QRectF(basket_x - 30, basket_y - 26, 60, 16))
        for index, item in enumerate(self.items[:3]):
            self._paint_item(painter, "food", basket_x - 18 + index * 18,
                             basket_y - 36, 10, label=str(item)[:2])
        # 已布置的三块
        for index, item in enumerate(self.placed[:3]):
            self._paint_item(painter, "food",
                             blanket.left() + blanket.width() * (0.45 + 0.16 * index),
                             blanket.top() + blanket.height() * 0.62, 13,
                             label=str(item)[:2])
        self._paint_tuantuan(painter, w * 0.76, h * 0.46, min(w, h) * 0.26)
        self._paint_mimi(painter, w * 0.87, h * 0.52, min(w, h) * 0.19)

        title_font = QFont()
        title_font.setPointSize(14)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(INK)
        painter.drawText(QRectF(w * 0.10, h * 0.08, w * 0.80, 30),
                         Qt.AlignmentFlag.AlignCenter, "我们的彩虹野餐")
        if self.extension:
            label = str(self.extension.get("label") or "")
            if label:
                rect = QRectF(w * 0.30, h * 0.84, w * 0.40, h * 0.12)
                painter.setPen(QPen(ACCENT, 3))
                painter.setBrush(QColor("#FFF6DF"))
                painter.drawRoundedRect(rect, 14, 14)
                painter.setPen(INK)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)

    # ------------------------------------------------------------ 道具/角色
    def _paint_item(self, painter: QPainter, kind: str, x: float, y: float,
                    r: float, label: str = "") -> None:
        if kind == "cloth":
            painter.setPen(QPen(QColor("#6F94BD"), max(2.0, r * 0.12)))
            painter.setBrush(QColor("#9CC0E2"))
            painter.drawRoundedRect(QRectF(x - r, y - r * 0.72, r * 2, r * 1.44),
                                    r * 0.22, r * 0.22)
            painter.setPen(QPen(QColor(255, 255, 255, 120), 2))
            painter.drawLine(QPointF(x - r * 0.6, y - r * 0.2),
                             QPointF(x + r * 0.6, y - r * 0.2))
        elif kind == "leaf":
            painter.setPen(QPen(QColor("#5F8A63"), max(2.0, r * 0.12)))
            painter.setBrush(QColor("#8FBF7A"))
            painter.drawEllipse(QPointF(x, y), r, r * 0.62)
            painter.setPen(QPen(QColor("#5F8A63"), max(1.0, r * 0.10)))
            painter.drawLine(QPointF(x - r, y), QPointF(x + r, y))
        elif kind == "rabbit":
            painter.setPen(QPen(QColor("#B9A0A9"), max(2.0, r * 0.12)))
            painter.setBrush(QColor("#F1DEE6"))
            painter.drawEllipse(QPointF(x, y + r * 0.1), r * 0.8, r * 0.62)
            painter.drawEllipse(QRectF(x - r * 0.62, y - r * 0.95,
                                       r * 0.34, r * 0.75))
            painter.drawEllipse(QRectF(x + r * 0.28, y - r * 0.95,
                                       r * 0.34, r * 0.75))
        elif kind == "basket":
            painter.setPen(QPen(WOOD_DARK, max(2.0, r * 0.12)))
            painter.setBrush(QColor("#D8A96B"))
            painter.drawRoundedRect(QRectF(x - r, y - r * 0.55, r * 2, r * 1.1),
                                    r * 0.25, r * 0.25)
            painter.drawArc(QRectF(x - r * 0.8, y - r * 1.25, r * 1.6, r * 1.4),
                            0, 180 * 16)
        else:  # food / 通用物品
            painter.setPen(QPen(WOOD_DARK, max(2.0, r * 0.12)))
            painter.setBrush(QColor("#F7EBD8"))
            painter.drawEllipse(QPointF(x, y), r, r)
            if label:
                font = QFont()
                font.setPointSizeF(max(6.0, r * 0.42))
                painter.setFont(font)
                painter.setPen(INK)
                painter.drawText(QRectF(x - r, y - r, r * 2, r * 2),
                                 Qt.AlignmentFlag.AlignCenter, label)

    def _paint_tuantuan(self, painter: QPainter, cx: float, cy: float,
                        s: float) -> None:
        scale = 1.0
        if not self.reduce_motion and not self.calm:
            scale += 0.012 * math.sin(self.phase)
        painter.save()
        painter.translate(cx, cy)
        painter.scale(scale, scale)
        painter.translate(-cx, -cy)
        ears_y = cy - s * 0.58
        painter.setBrush(BODY)
        painter.setPen(QPen(BODY_LINE, max(3.0, s * 0.035)))
        painter.drawEllipse(QRectF(cx - s * 0.62, ears_y, s * 0.40, s * 0.46))
        painter.drawEllipse(QRectF(cx + s * 0.22, ears_y, s * 0.40, s * 0.46))
        painter.setBrush(BODY)
        painter.drawEllipse(QRectF(cx - s * 0.58, cy - s * 0.46, s * 1.16, s * 0.96))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(INK)
        eye_y = cy - s * 0.10
        eye_dx = s * 0.21
        if self.calm or self.mode in ("rest", "end"):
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
        painter.drawArc(QRectF(cx - s * 0.12, cy + s * 0.03, s * 0.24, s * 0.16),
                        200 * 16, 140 * 16)
        painter.restore()

    def _paint_mimi(self, painter: QPainter, cx: float, cy: float,
                    s: float) -> None:
        painter.save()
        painter.setBrush(MIMI)
        painter.setPen(QPen(MIMI_LINE, max(2.0, s * 0.04)))
        painter.drawEllipse(QRectF(cx - s * 0.42, cy - s * 0.95,
                                   s * 0.26, s * 0.50))
        painter.drawEllipse(QRectF(cx + s * 0.16, cy - s * 0.95,
                                   s * 0.26, s * 0.50))
        painter.drawEllipse(QRectF(cx - s * 0.46, cy - s * 0.40,
                                   s * 0.92, s * 0.82))
        painter.setPen(QPen(INK, max(2.0, s * 0.03),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.calm:
            painter.drawArc(QRectF(cx - s * 0.24, cy - s * 0.10, s * 0.14, s * 0.08),
                            200 * 16, 140 * 16)
            painter.drawArc(QRectF(cx + s * 0.10, cy - s * 0.10, s * 0.14, s * 0.08),
                            200 * 16, 140 * 16)
        else:
            painter.setBrush(INK)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx - s * 0.18, cy - s * 0.06),
                                s * 0.035, s * 0.045)
            painter.drawEllipse(QPointF(cx + s * 0.18, cy - s * 0.06),
                                s * 0.035, s * 0.045)
            painter.setPen(QPen(INK, max(2.0, s * 0.03),
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(QRectF(cx - s * 0.10, cy + s * 0.04,
                                   s * 0.20, s * 0.12), 200 * 16, 140 * 16)
        painter.restore()

    def _paint_foreground(self, painter: QPainter, w: int, h: int) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#CFE3BB"))
        painter.drawEllipse(QRectF(-w * 0.10, h * 0.92, w * 0.52, h * 0.22))
        painter.drawEllipse(QRectF(w * 0.64, h * 0.94, w * 0.50, h * 0.20))

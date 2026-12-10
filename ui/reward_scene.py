"""G01 奖励游戏主场景：双方手势卡、倒计时、结果、星星（QPainter 绘制）。

低刺激原则：
- 静态大色块、慢速星星呼吸（`reduce_motion` 时完全静态）；
- 不爆闪、不高频抖动、不出现失败符号；
- 所有文字都尽量短，给 3–6 岁儿童看。
"""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from services.rps_classifier import GESTURE_NAMES, PAPER, ROCK, SCISSORS, UNKNOWN

BG = "#FBF6EA"
CARD_BG = "#FFF9EC"
CHILD_COLOR = "#E6B96A"
ROBOT_COLOR = "#7FA889"
INK = "#4A3B2A"
MUTED = "#9A8975"
GREEN = "#5F8A63"
STAR = "#F2C94C"
UNKNOWN_COLOR = "#C9BBA6"


class RewardScene(QWidget):
    """不处理输入，只按控制器给的状态绘制。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(300)
        self.phase = "INTRO"
        self.child_gesture: Optional[str] = None
        self.robot_gesture: Optional[str] = None
        self.countdown: Optional[int] = None
        self.result_line = ""
        self.stars = 0
        self.show_robot = False
        self.reduce_motion = False
        self._pulse = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ------------------------------------------------------------ 状态
    def set_reduce_motion(self, reduce: bool) -> None:
        self.reduce_motion = bool(reduce)
        self.update()

    def set_state(self, phase: str, child: Optional[str] = None,
                  robot: Optional[str] = None,
                  countdown: Optional[int] = None,
                  result_line: str = "", stars: int = 0,
                  show_robot: bool = False) -> None:
        self.phase = str(phase or "INTRO")
        self.child_gesture = child
        self.robot_gesture = robot
        self.countdown = countdown
        self.result_line = result_line or ""
        self.stars = max(0, int(stars))
        self.show_robot = bool(show_robot)
        if self.reduce_motion:
            self._pulse = 0.0
        self.update()

    def _tick(self) -> None:
        if not self.reduce_motion:
            self._pulse = (self._pulse + 0.04) % (2 * math.pi)
            self.update()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(BG))

        width = self.width()
        height = self.height()
        margin = max(14, int(width * 0.03))
        gap = max(16, int(width * 0.04))
        card_w = (width - margin * 2 - gap) // 2
        card_h = max(180, int(height * 0.62))
        top = max(10, int(height * 0.08))

        left = QRectF(margin, top, card_w, card_h)
        right = QRectF(margin + card_w + gap, top, card_w, card_h)
        self._draw_card(painter, left, "你", self.child_gesture, CHILD_COLOR)
        self._draw_card(painter, right, "团团", self.robot_gesture,
                        ROBOT_COLOR, placeholder=not self.show_robot)

        # 倒计时 / 准备提示
        if self.countdown is not None and self.countdown > 0:
            painter.setPen(QColor(INK))
            font = QFont()
            font.setPointSize(max(36, int(height * 0.22)))
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             str(self.countdown))

        # 结果条
        if self.result_line:
            band = QRectF(margin, top + card_h + 12,
                          width - margin * 2,
                          max(44, int(height * 0.12)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#F3EADB"))
            painter.drawRoundedRect(band, 18, 18)
            painter.setPen(QColor(INK))
            font = QFont()
            font.setPointSize(max(20, int(height * 0.072)))
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(band, Qt.AlignmentFlag.AlignCenter,
                             self.result_line)

        # 星星：每回合一颗，只增不减
        if self.stars > 0:
            radius = 13
            total_w = self.stars * (radius * 2 + 8)
            start_x = (width - total_w) / 2 + radius
            y = height - radius - 12
            for index in range(self.stars):
                scale = 1.0
                if not self.reduce_motion:
                    scale = 1.0 + 0.06 * math.sin(self._pulse + index)
                self._draw_star(painter,
                                QPointF(start_x + index * (radius * 2 + 8), y),
                                radius * scale)

        painter.end()

    def _draw_card(self, painter: QPainter, rect: QRectF, label: str,
                   gesture: Optional[str], color: str,
                   placeholder: bool = False) -> None:
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(CARD_BG))
        painter.drawRoundedRect(rect, 26, 26)
        pen = QPen(QColor(color))
        pen.setWidth(5)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 24, 24)

        # 名字
        painter.setPen(QColor(INK))
        font = QFont()
        font.setPointSize(max(15, int(rect.height() * 0.10)))
        font.setBold(True)
        painter.setFont(font)
        name_rect = QRectF(rect.left(), rect.top() + 10, rect.width(), 30)
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, label)

        # 手势图标
        icon_rect = QRectF(rect.left() + rect.width() * 0.18,
                           rect.top() + rect.height() * 0.22,
                           rect.width() * 0.64,
                           rect.height() * 0.48)
        shown = UNKNOWN if placeholder else (gesture or UNKNOWN)
        self._draw_gesture(painter, icon_rect, shown, color)

        # 手势名
        painter.setPen(QColor(INK))
        font.setPointSize(max(18, int(rect.height() * 0.12)))
        font.setBold(True)
        painter.setFont(font)
        text_rect = QRectF(rect.left(), rect.bottom() - 58,
                           rect.width(), 46)
        if placeholder:
            text = "？"
        elif gesture is None:
            text = "等你"
        else:
            text = GESTURE_NAMES.get(shown, "？")
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _draw_gesture(self, painter: QPainter, rect: QRectF,
                      gesture: str, color: str) -> None:
        painter.save()
        pen = QPen(QColor(color))
        pen.setWidth(max(5, int(rect.width() * 0.05)))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(QColor("#F7E7C8"))
        cx = rect.center().x()
        cy = rect.center().y()
        w = rect.width()
        h = rect.height()

        if gesture == ROCK:
            body = QRectF(cx - w * 0.26, cy - h * 0.12,
                          w * 0.52, h * 0.46)
            painter.drawRoundedRect(body, w * 0.16, w * 0.16)
            for index in range(4):
                painter.drawEllipse(
                    QPointF(cx - w * 0.18 + index * w * 0.12, cy - h * 0.12),
                    w * 0.055, w * 0.055)
            painter.drawRoundedRect(
                QRectF(cx - w * 0.38, cy + h * 0.02,
                       w * 0.14, h * 0.22),
                w * 0.07, w * 0.07)
        elif gesture == PAPER:
            painter.drawRoundedRect(
                QRectF(cx - w * 0.28, cy - h * 0.10,
                       w * 0.56, h * 0.42),
                w * 0.12, w * 0.12)
            for index in range(4):
                finger = QRectF(cx - w * 0.26 + index * w * 0.14,
                                cy - h * 0.44,
                                w * 0.10, h * 0.40)
                painter.drawRoundedRect(finger, w * 0.05, w * 0.05)
            painter.drawRoundedRect(
                QRectF(cx - w * 0.42, cy - h * 0.02,
                       w * 0.14, h * 0.26),
                w * 0.07, w * 0.07)
        elif gesture == SCISSORS:
            painter.drawRoundedRect(
                QRectF(cx - w * 0.26, cy + h * 0.02,
                       w * 0.52, h * 0.36),
                w * 0.14, w * 0.14)
            painter.drawLine(QPointF(cx - w * 0.10, cy + h * 0.04),
                             QPointF(cx - w * 0.26, cy - h * 0.40))
            painter.drawLine(QPointF(cx + w * 0.10, cy + h * 0.04),
                             QPointF(cx + w * 0.26, cy - h * 0.40))
        else:
            font = QFont()
            font.setPointSize(max(26, int(h * 0.36)))
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(UNKNOWN_COLOR))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "？")
        painter.restore()

    def _draw_star(self, painter: QPainter, center: QPointF,
                   radius: float) -> None:
        path = QPainterPath()
        for index in range(10):
            angle = math.pi / 2 + index * math.pi / 5
            r = radius if index % 2 == 0 else radius * 0.45
            point = QPointF(center.x() + r * math.cos(angle),
                            center.y() - r * math.sin(angle))
            if index == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        path.closeSubpath()
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(STAR))
        painter.drawPath(path)
        painter.restore()

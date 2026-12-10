"""总目录插画：六关配图 + 「π星球」徽章。

全部用 QPainter 程序绘制，不依赖图片资源；低饱和、圆角、少细节，
和 ui/scene.py 的森林小屋保持同一套颜色与画法。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

INK = QColor("#4A3B2A")
WOOD = QColor("#C89B6A")
WOOD_DARK = QColor("#A9764F")
GREEN_DARK = QColor("#5F8A63")
GREEN = QColor("#7FA980")
GREEN_LIGHT = QColor("#A9C99B")
BODY = QColor("#F3C77B")
BODY_LIGHT = QColor("#F7D79B")
BODY_LINE = QColor("#D9A85F")
SKIN = QColor("#F2C9A2")
SKIN_LINE = QColor("#D9AE88")
ACCENT = QColor("#E6B96A")

# 每关一块底色：上、下、地面。
PALETTES = {
    1: ("#E7F2E1", "#FBF6EA", "#CFE3BB"),
    2: ("#FFF1D6", "#FBF0DF", "#E4DEC1"),
    3: ("#E2EEE6", "#F6F3E4", "#CFE0C4"),
    4: ("#F4ECDC", "#FBF4E6", "#E2D5BA"),
    5: ("#E8EEF6", "#F8F3E5", "#D8E2D4"),
    6: ("#FCEBD2", "#F4F2E2", "#D8E6C7"),
}


def _fill(painter: QPainter, color) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))


class StageArt(QWidget):
    """一张关卡插画；右上角标注「已完成 / 玩过」。"""

    def __init__(self, stage_no: int, parent=None):
        super().__init__(parent)
        self.stage_no = int(stage_no)
        self._visited = False
        self._completed = False
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_progress(self, visited: bool, completed: bool) -> None:
        self._visited = bool(visited)
        self._completed = bool(completed)
        self.update()

    # ------------------------------------------------------------ 绘制入口
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w = max(1, self.width())
        h = max(1, self.height())
        top, bottom, ground = PALETTES.get(self.stage_no, PALETTES[1])

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), 16, 16)
        painter.setClipPath(clip)
        gradient = QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, QColor(top))
        gradient.setColorAt(1.0, QColor(bottom))
        painter.fillRect(QRectF(0, 0, w, h), gradient)

        drawer = getattr(self, f"_stage{self.stage_no}", self._stage1)
        drawer(painter, w, h)

        # 地面统一收在底部，让六张卡看起来在同一片森林里。
        if self.stage_no != 6:
            _fill(painter, ground)
            painter.drawRect(QRectF(0, h * 0.82, w, h * 0.18))

        painter.setClipping(False)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#E3D3BC"), 1))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 16, 16)
        self._badge(painter, w, h)
        painter.end()

    def _badge(self, painter: QPainter, w: int, h: int) -> None:
        if not (self._completed or self._visited):
            return
        text = "已完成" if self._completed else "玩过"
        font = QFont()
        font.setPixelSize(max(11, int(h * 0.075)))
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 18
        rect = QRectF(w - width - 10, 9, width, metrics.height() + 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#EAF3E4") if self._completed
                         else QColor("#FFF1C9"))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor("#4A6B4D") if self._completed
                       else QColor("#8A6A2F"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------ 小零件
    def _sun(self, painter: QPainter, x: float, y: float, r: float) -> None:
        _fill(painter, QColor(250, 226, 160, 190))
        painter.drawEllipse(QPointF(x, y), r, r)
        _fill(painter, QColor(255, 240, 196, 80))
        painter.drawEllipse(QPointF(x, y), r * 1.6, r * 1.6)

    def _cloud(self, painter: QPainter, x: float, y: float, r: float) -> None:
        _fill(painter, QColor(255, 255, 255, 200))
        painter.drawEllipse(QRectF(x - r * 1.2, y - r * 0.55, r * 1.5, r * 1.0))
        painter.drawEllipse(QRectF(x - r * 0.2, y - r * 0.9, r * 1.7, r * 1.3))
        painter.drawEllipse(QRectF(x + r * 0.6, y - r * 0.5, r * 1.2, r * 1.0))

    def _tree(self, painter: QPainter, x: float, base: float, s: float) -> None:
        _fill(painter, WOOD_DARK)
        painter.drawRoundedRect(
            QRectF(x - s * 0.06, base - s * 0.45, s * 0.12, s * 0.45), 2, 2)
        _fill(painter, GREEN_DARK)
        painter.drawEllipse(
            QRectF(x - s * 0.34, base - s * 0.95, s * 0.68, s * 0.60))
        _fill(painter, GREEN)
        painter.drawEllipse(
            QRectF(x - s * 0.42, base - s * 0.75, s * 0.84, s * 0.50))
        _fill(painter, GREEN_LIGHT)
        painter.drawEllipse(
            QRectF(x - s * 0.26, base - s * 1.02, s * 0.52, s * 0.40))

    def _hut(self, painter: QPainter, x: float, base: float,
             w: float, h: float) -> None:
        painter.setPen(QPen(QColor("#B98A5E"), 2))
        painter.setBrush(QColor("#E8C79A"))
        painter.drawRoundedRect(QRectF(x, base - h, w, h), 6, 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#C98D63"))
        painter.drawPolygon(QPolygonF([
            QPointF(x - w * 0.12, base - h + 2),
            QPointF(x + w * 0.5, base - h - h * 0.55),
            QPointF(x + w * 1.12, base - h + 2),
        ]))
        painter.setBrush(QColor("#A9764F"))
        door_w, door_h = w * 0.30, h * 0.42
        painter.drawRoundedRect(
            QRectF(x + w * 0.35, base - door_h, door_w, door_h), 3, 3)

    def _tuantuan(self, painter: QPainter, cx: float, cy: float, r: float,
                  body=BODY, light=BODY_LIGHT, line=BODY_LINE,
                  wave: bool = False, mood: str = "happy") -> None:
        _fill(painter, line)
        painter.drawEllipse(QPointF(cx - r * 0.60, cy - r * 0.88),
                            r * 0.30, r * 0.35)
        painter.drawEllipse(QPointF(cx + r * 0.60, cy - r * 0.88),
                            r * 0.30, r * 0.35)
        _fill(painter, light)
        painter.drawEllipse(QPointF(cx, cy), r * 1.04, r * 0.96)
        _fill(painter, body)
        painter.drawEllipse(
            QRectF(cx - r * 0.94, cy - r * 0.80, r * 1.88, r * 1.60))
        # 腮红
        _fill(painter, QColor(238, 150, 130, 90))
        painter.drawEllipse(QPointF(cx - r * 0.56, cy + r * 0.18),
                            r * 0.17, r * 0.11)
        painter.drawEllipse(QPointF(cx + r * 0.56, cy + r * 0.18),
                            r * 0.17, r * 0.11)
        # 眼睛
        _fill(painter, INK)
        painter.drawEllipse(QPointF(cx - r * 0.34, cy - r * 0.08),
                            r * 0.075, r * 0.095)
        painter.drawEllipse(QPointF(cx + r * 0.34, cy - r * 0.08),
                            r * 0.075, r * 0.095)
        # 嘴
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(INK, max(1.6, r * 0.055),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if mood == "happy":
            painter.drawArc(QRectF(cx - r * 0.20, cy - r * 0.02,
                                   r * 0.40, r * 0.32), 200 * 16, 140 * 16)
        elif mood == "sad":
            painter.drawArc(QRectF(cx - r * 0.20, cy + r * 0.14,
                                   r * 0.40, r * 0.28), 20 * 16, 140 * 16)
        else:
            painter.drawLine(QPointF(cx - r * 0.16, cy + r * 0.16),
                             QPointF(cx + r * 0.16, cy + r * 0.16))
        # 手臂
        painter.setPen(QPen(line, max(2.0, r * 0.14),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if wave:
            painter.drawLine(QPointF(cx + r * 0.80, cy + r * 0.05),
                             QPointF(cx + r * 1.28, cy - r * 0.46))
            painter.drawLine(QPointF(cx - r * 0.80, cy + r * 0.18),
                             QPointF(cx - r * 1.02, cy + r * 0.52))
        else:
            painter.drawLine(QPointF(cx - r * 0.78, cy + r * 0.22),
                             QPointF(cx - r * 0.98, cy + r * 0.50))
            painter.drawLine(QPointF(cx + r * 0.78, cy + r * 0.22),
                             QPointF(cx + r * 0.98, cy + r * 0.50))

    def _basket(self, painter: QPainter, cx: float, cy: float, s: float,
                food: bool = True) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(WOOD_DARK, max(3.0, s * 0.07),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(cx - s * 0.42, cy - s * 0.70,
                               s * 0.84, s * 0.92), 0, 180 * 16)
        _fill(painter, WOOD)
        painter.drawPolygon(QPolygonF([
            QPointF(cx - s * 0.52, cy - s * 0.10),
            QPointF(cx + s * 0.52, cy - s * 0.10),
            QPointF(cx + s * 0.40, cy + s * 0.46),
            QPointF(cx - s * 0.40, cy + s * 0.46),
        ]))
        _fill(painter, WOOD_DARK)
        painter.drawRoundedRect(
            QRectF(cx - s * 0.58, cy - s * 0.22, s * 1.16, s * 0.18),
            s * 0.05, s * 0.05)
        painter.setPen(QPen(QColor("#B98A5E"), max(1.2, s * 0.02)))
        for i in (-0.24, 0.0, 0.24):
            painter.drawLine(QPointF(cx + s * i, cy - s * 0.02),
                             QPointF(cx + s * i * 0.82, cy + s * 0.44))
        if not food:
            return
        # 篮口食物：苹果、面包、瓶子
        _fill(painter, QColor("#E08A72"))
        painter.drawEllipse(QPointF(cx - s * 0.18, cy - s * 0.26),
                            s * 0.13, s * 0.14)
        _fill(painter, QColor("#E8C79A"))
        painter.drawEllipse(QRectF(cx - s * 0.02, cy - s * 0.38,
                                   s * 0.30, s * 0.20))
        _fill(painter, QColor("#9DBE96"))
        painter.drawRoundedRect(
            QRectF(cx + s * 0.20, cy - s * 0.40, s * 0.14, s * 0.26),
            s * 0.05, s * 0.05)
        _fill(painter, INK)
        painter.drawRect(
            QRectF(cx + s * 0.235, cy - s * 0.48, s * 0.05, s * 0.09))

    def _hand(self, painter: QPainter, cx: float, cy: float, s: float,
              flip: bool = False) -> None:
        painter.setPen(QPen(SKIN_LINE, max(1.5, s * 0.10)))
        painter.setBrush(SKIN)
        painter.drawRoundedRect(
            QRectF(cx - s * 0.95, cy - s * 0.52, s * 1.9, s * 1.04),
            s * 0.50, s * 0.50)
        thumb = 1.0 if flip else -1.0
        painter.drawEllipse(
            QPointF(cx + thumb * s * 0.95, cy - s * 0.10),
            s * 0.34, s * 0.28)
        painter.setPen(QPen(SKIN_LINE, max(1.0, s * 0.08)))
        for i in range(3):
            x = cx + s * (0.12 + i * 0.26)
            painter.drawLine(QPointF(x, cy + s * 0.10),
                             QPointF(x, cy + s * 0.46))

    # ------------------------------------------------------------ 六关场景
    def _stage1(self, painter: QPainter, w: int, h: int) -> None:
        self._sun(painter, w * 0.88, h * 0.16, h * 0.065)
        self._tree(painter, w * 0.92, h * 0.86, h * 0.30)
        self._tree(painter, w * 0.05, h * 0.86, h * 0.24)
        self._hut(painter, w * 0.08, h * 0.86, w * 0.25, h * 0.30)
        self._tuantuan(painter, w * 0.53, h * 0.63, h * 0.25, wave=True)
        self._tuantuan(painter, w * 0.81, h * 0.70, h * 0.17,
                       body=QColor("#B9D3C9"), light=QColor("#D3E6DC"),
                       line=QColor("#93B3A5"), wave=True)

    def _stage2(self, painter: QPainter, w: int, h: int) -> None:
        self._sun(painter, w * 0.14, h * 0.16, h * 0.06)
        self._cloud(painter, w * 0.78, h * 0.18, h * 0.07)
        self._tree(painter, w * 0.90, h * 0.82, h * 0.20)
        self._basket(painter, w * 0.50, h * 0.60, h * 0.46)
        # 旁边散落的食物，呼应“选一样放进去”
        _fill(painter, QColor("#E08A72"))
        painter.drawEllipse(QPointF(w * 0.20, h * 0.72), h * 0.055, h * 0.06)
        _fill(painter, QColor("#E8C79A"))
        painter.drawRoundedRect(
            QRectF(w * 0.76, h * 0.68, h * 0.16, h * 0.10), 5, 5)

    def _stage3(self, painter: QPainter, w: int, h: int) -> None:
        self._tree(painter, w * 0.10, h * 0.84, h * 0.26)
        self._tree(painter, w * 0.90, h * 0.84, h * 0.24)
        painter.save()
        painter.translate(w * 0.50, h * 0.60)
        painter.rotate(-7)
        mw, mh = w * 0.60, h * 0.48
        painter.setBrush(QColor("#FBF3DD"))
        painter.setPen(QPen(QColor("#D9C7A4"), 2))
        painter.drawRoundedRect(QRectF(-mw / 2, -mh / 2, mw, mh), 8, 8)
        painter.setPen(QPen(QColor("#E7D9BC"), 1))
        for fx in (-mw / 6, mw / 6):
            painter.drawLine(QPointF(fx, -mh / 2 + 4),
                             QPointF(fx, mh / 2 - 4))
        trail = QPainterPath()
        trail.moveTo(-mw * 0.32, mh * 0.20)
        trail.cubicTo(-mw * 0.10, -mh * 0.22, mw * 0.10, mh * 0.18,
                      mw * 0.28, -mh * 0.16)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#B98A5E"), max(2.0, h * 0.012),
                            Qt.PenStyle.DashLine))
        painter.drawPath(trail)
        painter.setPen(QPen(QColor("#D9776A"), max(3.0, h * 0.020),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x, y = mw * 0.28, -mh * 0.16
        painter.drawLine(QPointF(x - 8, y - 8), QPointF(x + 8, y + 8))
        painter.drawLine(QPointF(x - 8, y + 8), QPointF(x + 8, y - 8))
        painter.restore()
        # 放大镜
        gx, gy, gr = w * 0.76, h * 0.30, h * 0.13
        painter.setBrush(QColor(255, 255, 255, 70))
        painter.setPen(QPen(GREEN_DARK, max(3.0, h * 0.018)))
        painter.drawEllipse(QPointF(gx, gy), gr, gr)
        painter.drawLine(QPointF(gx + gr * 0.72, gy + gr * 0.72),
                         QPointF(gx + gr * 1.32, gy + gr * 1.32))

    def _stage4(self, painter: QPainter, w: int, h: int) -> None:
        rect = QRectF(w * 0.16, h * 0.50, w * 0.68, h * 0.34)
        painter.setBrush(QColor("#F2E3C4"))
        painter.setPen(QPen(QColor("#DCC9A4"), 2))
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(QPen(QColor("#E8D6B4"), 1))
        for i in range(1, 5):
            x = rect.left() + rect.width() * i / 5
            painter.drawLine(QPointF(x, rect.top() + 3),
                             QPointF(x, rect.bottom() - 3))
        for i in range(1, 3):
            y = rect.top() + rect.height() * i / 3
            painter.drawLine(QPointF(rect.left() + 3, y),
                             QPointF(rect.right() - 3, y))
        self._basket(painter, w * 0.34, h * 0.62, h * 0.24, food=False)
        # 两只手轮流放东西
        self._hand(painter, w * 0.60, h * 0.54, h * 0.085, flip=False)
        self._hand(painter, w * 0.74, h * 0.70, h * 0.085, flip=True)
        _fill(painter, QColor("#E08A72"))
        painter.drawEllipse(QPointF(w * 0.67, h * 0.55), h * 0.045, h * 0.05)
        # 轮换箭头
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(ACCENT, max(2.0, h * 0.014),
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(w * 0.56, h * 0.30, w * 0.24, h * 0.22),
                        30 * 16, 250 * 16)
        painter.drawLine(QPointF(w * 0.80, h * 0.34),
                         QPointF(w * 0.75, h * 0.31))
        painter.drawLine(QPointF(w * 0.80, h * 0.34),
                         QPointF(w * 0.82, h * 0.28))

    def _stage5(self, painter: QPainter, w: int, h: int) -> None:
        self._sun(painter, w * 0.14, h * 0.16, h * 0.06)
        self._cloud(painter, w * 0.80, h * 0.16, h * 0.07)
        moods = [(-0.30, "happy", "#F3C77B"),
                 (0.00, "calm", "#A9C9D9"),
                 (0.30, "sad", "#C7B7D6")]
        for frac, mood, color in moods:
            cx = w * (0.50 + frac)
            cy = h * 0.58
            r = h * 0.15
            painter.setBrush(QColor("#FFFDF6"))
            painter.setPen(QPen(QColor("#E3D3BC"), 2))
            painter.drawRoundedRect(
                QRectF(cx - r * 1.30, cy - r * 1.42, r * 2.6, r * 2.55),
                14, 14)
            _fill(painter, QColor(color))
            painter.drawEllipse(QPointF(cx, cy), r * 0.80, r * 0.80)
            _fill(painter, INK)
            painter.drawEllipse(QPointF(cx - r * 0.28, cy - r * 0.10),
                                r * 0.065, r * 0.08)
            painter.drawEllipse(QPointF(cx + r * 0.28, cy - r * 0.10),
                                r * 0.065, r * 0.08)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(INK, max(1.6, r * 0.06),
                                Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap))
            if mood == "happy":
                painter.drawArc(QRectF(cx - r * 0.18, cy + r * 0.02,
                                       r * 0.36, r * 0.26),
                                200 * 16, 140 * 16)
            elif mood == "sad":
                painter.drawArc(QRectF(cx - r * 0.18, cy + r * 0.14,
                                       r * 0.36, r * 0.24),
                                20 * 16, 140 * 16)
            else:
                painter.drawLine(QPointF(cx - r * 0.15, cy + r * 0.16),
                                 QPointF(cx + r * 0.15, cy + r * 0.16))

    def _stage6(self, painter: QPainter, w: int, h: int) -> None:
        colors = ["#E89A8A", "#F2C77B", "#A9C99B", "#9DBED6", "#C7B7D6"]
        cx, base = w * 0.50, h * 0.70
        rmax = h * 0.52
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i, color in enumerate(colors):
            rr = rmax - i * h * 0.047
            painter.setPen(QPen(QColor(color), h * 0.042,
                                Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.FlatCap))
            painter.drawArc(QRectF(cx - rr, base - rr, rr * 2, rr * 2),
                            0, 180 * 16)
        _fill(painter, QColor("#D8E6C7"))
        painter.drawRect(QRectF(0, h * 0.82, w, h * 0.18))
        painter.setBrush(QColor("#F2E3C4"))
        painter.setPen(QPen(QColor("#DCC9A4"), 2))
        painter.drawRoundedRect(
            QRectF(w * 0.24, h * 0.66, w * 0.52, h * 0.20), 12, 12)
        self._basket(painter, w * 0.36, h * 0.62, h * 0.22)
        self._tuantuan(painter, w * 0.66, h * 0.60, h * 0.14, wave=True)
        _fill(painter, QColor(230, 185, 106, 200))
        for x, y in ((0.16, 0.22), (0.30, 0.12), (0.70, 0.14),
                     (0.84, 0.26), (0.50, 0.08)):
            painter.drawEllipse(QPointF(w * x, h * y), 3.5, 3.5)


class PlanetBadge(QWidget):
    """总目录顶部的「π星球」小徽章。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(136, 136)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        # 星点
        painter.setPen(Qt.PenStyle.NoPen)
        for x, y, r in ((0.12, 0.20, 2.0), (0.26, 0.08, 1.5),
                        (0.88, 0.14, 2.2), (0.80, 0.30, 1.4),
                        (0.10, 0.44, 1.6), (0.92, 0.50, 1.8)):
            painter.setBrush(QColor(201, 184, 147, 150))
            painter.drawEllipse(QPointF(w * x, h * y), r, r)

        cx, cy = w * 0.50, h * 0.56
        r = min(w, h) * 0.33
        # 星环（后半）
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(-20)
        painter.scale(1.0, 0.36)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(ACCENT, 9))
        painter.drawEllipse(QPointF(0, 0), r * 1.62, r * 1.62)
        painter.restore()
        # 星球
        gradient = QRadialGradient(QPointF(cx - r * 0.35, cy - r * 0.35),
                                   r * 1.6)
        gradient.setColorAt(0.0, QColor("#B9D5A8"))
        gradient.setColorAt(0.55, QColor("#7FA980"))
        gradient.setColorAt(1.0, QColor("#4E7553"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawEllipse(QPointF(cx, cy), r, r)
        # 小树
        for dx, dy, s in ((-0.42, 0.30, 0.20), (0.02, 0.48, 0.24),
                          (0.44, 0.26, 0.18)):
            tx = cx + r * dx
            ty = cy + r * dy
            painter.setBrush(QColor("#3F6547"))
            painter.drawEllipse(QPointF(tx, ty), r * s * 0.50, r * s * 0.34)
            painter.setBrush(QColor("#5F8A63"))
            painter.drawEllipse(
                QRectF(tx - r * s * 0.66, ty - r * s * 0.62,
                       r * s * 1.32, r * s * 0.86))
        # 团团的小脸
        painter.setBrush(QColor(BODY_LINE))
        painter.drawEllipse(QPointF(cx - r * 0.17, cy - r * 0.26),
                            r * 0.09, r * 0.10)
        painter.drawEllipse(QPointF(cx + r * 0.17, cy - r * 0.26),
                            r * 0.09, r * 0.10)
        painter.setBrush(QColor(BODY_LIGHT))
        painter.drawEllipse(QPointF(cx, cy - r * 0.12), r * 0.30, r * 0.27)
        painter.setBrush(QColor(BODY))
        painter.drawEllipse(
            QRectF(cx - r * 0.27, cy - r * 0.24, r * 0.54, r * 0.46))
        painter.setBrush(INK)
        painter.drawEllipse(QPointF(cx - r * 0.10, cy - r * 0.13),
                            r * 0.025, r * 0.032)
        painter.drawEllipse(QPointF(cx + r * 0.10, cy - r * 0.13),
                            r * 0.025, r * 0.032)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(INK, 1.4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(cx - r * 0.07, cy - r * 0.11,
                               r * 0.14, r * 0.10), 200 * 16, 140 * 16)
        # 高光
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 40))
        painter.drawEllipse(
            QRectF(cx - r * 0.92, cy - r * 0.92, r * 0.66, r * 0.52))
        painter.end()

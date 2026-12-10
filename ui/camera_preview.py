"""第二幕摄像头预览：显示实时画面和本次识别区域（ROI）。

只做显示：不保存画面、不写日志。帧由 HandVisionRuntime 的缓存提供，
不另开摄像头，避免和识别流程抢设备。
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

PANEL_BG = QColor(20, 18, 14, 226)
PANEL_BORDER = QColor(240, 196, 112, 235)   # ACCENT（比背景亮，边界清楚）
TEXT = QColor(255, 250, 240)
SUBTEXT = QColor(235, 226, 210)
DIM = QColor(0, 0, 0, 104)
ROI_COLOR = QColor(122, 214, 138)           # 亮绿色，深色画面上也看得清
ROI_TAG_BG = QColor(64, 128, 76, 240)
TITLE_TAG_BG = QColor(20, 18, 14, 200)


def letterbox(image_w: int, image_h: int,
              target_w: int, target_h: int) -> Tuple[int, int, int, int]:
    """等比缩放后画面在目标框里的位置，返回 (x, y, w, h)。"""
    if image_w <= 0 or image_h <= 0 or target_w <= 0 or target_h <= 0:
        return (0, 0, 0, 0)
    scale = min(target_w / float(image_w), target_h / float(image_h))
    width = max(1, int(round(image_w * scale)))
    height = max(1, int(round(image_h * scale)))
    return ((target_w - width) // 2, (target_h - height) // 2, width, height)


def map_roi(roi: Optional[Sequence[float]],
            box: Tuple[int, int, int, int]) -> Optional[QRect]:
    """把归一化 ROI（x, y, w, h）映射到画面框 box=(bx, by, bw, bh) 内。"""
    if not roi or len(roi) != 4:
        return None
    try:
        x, y, w, h = [float(value) for value in roi]
    except (TypeError, ValueError):
        return None
    bx, by, bw, bh = box
    left = bx + int(round(x * bw))
    top = by + int(round(y * bh))
    right = bx + int(round((x + w) * bw))
    bottom = by + int(round((y + h) * bh))
    left = max(bx, min(bx + bw, left))
    top = max(by, min(by + bh, top))
    right = max(bx, min(bx + bw, right))
    bottom = max(by, min(by + bh, bottom))
    if right <= left or bottom <= top:
        return None
    return QRect(left, top, right - left, bottom - top)


class CameraPreview(QWidget):
    """右上角小窗：实时画面 + 识别区域。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        # 只是看，不接收鼠标，避免干扰孩子点图卡。
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setMinimumSize(250, 160)
        self._pixmap: Optional[QPixmap] = None
        self._roi: Tuple[float, ...] = ()
        self._available = False
        self._reason = ""

    # ------------------------------------------------------------ 数据
    def set_snapshot(self, jpeg: Optional[bytes], roi: Optional[Sequence[float]],
                     available: bool = True, reason: str = "") -> None:
        pixmap = None
        if jpeg:
            image = QImage.fromData(jpeg)
            if not image.isNull():
                pixmap = QPixmap.fromImage(image)
        self._pixmap = pixmap
        self._roi = tuple(float(v) for v in (roi or ()) if v is not None)
        self._available = bool(available)
        self._reason = str(reason or "")
        self.update()

    @property
    def has_frame(self) -> bool:
        return self._pixmap is not None

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outer = self.rect().adjusted(1, 1, -1, -1)
        painter.setPen(QPen(PANEL_BORDER, 2))
        painter.setBrush(PANEL_BG)
        painter.drawRoundedRect(outer, 12, 12)

        inner = outer.adjusted(7, 7, -7, -7)
        if self._pixmap is None:
            self._paint_placeholder(painter, inner)
            return

        image_w = self._pixmap.width()
        image_h = self._pixmap.height()
        box = letterbox(image_w, image_h, inner.width(), inner.height())
        target = QRect(inner.x() + box[0], inner.y() + box[1],
                       box[2], box[3])
        painter.drawPixmap(target, self._pixmap)

        roi_rect = map_roi(self._roi, (target.x(), target.y(),
                                       target.width(), target.height()))
        if roi_rect is not None:
            self._dim_outside(painter, target, roi_rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ROI_COLOR, 3))
            painter.drawRect(roi_rect)
            self._paint_roi_tag(painter, roi_rect)
        self._paint_title_tag(painter, inner)

    def _paint_placeholder(self, painter: QPainter, box: QRect) -> None:
        painter.setPen(TEXT)
        font = QFont()
        font.setPixelSize(14)
        font.setBold(True)
        painter.setFont(font)
        if not self._available:
            title = "摄像头预览"
            hint = "手部服务未开启" if self._reason in ("runtime_off",
                                                    "service_off") \
                else "等待画面…"
        else:
            title = "等待画面…"
            hint = "把物品放进识别框"
        painter.drawText(box.adjusted(0, 0, 0, -18),
                         Qt.AlignmentFlag.AlignCenter, title)
        painter.setPen(SUBTEXT)
        font.setBold(False)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.drawText(box.adjusted(0, 18, 0, 0),
                         Qt.AlignmentFlag.AlignCenter, hint)

    def _dim_outside(self, painter: QPainter, target: QRect,
                     roi: QRect) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(DIM)
        top = roi.top() - target.top()
        bottom = target.bottom() - roi.bottom()
        left = roi.left() - target.left()
        right = target.right() - roi.right()
        if top > 0:
            painter.drawRect(target.x(), target.y(), target.width(), top)
        if bottom > 0:
            painter.drawRect(target.x(), roi.bottom() + 1,
                             target.width(), bottom)
        if left > 0:
            painter.drawRect(target.x(), roi.y(), left, roi.height())
        if right > 0:
            painter.drawRect(roi.right() + 1, roi.y(), right, roi.height())

    def _paint_roi_tag(self, painter: QPainter, roi: QRect) -> None:
        text = "识别区域 · 把物品放这里"
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 14
        height = metrics.height() + 6
        x = roi.left()
        y = roi.top() - height - 2
        if y < 6:
            y = roi.top() + 2
        if x + width > self.width() - 6:
            x = max(4, self.width() - width - 6)
        tag = QRect(x, y, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ROI_TAG_BG)
        painter.drawRoundedRect(tag, 4, 4)
        painter.setPen(TEXT)
        painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_title_tag(self, painter: QPainter, box: QRect) -> None:
        """左上角小标签：明确这是实时摄像头画面。"""
        text = "摄像头 · 实时"
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 14
        height = metrics.height() + 5
        tag = QRect(box.left() + 4, box.top() + 4, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(TITLE_TAG_BG)
        painter.drawRoundedRect(tag, 4, 4)
        painter.setPen(SUBTEXT)
        painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)

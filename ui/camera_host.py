"""给任意窗口挂右上角摄像头预览的统一小工具。

- 只读 HandVisionRuntime 的帧缓存，不另开摄像头，不和识别流程抢设备；
- 窗口里不用写 resize/show/hide 逻辑：Host 用事件过滤器自动定位和启停；
- provider 返回 {"jpeg": bytes|None, "roi": [...], "available": bool, "reason": str}。
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QWidget

from ui.camera_preview import CameraPreview


def make_runtime_preview_provider(runtime, roi: Optional[Sequence[float]] = None):
    """把 HandVisionRuntime 包装成 CameraPreview 需要的 provider。"""
    roi = list(roi or ())

    def provider() -> dict:
        if runtime is None or not getattr(runtime, "enabled", False):
            return {"jpeg": None, "roi": roi, "available": False,
                    "reason": "runtime_off"}
        frame = None
        take = getattr(runtime, "take_frame", None)
        if callable(take):
            try:
                frame = take(800)
            except Exception:
                frame = None
        return {"jpeg": frame, "roi": roi, "available": bool(frame),
                "reason": "" if frame else "waiting"}

    return provider


class CameraPreviewHost(QObject):
    """右上角实时预览：自动定位、200ms 刷新、窗口隐藏时停表。"""

    def __init__(self, window: QWidget, anchor: QWidget,
                 interval_ms: int = 200,
                 min_width: int = 260,
                 max_width: int = 440,
                 margin: int = 14,
                 fill: bool = False):
        super().__init__(window)
        self.window = window
        self.anchor = anchor
        self.fill = bool(fill)
        self.margin = int(margin)
        self.min_width = int(min_width)
        self.max_width = int(max_width)
        self.preview = CameraPreview(anchor)
        self.preview.hide()
        self._provider: Optional[Callable[[], dict]] = None
        self._timer = QTimer(self.window)
        self._timer.setInterval(int(interval_ms))
        self._timer.timeout.connect(self.refresh)
        window.installEventFilter(self)

    # ------------------------------------------------------------ 对外
    def set_provider(self, provider: Optional[Callable[[], dict]]) -> None:
        self._provider = provider
        if provider is None:
            self._timer.stop()
            self.preview.hide()
            return
        self.preview.show()
        self.preview.raise_()
        self._place()
        self.refresh()
        if self.window.isVisible():
            self._timer.start()

    def refresh(self) -> None:
        provider = self._provider
        if provider is None:
            return
        try:
            snapshot = provider() or {}
        except Exception:
            snapshot = {}
        self.preview.set_snapshot(
            snapshot.get("jpeg"),
            snapshot.get("roi") or (),
            bool(snapshot.get("available", False)),
            str(snapshot.get("reason") or ""))

    def stop(self) -> None:
        self._timer.stop()
        self.preview.hide()

    # ------------------------------------------------------------ 自动布局
    def _place(self) -> None:
        anchor = self.anchor
        if anchor is None:
            return
        width = anchor.width()
        height = anchor.height()
        if width <= 0 or height <= 0:
            return
        if self.fill:
            self.preview.setGeometry(0, 0, width, height)
            self.preview.raise_()
            return
        box_w = max(self.min_width, min(self.max_width, int(width * 0.34)))
        box_h = max(160, min(int(height * 0.52), int(box_w * 0.62)))
        x = max(6, width - box_w - self.margin)
        y = 12
        self.preview.setGeometry(x, y, box_w, box_h)
        self.preview.raise_()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt 命名
        if obj is self.window:
            kind = event.type()
            if kind == QEvent.Type.Show:
                self._place()
                if self._provider is not None:
                    self._timer.start()
            elif kind == QEvent.Type.Hide:
                self._timer.stop()
            elif kind == QEvent.Type.Resize:
                QTimer.singleShot(0, self._place)
        return False

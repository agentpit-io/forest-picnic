"""网页版灵巧手猜拳窗口。

用 QWebEngineView 加载本地静态页面；摄像头权限在这里统一放行。
页面通过 QWebChannel 把回合结果和结束事件回传给 Python。
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMainWindow, QWidget, QVBoxLayout


class _CameraPage(QWebEnginePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.featurePermissionRequested.connect(self._on_permission)

    def _on_permission(self, origin: QUrl, feature) -> None:
        allowed = set()
        for name in ("MediaVideoCapture", "MediaAudioCapture",
                     "MediaAudioVideoCapture"):
            item = getattr(QWebEnginePage.Feature, name, None)
            if item is not None:
                allowed.add(item)
        policy = (QWebEnginePage.PermissionPolicy.PermissionGrantedByUser
                  if feature in allowed
                  else QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)
        try:
            self.setFeaturePermission(origin, feature, policy)
        except Exception:
            pass


class WebRpsWindow(QMainWindow):
    closed = Signal()

    def __init__(self, config: Optional[dict] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.config = config or {}
        self.close_callback: Optional[Callable[[], None]] = None
        self._closing = False

        self.setWindowTitle("和团团猜拳")
        self.setStyleSheet("background: #17130f;")
        self.resize(1200, 800)

        self.view = QWebEngineView(self)
        self.page = _CameraPage(self.view)
        self.view.setPage(self.page)
        settings = self.view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, True)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.view)
        self.setCentralWidget(central)

    def load(self, url: str) -> None:
        self.view.load(QUrl(url))

    def set_channel(self, channel) -> None:
        self.page.setWebChannel(channel)

    def screenshot(self, path: str) -> bool:
        try:
            pixmap = self.view.grab()
            return bool(pixmap.save(path))
        except Exception:
            return False

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if not self._closing:
            self._closing = True
            callback = self.close_callback
            if callback is not None:
                try:
                    callback()
                except Exception:
                    pass
        super().closeEvent(event)

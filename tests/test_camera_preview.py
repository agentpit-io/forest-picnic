"""第二幕摄像头预览：坐标换算与控件冒烟测试。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from ui.camera_host import CameraPreviewHost
from ui.camera_preview import CameraPreview, letterbox, map_roi


def _jpeg() -> bytes:
    image = QImage(64, 48, QImage.Format.Format_RGB32)
    image.fill(QColor("#336655"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "JPEG")
    return bytes(data)


class LayoutMathTests(unittest.TestCase):
    def test_letterbox_16_9_in_4_3(self):
        self.assertEqual(letterbox(1280, 720, 320, 200), (0, 10, 320, 180))

    def test_letterbox_square(self):
        self.assertEqual(letterbox(100, 100, 200, 100), (50, 0, 100, 100))

    def test_letterbox_invalid(self):
        self.assertEqual(letterbox(0, 0, 100, 100), (0, 0, 0, 0))

    def test_map_roi(self):
        rect = map_roi([0.18, 0.45, 0.5, 0.45], (0, 10, 320, 180))
        self.assertIsNotNone(rect)
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()),
                         (58, 91, 160, 81))

    def test_map_roi_clamps_and_rejects(self):
        self.assertIsNone(map_roi([], (0, 0, 10, 10)))
        rect = map_roi([0.9, 0.9, 0.5, 0.5], (0, 0, 100, 100))
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()),
                         (90, 90, 10, 10))


class PreviewWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_placeholder_and_frame(self):
        widget = CameraPreview()
        widget.resize(320, 200)
        widget.set_snapshot(None, [0.18, 0.45, 0.5, 0.45], False, "runtime_off")
        self.assertFalse(widget.has_frame)
        self.assertFalse(widget.grab().isNull())

        widget.set_snapshot(_jpeg(), [0.18, 0.45, 0.5, 0.45], True, "")
        self.assertTrue(widget.has_frame)
        self.assertFalse(widget.grab().isNull())


class CameraHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_host_shows_preview_and_refreshes(self):
        from PySide6.QtWidgets import QWidget

        window = QWidget()
        anchor = QWidget(window)
        anchor.resize(800, 500)
        window.resize(800, 600)
        host = CameraPreviewHost(window, anchor, interval_ms=50)
        window.show()
        host.set_provider(lambda: {
            "jpeg": _jpeg(), "roi": [0.1, 0.1, 0.5, 0.5],
            "available": True, "reason": ""})
        self.app.processEvents()
        self.assertTrue(host.preview.isVisible())
        self.assertTrue(host.preview.has_frame)
        self.assertGreater(host.preview.width(), 0)

        host.set_provider(None)
        self.assertFalse(host.preview.isVisible())
        window.close()


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT, oneapi_key  # noqa: E402
from legacy_app import build_window  # noqa: E402
from model_client import ModelClient, ModelConfig  # noqa: E402

KEY = oneapi_key()


@unittest.skipUnless(KEY, "ONEAPI_API_KEY 未设置，跳过视觉验收")
class UiVisionTest(unittest.TestCase):
    def test_vision_reads_ui_buttons(self):
        app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        cfg = Path(tmp.name) / "config.yaml"
        cfg.write_text(
            "model:\n  base_url: http://127.0.0.1:1/v1\n"
            "hand:\n  enabled: false\n"
            "logging:\n  path: " + str(Path(tmp.name) / "events.jsonl") + "\n",
            encoding="utf-8",
        )
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = build_window(str(cfg), mock_hand=True)
            window.show()
            app.processEvents()
            window.sm.invite_done()
            app.processEvents()
            shot = Path(tmp.name) / "ui.png"
            self.assertTrue(window.screenshot(str(shot)))
            image_bytes = shot.read_bytes()
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old

        client = ModelClient(ModelConfig(api_key=KEY))
        reply = client.vision(
            image_bytes,
            "这是一个儿童互动游戏界面截图。画面里有哪些大按钮？请只回答按钮上的文字。",
            max_tokens=48,
        )
        print("vision reply:", reply)
        self.assertTrue(reply)
        self.assertTrue(any(word in reply for word in ("你好", "看看", "休息", "按钮")))
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()

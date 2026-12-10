from __future__ import annotations

import base64
import io
import unittest

from helpers import ROOT, oneapi_key  # noqa: F401
from model_client import ModelClient, ModelConfig

try:
    from PIL import Image, ImageDraw
except Exception:  # pragma: no cover
    Image = None

KEY = oneapi_key()


@unittest.skipUnless(KEY, "ONEAPI_API_KEY 未设置，跳过在线模型测试")
class LiveModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = ModelClient(ModelConfig(api_key=KEY))

    def test_text(self):
        reply = self.client.chat("用不超过10个字回答：你好")
        self.assertTrue(reply)
        self.assertLessEqual(len(reply), 40)

    @unittest.skipIf(Image is None, "Pillow 未安装")
    def test_vision_red_circle(self):
        image = Image.new("RGB", (96, 96), "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((24, 24, 72, 72), fill=(220, 30, 30))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        reply = self.client.vision(buffer.getvalue(), "图里是什么颜色？只回答颜色")
        self.assertIn("红", reply)


if __name__ == "__main__":
    unittest.main()

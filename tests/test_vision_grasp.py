from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from model_client import ModelClient, ModelConfig
from pet_brain import PetBrain
from vision_grasp import GraspUnderstanding


class FakeVisionClient:
    def __init__(self, reply):
        self.reply = reply
        self.available = True

    def vision(self, image_png, prompt, max_tokens=64):
        return self.reply


class GraspTest(unittest.TestCase):
    def analyze(self, reply, threshold=0.6):
        grasp = GraspUnderstanding(FakeVisionClient(reply), threshold=threshold)
        return grasp.analyze(b"fake-png")

    def test_holding_rabbit(self):
        result = self.analyze('{"holding": true, "object": "兔子", "confidence": 0.92}')
        self.assertEqual(result.status, "holding")
        self.assertEqual(result.object_label, "兔子")

    def test_empty_hand(self):
        result = self.analyze('{"holding": false, "object": "无", "confidence": 0.9}')
        self.assertEqual(result.status, "empty")

    def test_low_confidence_is_uncertain(self):
        result = self.analyze('{"holding": true, "object": "熊", "confidence": 0.3}')
        self.assertEqual(result.status, "uncertain")

    def test_unknown_object_is_normalized(self):
        result = self.analyze('{"holding": true, "object": "一只很大的长颈鹿玩偶", "confidence": 0.9}')
        self.assertEqual(result.status, "holding")
        self.assertEqual(result.object_label, "其他")

    def test_unparsed_is_uncertain(self):
        result = self.analyze("看不清")
        self.assertEqual(result.status, "uncertain")

    def test_grasp_line_fallback(self):
        brain = PetBrain(ModelClient(ModelConfig(api_key="")))
        self.assertEqual(brain.grasp_line("兔子"), "拿着兔子")
        self.assertEqual(brain.grasp_line("无"), "没看到东西")


if __name__ == "__main__":
    unittest.main()

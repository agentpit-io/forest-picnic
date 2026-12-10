from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from model_client import ModelClient, ModelConfig
from pet_brain import PetBrain, TEMPLATES, sanitize_line


class PetBrainTest(unittest.TestCase):
    def test_without_key_uses_templates(self):
        brain = PetBrain(ModelClient(ModelConfig(api_key="")))
        brain.warmup()
        self.assertTrue(brain.ready)
        for intent, text in TEMPLATES.items():
            self.assertEqual(brain.line(intent), text)
            self.assertEqual(brain.source(intent), "template")

    def test_sanitize_accepts_short_line(self):
        self.assertEqual(sanitize_line("你好呀。"), "你好呀")

    def test_all_templates_within_six_chars(self):
        for intent, text in TEMPLATES.items():
            self.assertLessEqual(len(text), 6, f"{intent} 超过 6 字：{text}")
            # 模板本身必须能通过 sanitize，否则回退后还会被判无效
            self.assertEqual(sanitize_line(text), text)

    def test_sanitize_six_char_boundary(self):
        self.assertEqual(sanitize_line("一二三四五六"), "一二三四五六")
        self.assertEqual(sanitize_line("一二三四五六。"), "一二三四五六")
        self.assertIsNone(sanitize_line("一二三四五六七"))

    def test_grasp_line_fallbacks_within_six(self):
        brain = PetBrain(ModelClient(ModelConfig(api_key="")))
        for label in ("无", "不确定", "其他", "兔子", "手机"):
            line = brain.grasp_line(label)
            self.assertLessEqual(len(line), 6, f"{label} 的兜底句超过 6 字：{line}")

    def test_sanitize_rejects_question(self):
        self.assertIsNone(sanitize_line("你叫什么名字？"))

    def test_sanitize_rejects_forbidden(self):
        self.assertIsNone(sanitize_line("你要乖乖治疗"))
        self.assertIsNone(sanitize_line("失败也没关系"))

    def test_sanitize_rejects_too_long(self):
        self.assertIsNone(sanitize_line("这是一句特别特别特别特别长的话"))

    def test_parse_json(self):
        brain = PetBrain(ModelClient(ModelConfig(api_key="")))
        self.assertEqual(brain._parse_line('{"line":"你好呀"}'), "你好呀")
        self.assertEqual(brain._parse_line('```json\n{"line":"看，手张开了"}\n```'), "看，手张开了")
        self.assertEqual(brain._parse_line("你好呀"), "你好呀")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from fakes import FakeEvents
from services.vision_actions import (
    ActionDebouncer, VisionActionRecognizer, VisionActionResult,
    classify_confidence, parse_action_json,
)


class ParseActionTest(unittest.TestCase):
    def test_parse_english_json(self):
        action, region, item, confidence = parse_action_json(
            '{"action":"point_left","region":"left","item":"树叶","confidence":0.91}')
        self.assertEqual(action, "point_left")
        self.assertEqual(region, "left")
        self.assertEqual(item, "树叶")
        self.assertAlmostEqual(confidence, 0.91)

    def test_parse_chinese_aliases_and_clamp(self):
        action, region, item, confidence = parse_action_json(
            '```json\n{"action":"竖大拇指","region":"中间",'
            '"item":"积木","confidence":1.4}\n```')
        self.assertEqual(action, "thumbs_up")
        self.assertEqual(region, "center")
        self.assertEqual(item, "积木")
        self.assertEqual(confidence, 1.0)

    def test_parse_invalid_returns_uncertain(self):
        self.assertEqual(parse_action_json("not json"), ("uncertain", "unknown", "", 0.0))
        self.assertEqual(parse_action_json('{"action":"grab_hand"}')[0], "uncertain")

    def test_forbidden_person_labels_are_dropped(self):
        _, _, item, _ = parse_action_json(
            '{"action":"none","region":"left","item":"人脸","confidence":0.9}')
        self.assertEqual(item, "")


class DebouncerTest(unittest.TestCase):
    def _result(self, action="point_left", region="left", item="树叶",
                confidence=0.9):
        return VisionActionResult(action, confidence, region, item)

    def test_requires_two_consecutive_same_results(self):
        debouncer = ActionDebouncer(2)
        first = self._result()
        self.assertIsNone(debouncer.feed(first))
        self.assertIsNotNone(debouncer.feed(first))
        # 已经输出过同一结果，不再重复触发
        self.assertIsNone(debouncer.feed(first))

    def test_different_result_resets_counter(self):
        debouncer = ActionDebouncer(2)
        self.assertIsNone(debouncer.feed(self._result("point_left", "left")))
        self.assertIsNone(debouncer.feed(self._result("point_right", "right")))
        self.assertIsNotNone(debouncer.feed(self._result("point_right", "right")))
        self.assertIsNone(debouncer.feed(self._result("point_right", "right")))

    def test_confidence_buckets(self):
        self.assertEqual(classify_confidence(0.80), "high")
        self.assertEqual(classify_confidence(0.79), "medium")
        self.assertEqual(classify_confidence(0.50), "medium")
        self.assertEqual(classify_confidence(0.49), "low")


class RecognizerDegradeTest(unittest.TestCase):
    def test_no_credentials_is_unavailable_and_returns_none(self):
        events = FakeEvents()
        recognizer = VisionActionRecognizer(
            {"enabled": True}, events=events,
            client=type("Client", (), {"available": False})(),
            camera=type("Camera", (), {"capture_png": lambda self: b""})())
        self.assertFalse(recognizer.available)
        self.assertIsNone(recognizer.detect_once())

    def test_disabled_returns_none(self):
        recognizer = VisionActionRecognizer(
            {"enabled": False}, events=FakeEvents(),
            client=type("Client", (), {"available": True})(),
            camera=type("Camera", (), {})(), )
        self.assertFalse(recognizer.available)
        self.assertIsNone(recognizer.detect_once())


if __name__ == "__main__":
    unittest.main()

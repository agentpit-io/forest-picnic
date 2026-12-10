from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from core.events import has_forbidden_field
from fakes import FakeEvents
from services.vision_stage2 import Stage2Vision, VisionResult, _parse_model_json


class FakeClient:
    available = True

    def __init__(self, reply="", error=None):
        self.reply = reply
        self.error = error
        self.calls = 0

    def vision(self, image_png, prompt, max_tokens=64):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply


class FakeCamera:
    def __init__(self, png=b"\x89PNG-fake", error=None):
        self.png = png
        self.error = error
        self.calls = 0

    def capture_png(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.png


def make_vision(reply="", client_error=None, camera_error=None,
                enabled=True, roi=None, client=None):
    events = FakeEvents()
    cfg = {
        "enabled": enabled,
        "high_confidence": 0.80,
        "medium_confidence": 0.50,
        "roi": roi or [],
        "max_tokens": 64,
    }
    vision = Stage2Vision(
        cfg, events=events,
        client=client or FakeClient(reply, error=client_error),
        camera=FakeCamera(error=camera_error),
    )
    return vision, events


class ParseTest(unittest.TestCase):
    def test_plain_json(self):
        item, labels, confidence = _parse_model_json(
            '{"item":"apple","confidence":0.91}')
        self.assertEqual(item, "apple")
        self.assertEqual(labels, ("apple",))
        self.assertAlmostEqual(confidence, 0.91)

    def test_code_fence_and_chinese_alias(self):
        item, labels, confidence = _parse_model_json(
            '```json\n{"item":"苹果","confidence":"0.88"}\n```')
        self.assertEqual(item, "apple")
        self.assertEqual(labels, ("apple",))
        self.assertAlmostEqual(confidence, 0.88)

    def test_arbitrary_chinese_objects(self):
        item, labels, confidence = _parse_model_json(
            '{"objects":["手机","鼠标","矿泉水"],"primary":"手机","confidence":0.9}')
        self.assertEqual(item, "手机")
        self.assertEqual(labels, ("手机", "鼠标", "矿泉水"))
        self.assertAlmostEqual(confidence, 0.9)

    def test_measure_words_are_stripped(self):
        item, labels, _ = _parse_model_json(
            '{"objects":["一部手机","一个水杯"],"primary":"一部手机","confidence":0.8}')
        self.assertEqual(item, "手机")
        self.assertEqual(labels, ("手机", "水杯"))

    def test_person_labels_are_rejected(self):
        item, labels, _ = _parse_model_json(
            '{"objects":["人脸","儿童"],"primary":"人脸","confidence":0.9}')
        self.assertEqual(item, "unknown")
        self.assertEqual(labels, ())

    def test_banana_cookie_none(self):
        self.assertEqual(_parse_model_json('{"item":"banana","confidence":0.8}')[0],
                         "banana")
        self.assertEqual(_parse_model_json('{"item":"biscuit","confidence":0.8}')[0],
                         "cookie")
        self.assertEqual(_parse_model_json('{"item":"none","confidence":0.9}')[0],
                         "none")

    def test_malformed_is_unknown(self):
        self.assertEqual(_parse_model_json("not json")[0], "unknown")
        self.assertEqual(_parse_model_json("")[0], "unknown")


class Stage2VisionTest(unittest.TestCase):
    def test_high_confidence_result(self):
        vision, events = make_vision('{"item":"apple","confidence":0.93}')
        self.assertTrue(vision.available)
        result = vision.scan_once()
        self.assertIsInstance(result, VisionResult)
        self.assertEqual(result.item, "apple")
        self.assertEqual(result.bucket, "high")
        self.assertTrue(result.usable)
        rows = events.by_type("stage2_vision_result")
        self.assertTrue(rows)
        self.assertIsNone(has_forbidden_field(rows))
        self.assertNotIn("image", rows[-1])

    def test_arbitrary_item_is_usable(self):
        vision, _ = make_vision(
            '{"objects":["水杯","鼠标"],"primary":"水杯","confidence":0.86}')
        result = vision.scan_once()
        self.assertEqual(result.item, "水杯")
        self.assertEqual(result.labels, ("水杯", "鼠标"))
        self.assertEqual(result.bucket, "high")
        self.assertTrue(result.usable)

    def test_medium_and_low_buckets(self):
        vision, _ = make_vision('{"item":"banana","confidence":0.65}')
        self.assertEqual(vision.scan_once().bucket, "medium")
        vision, _ = make_vision('{"item":"banana","confidence":0.20}')
        self.assertEqual(vision.scan_once().bucket, "low")

    def test_unknown_item_is_not_usable(self):
        vision, _ = make_vision('{"item":"unknown","confidence":0.99}')
        result = vision.scan_once()
        self.assertEqual(result.bucket, "unknown")
        self.assertFalse(result.usable)

    def test_no_credentials_disables_silently(self):
        client = FakeClient()
        client.available = False
        vision, events = make_vision(client=client)
        self.assertFalse(vision.available)
        self.assertIsNone(vision.scan_once())
        rows = events.by_type("stage2_vision_result")
        self.assertEqual(rows[-1]["reason"], "no_credentials")

    def test_disabled_by_config(self):
        vision, events = make_vision(enabled=False)
        self.assertFalse(vision.available)
        self.assertIsNone(vision.scan_once())
        self.assertFalse(events.by_type("stage2_vision_result"))

    def test_model_error_then_three_failures_disables(self):
        vision, events = make_vision(client_error=RuntimeError("network"))
        self.assertIsNone(vision.scan_once())
        self.assertIsNone(vision.scan_once())
        self.assertTrue(vision.available)
        self.assertIsNone(vision.scan_once())
        self.assertFalse(vision.available)
        reasons = [row.get("reason") for row in events.by_type("stage2_vision_result")]
        self.assertIn("model", reasons)
        self.assertIn("repeated_failures", reasons)

    def test_camera_error_falls_back(self):
        vision, events = make_vision(camera_error=RuntimeError("no camera"))
        self.assertIsNone(vision.scan_once())
        rows = events.by_type("stage2_vision_result")
        self.assertEqual(rows[-1]["reason"], "camera")

    def test_roi_png_crop_is_safe(self):
        # 无效 PNG 时裁剪退回整帧，不抛到界面，也不伪造结果。
        vision, events = make_vision('{"item":"apple","confidence":0.9}',
                                     roi=[0.1, 0.1, 0.5, 0.5])
        result = vision.scan_once()
        self.assertIsNotNone(result)
        self.assertEqual(result.item, "apple")
        self.assertTrue(events.by_type("stage2_vision_result"))


if __name__ == "__main__":
    unittest.main()

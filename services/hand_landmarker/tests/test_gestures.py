"""手势分类纯逻辑测试：不加载 MediaPipe 模型，用合成 21 点验证判定。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gestures import analyze, finger_states, palm_size, thumb_extended  # noqa: E402

# 一只直立、掌心朝向摄像头的“标准手”，归一化坐标。
BASE = {
    0: (0.50, 0.90),                                  # 腕
    1: (0.44, 0.82), 2: (0.38, 0.76), 3: (0.30, 0.66), 4: (0.22, 0.58),  # 拇指（伸开）
    5: (0.44, 0.62), 6: (0.43, 0.52), 7: (0.42, 0.45), 8: (0.41, 0.36),  # 食指
    9: (0.50, 0.60), 10: (0.50, 0.50), 11: (0.50, 0.42), 12: (0.50, 0.32),  # 中指
    13: (0.56, 0.62), 14: (0.57, 0.52), 15: (0.58, 0.45), 16: (0.59, 0.37),  # 无名指
    17: (0.62, 0.65), 18: (0.64, 0.57), 19: (0.66, 0.51), 20: (0.68, 0.45),  # 小指
}

FOLDED = {
    "index": (5, 6, 7, 8),
    "middle": (9, 10, 11, 12),
    "ring": (13, 14, 15, 16),
    "pinky": (17, 18, 19, 20),
}

THUMB_OPEN = {1: (0.44, 0.82), 2: (0.38, 0.76), 3: (0.30, 0.66), 4: (0.22, 0.58)}
THUMB_FOLDED = {1: (0.44, 0.82), 2: (0.42, 0.76), 3: (0.44, 0.70), 4: (0.47, 0.65)}


def make_hand(extended=("index", "middle", "ring", "pinky"), thumb=THUMB_OPEN,
              overrides=None) -> list[tuple[float, float]]:
    points = dict(BASE)
    points.update(thumb)
    for name, (mcp, pip, dip, tip) in FOLDED.items():
        if name in extended:
            continue
        x, y = BASE[mcp]
        points[pip] = (x, y - 0.10)
        points[dip] = (x + 0.01, y - 0.06)
        points[tip] = (x + 0.02, y - 0.02)
    if overrides:
        points.update(overrides)
    return [points[i] for i in range(21)]


class GestureTests(unittest.TestCase):
    def test_open_palm(self):
        result = analyze(make_hand(), aspect=1.0)
        self.assertEqual(result["gesture"], "open_palm")
        self.assertTrue(result["open_palm"])
        self.assertEqual(result["extended_count"], 4)
        self.assertGreater(result["palm_size"], 0.2)

    def test_open_palm_with_wide_aspect(self):
        result = analyze(make_hand(), aspect=16 / 9)
        self.assertEqual(result["gesture"], "open_palm")

    def test_fist(self):
        result = analyze(make_hand(extended=(), thumb=THUMB_FOLDED))
        self.assertEqual(result["gesture"], "fist")
        self.assertTrue(result["fist"])
        self.assertEqual(result["extended_count"], 0)

    def test_point(self):
        result = analyze(make_hand(extended=("index",), thumb=THUMB_FOLDED))
        self.assertEqual(result["gesture"], "point")
        self.assertTrue(result["fingers"]["index"])
        self.assertFalse(result["fingers"]["middle"])

    def test_victory(self):
        result = analyze(make_hand(extended=("index", "middle"), thumb=THUMB_FOLDED))
        self.assertEqual(result["gesture"], "victory")

    def test_three(self):
        result = analyze(make_hand(extended=("index", "middle", "ring"), thumb=THUMB_FOLDED))
        self.assertEqual(result["gesture"], "three")

    def test_ok(self):
        # 拇指尖和食指尖重合，中指/无名指/小指伸开
        thumb = {1: (0.44, 0.82), 2: (0.42, 0.76), 3: (0.44, 0.70), 4: (0.46, 0.64)}
        overrides = {
            6: (0.44, 0.56), 7: (0.45, 0.60), 8: (0.46, 0.64),
        }
        result = analyze(make_hand(extended=("middle", "ring", "pinky"),
                                   thumb=thumb, overrides=overrides))
        self.assertEqual(result["gesture"], "ok")
        self.assertLess(result["pinch_ratio"], 0.2)

    def test_thumbs_up(self):
        thumb = {1: (0.47, 0.84), 2: (0.48, 0.78), 3: (0.49, 0.66), 4: (0.50, 0.54)}
        result = analyze(make_hand(extended=(), thumb=thumb))
        self.assertEqual(result["gesture"], "thumbs_up")

    def test_finger_states(self):
        states = finger_states(make_hand(extended=("index",), thumb=THUMB_FOLDED))
        self.assertEqual(states, {"index": True, "middle": False,
                                  "ring": False, "pinky": False})

    def test_thumb_detection(self):
        self.assertTrue(thumb_extended(make_hand(), aspect=1.0))
        self.assertFalse(thumb_extended(make_hand(thumb=THUMB_FOLDED), aspect=1.0))

    def test_palm_scale_shrinks_with_far_hand(self):
        near = make_hand()
        far = [(0.5 + (x - 0.5) * 0.5, 0.5 + (y - 0.5) * 0.5) for x, y in near]
        self.assertGreater(palm_size(near), palm_size(far))
        self.assertEqual(analyze(far)["gesture"], "open_palm")

    def test_rejects_wrong_landmark_count(self):
        with self.assertRaises(ValueError):
            analyze([BASE[i] for i in range(10)])

    def test_payload_shapes_are_json_friendly(self):
        result = analyze(make_hand())
        self.assertIsInstance(result["gesture"], str)
        self.assertIsInstance(result["confidence"], float)
        self.assertIsInstance(result["palm_center"], list)
        self.assertEqual(len(result["palm_center"]), 2)
        self.assertTrue(all(isinstance(v, bool) for v in result["fingers"].values()))


if __name__ == "__main__":
    unittest.main()

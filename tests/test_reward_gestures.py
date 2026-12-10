from __future__ import annotations

import random
import unittest

from helpers import ROOT  # noqa: F401
from fakes import FakeEvents
from services.reward_gestures import (
    DEFAULT_POOL, SCREEN_CUES, RewardGesturePicker, TOUCH_ACTIONS,
)


class RewardGestureTest(unittest.TestCase):
    def _picker(self, **cfg):
        config = {"enabled": True, "pool": ["H10", "H11", "H07"],
                  "seed": 7, "max_per_stage": 1}
        config.update(cfg)
        self.events = FakeEvents()
        return RewardGesturePicker(config, events=self.events)

    def test_seed_is_reproducible(self):
        first = [self._picker().choose("S3").action_id for _ in range(1)]
        second = [self._picker().choose("S3").action_id for _ in range(1)]
        self.assertEqual(first, second)
        self.assertIn(first[0], DEFAULT_POOL)

    def test_avoids_same_gesture_twice(self):
        picker = self._picker(max_per_stage=10)
        picks = [picker.choose("S3").action_id for _ in range(6)]
        for left, right in zip(picks, picks[1:]):
            self.assertNotEqual(left, right, picks)
        # 固定 seed 的可复现序列
        other = self._picker(max_per_stage=10)
        self.assertEqual(picks, [other.choose("S3").action_id for _ in range(6)])

    def test_max_per_stage_and_reset(self):
        picker = self._picker(max_per_stage=1)
        self.assertIsNotNone(picker.choose("S3"))
        self.assertIsNone(picker.choose("S3"))
        self.assertEqual(picker.count("S3"), 1)
        self.assertEqual(self.events.by_type("reward_gesture_skipped")[-1]["reason"],
                         "max_per_stage")
        picker.reset_stage("S3")
        self.assertIsNotNone(picker.choose("S3"))

    def test_disabled_returns_none(self):
        picker = self._picker(enabled=False)
        self.assertIsNone(picker.choose("S3"))
        self.assertEqual(self.events.by_type("reward_gesture_skipped")[-1]["reason"],
                         "disabled")

    def test_unsupported_pool_falls_back_and_logs(self):
        picker = self._picker(pool=["H10", "H11"], max_per_stage=2)
        choice = picker.choose("S3", supported={"H05"})
        self.assertIsNotNone(choice)
        self.assertEqual(choice.action_id, "H05")
        self.assertEqual(choice.fallback_from, "H10")
        fallback = self.events.by_type("reward_gesture_fallback")[-1]
        self.assertEqual(fallback["hand_action_id"], "H05")
        self.assertEqual(fallback["fallback_from"], "H10")

    def test_no_supported_fallback_skips_without_faking(self):
        picker = self._picker(pool=["H10", "H11"])
        choice = picker.choose("S3", supported={"H01"})
        self.assertIsNone(choice)
        self.assertEqual(self.events.by_type("reward_gesture_skipped")[-1]["reason"],
                         "unsupported")

    def test_touch_actions_use_shared_highfive_bridge(self):
        self.assertEqual(TOUCH_ACTIONS["H09"], "high_five")
        self.assertEqual(TOUCH_ACTIONS["T01"], "high_five")
        self.assertIn("H09", SCREEN_CUES)
        picker = self._picker(pool=["H09"], max_per_stage=1)
        choice = picker.choose("S4", supported={"H09"})
        self.assertTrue(choice.is_touch)
        self.assertEqual(choice.touch_action, "high_five")


if __name__ == "__main__":
    unittest.main()

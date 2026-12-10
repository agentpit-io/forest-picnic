"""G01 规则分类器与多帧稳定门单测（纯逻辑，不碰 Qt/摄像头）。"""
from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from g01_fixtures import landmarks, observation
from services.rps_classifier import (
    PAPER,
    ROCK,
    SCISSORS,
    UNKNOWN,
    RpsConfig,
    RpsResult,
    RpsStabilizer,
    build_rps_config,
    classify_landmarks,
    classify_observation,
    palm_facing_score,
)


class ClassifyTest(unittest.TestCase):
    def test_three_basic_gestures(self):
        self.assertEqual(classify_landmarks(landmarks("rock")).gesture, ROCK)
        self.assertEqual(classify_landmarks(landmarks("paper")).gesture, PAPER)
        self.assertEqual(classify_landmarks(landmarks("scissors")).gesture,
                         SCISSORS)

    def test_scale_invariance(self):
        for scale in (0.45, 0.8, 1.0, 1.35, 1.8):
            with self.subTest(scale=scale):
                self.assertEqual(
                    classify_landmarks(landmarks("rock", scale=scale)).gesture,
                    ROCK)
                self.assertEqual(
                    classify_landmarks(landmarks("paper", scale=scale)).gesture,
                    PAPER)
                self.assertEqual(
                    classify_landmarks(
                        landmarks("scissors", scale=scale)).gesture,
                    SCISSORS)

    def test_left_right_hand_and_mild_rotation(self):
        for mirror in (False, True):
            for angle in (-15, -7, 0, 6, 14):
                with self.subTest(mirror=mirror, angle=angle):
                    self.assertEqual(
                        classify_landmarks(landmarks(
                            "scissors", mirror=mirror,
                            angle_deg=angle)).gesture, SCISSORS)
                    self.assertEqual(
                        classify_landmarks(landmarks(
                            "paper", mirror=mirror,
                            angle_deg=angle)).gesture, PAPER)

    def test_unknown_when_three_fingers(self):
        result = classify_landmarks(landmarks("three"))
        self.assertEqual(result.gesture, UNKNOWN)
        self.assertEqual(result.reason, "ambiguous_fingers")

    def test_unknown_when_scissors_tips_not_spread(self):
        result = classify_landmarks(landmarks("scissors_together"))
        self.assertEqual(result.gesture, UNKNOWN)
        self.assertIn(result.reason, ("fingers_not_spread", "ambiguous_fingers"))

    def test_low_score_returns_unknown(self):
        result = classify_landmarks(landmarks("rock"), hand_score=0.2)
        self.assertEqual(result.gesture, UNKNOWN)
        self.assertEqual(result.reason, "low_hand_score")

    def test_invalid_or_occluded_landmarks(self):
        self.assertEqual(classify_landmarks([]).reason, "invalid_landmarks")
        bad = [point[:2] for point in landmarks("paper")]
        bad[3] = (float("nan"), 0.5)
        self.assertEqual(classify_landmarks(bad).reason, "invalid_landmarks")
        tiny = landmarks("paper", scale=0.05)
        self.assertEqual(classify_landmarks(tiny).reason, "occluded")

    def test_outside_roi_is_not_a_failure_gesture(self):
        result = classify_landmarks(
            landmarks("rock", cx=0.02, cy=0.50), center=(0.02, 0.50))
        self.assertEqual(result.gesture, UNKNOWN)
        self.assertEqual(result.reason, "outside_roi")

    def test_palm_orientation_rejects_edge_on_hand(self):
        points = list(landmarks("paper"))
        # 让掌根→食指根 / 掌根→小指根出现明显的深度差：手掌侧对镜头。
        points[0] = (points[0][0], points[0][1], 0.0)
        points[5] = (points[5][0], points[5][1], 0.80)
        points[17] = (points[17][0], points[17][1], -0.80)
        self.assertLess(palm_facing_score(points), 0.30)
        result = classify_landmarks(points)
        self.assertEqual(result.gesture, UNKNOWN)
        self.assertEqual(result.reason, "palm_orientation")

    def test_gesture_label_conflict_guard_is_optional(self):
        points = landmarks("paper")
        plain = classify_landmarks(points, gesture_label="fist")
        self.assertEqual(plain.gesture, PAPER)
        guarded = classify_landmarks(
            points, gesture_label="fist",
            config=RpsConfig(use_gesture_label=True))
        self.assertEqual(guarded.gesture, UNKNOWN)
        self.assertEqual(guarded.reason, "label_conflict")
        agreeing = classify_landmarks(
            points, gesture_label="open_palm",
            config=RpsConfig(use_gesture_label=True))
        self.assertEqual(agreeing.gesture, PAPER)

    def test_classify_observation(self):
        self.assertEqual(classify_observation(observation("rock")).gesture, ROCK)
        empty = observation("rock")
        empty = empty.__class__(**{**empty.__dict__, "landmarks": ()})
        result = classify_observation(empty)
        self.assertEqual(result.gesture, UNKNOWN)
        self.assertEqual(result.reason, "no_landmarks")

    def test_config_builder_tolerates_bad_values(self):
        cfg = build_rps_config({"stability_frames": "x", "roi": [1, 2],
                                "min_confidence": 0.7})
        self.assertIsInstance(cfg, RpsConfig)
        self.assertEqual(cfg.min_confidence, 0.7)
        self.assertEqual(cfg.stability_frames, 4)


class StabilizerTest(unittest.TestCase):
    def setUp(self):
        self.cfg = RpsConfig(stability_frames=3, dwell_ms=200, cooldown_ms=500)
        self.gate = RpsStabilizer(self.cfg)

    @staticmethod
    def result(gesture):
        return RpsResult(gesture, 0.9, "ok")

    def test_single_frame_never_confirms(self):
        decision = self.gate.observe(self.result(ROCK), 0.0)
        self.assertFalse(decision.stable)
        self.assertEqual(decision.candidate, ROCK)
        self.assertEqual(decision.frames, 1)

    def test_stable_requires_frames_and_dwell(self):
        self.assertFalse(self.gate.observe(self.result(ROCK), 0.0).stable)
        self.assertFalse(self.gate.observe(self.result(ROCK), 0.1).stable)
        # 第 3 帧但停留时间不足 200ms
        self.assertFalse(self.gate.observe(self.result(ROCK), 0.15).stable)
        stable = self.gate.observe(self.result(ROCK), 0.25)
        self.assertTrue(stable.stable)
        self.assertEqual(stable.gesture, ROCK)

    def test_conflicting_frames_never_confirm(self):
        for gesture, now in ((ROCK, 0.0), (ROCK, 0.1), (PAPER, 0.2),
                             (ROCK, 0.3), (PAPER, 0.4), (PAPER, 0.5)):
            self.assertFalse(self.gate.observe(self.result(gesture), now).stable)

    def test_unknown_resets_candidate(self):
        self.gate.observe(self.result(ROCK), 0.0)
        self.gate.observe(self.result(ROCK), 0.1)
        decision = self.gate.observe(self.result(UNKNOWN), 0.2)
        self.assertFalse(decision.stable)
        self.assertEqual(decision.candidate, UNKNOWN)
        self.assertEqual(self.gate.frames_seen, 0)

    def test_cooldown_and_reset(self):
        for now in (0.0, 0.1, 0.25):
            decision = self.gate.observe(self.result(ROCK), now)
        self.assertTrue(decision.stable)
        # 冷却期内即使继续稳定也不重复确认
        cooled = self.gate.observe(self.result(ROCK), 0.3)
        self.assertFalse(cooled.stable)
        self.assertEqual(cooled.reason, "cooldown")
        self.gate.reset(keep_cooldown=False)
        for now in (1.0, 1.1, 1.3):
            decision = self.gate.observe(self.result(ROCK), now)
        self.assertTrue(decision.stable)

    def test_feed_convenience(self):
        self.assertFalse(self.gate.feed(ROCK, 0.0).stable)
        self.assertFalse(self.gate.feed(ROCK, 0.1).stable)
        self.assertTrue(self.gate.feed(ROCK, 0.3).stable)
        self.assertFalse(self.gate.feed("NOPE", 0.4).stable)


if __name__ == "__main__":
    unittest.main()

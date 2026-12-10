"""判定层纯单元测试：不碰摄像头、不连服务、不用 Qt。"""
from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from services.hand_gesture_rules import (
    HandObservation,
    HandRuleConfig,
    HandRuleEngine,
    StableGate,
    build_rule_config,
    classify_proximity,
    classify_zone,
    count_direction_reversals,
    detect_motion,
    in_roi,
    pick_primary,
)


def hand(x=0.5, y=0.5, gesture="open_palm", confidence=0.9, score=0.95,
         size=0.09, handedness="Right"):
    return HandObservation(
        handedness=handedness, score=score, gesture=gesture,
        gesture_confidence=confidence, open_palm=gesture == "open_palm",
        fist=gesture == "fist", palm_center=(x, y), palm_size=size)


def kinds(state):
    return [signal.kind for signal in state.signals]


class PureFunctionTest(unittest.TestCase):
    def test_pick_primary_single_and_low_score(self):
        best, ambiguous = pick_primary([hand(score=0.9)])
        self.assertIsNotNone(best)
        self.assertFalse(ambiguous)
        best, _ = pick_primary([hand(score=0.3)])
        self.assertIsNone(best)

    def test_pick_primary_ambiguous_only_when_zones_differ(self):
        left = hand(x=0.1, score=0.95)
        right = hand(x=0.9, score=0.92)
        best, ambiguous = pick_primary([left, right])
        self.assertIs(best, left)
        self.assertTrue(ambiguous)
        # 分数接近但在同一区域：不判 ambiguous，仍选最高分。
        near_a = hand(x=0.5, score=0.95)
        near_b = hand(x=0.55, score=0.92)
        _, ambiguous = pick_primary([near_a, near_b])
        self.assertFalse(ambiguous)

    def test_classify_zone_boundaries_and_hysteresis(self):
        self.assertEqual(classify_zone(0.37), "left")
        self.assertEqual(classify_zone(0.39), "center")
        self.assertEqual(classify_zone(0.61), "center")
        self.assertEqual(classify_zone(0.63), "right")
        # 0.02 滞回：已经在中区时 0.39 不跳回左区。
        self.assertEqual(classify_zone(0.39, previous="center"), "center")
        self.assertEqual(classify_zone(0.39, previous="left"), "left")

    def test_in_roi_and_config_builder(self):
        self.assertTrue(in_roi((0.4, 0.6), (0.18, 0.45, 0.50, 0.45)))
        self.assertFalse(in_roi((0.9, 0.6), (0.18, 0.45, 0.50, 0.45)))
        cfg = build_rule_config({"point_frames": 5, "basket_roi": [0, 0, 1, 1]})
        self.assertEqual(cfg.point_frames, 5)
        self.assertEqual(cfg.basket_roi, (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(build_rule_config({}).ok_max_per_stage, 2)

    def test_motion_and_reversal_helpers(self):
        self.assertEqual(detect_motion(
            [(0.0, 0.09), (0.4, 0.10), (0.8, 0.115)]), "approach")
        self.assertEqual(detect_motion(
            [(0.0, 0.15), (0.4, 0.14), (0.8, 0.12)]), "retreat")
        self.assertEqual(detect_motion(
            [(0.0, 0.09), (0.4, 0.091), (0.8, 0.09)]), "steady")
        # 上-下-上-下：3 次反转。
        points = [(0.0, 0.5), (0.1, 0.6), (0.2, 0.4), (0.3, 0.6), (0.4, 0.4)]
        self.assertEqual(count_direction_reversals(points, 0.03), 3)
        monotonic = [(index * 0.1, 0.1 + index * 0.05) for index in range(6)]
        self.assertEqual(count_direction_reversals(monotonic, 0.03), 0)

    def test_proximity_hysteresis(self):
        cfg = HandRuleConfig()
        self.assertEqual(classify_proximity(0.13, 0.10, config=cfg), "near")
        self.assertEqual(classify_proximity(0.118, 0.10, previous="near",
                                            config=cfg), "near")
        self.assertEqual(classify_proximity(0.11, 0.10, previous="near",
                                            config=cfg), "normal")
        self.assertEqual(classify_proximity(0.08, 0.10, config=cfg), "far")
        # 无基线时用绝对兜底。
        self.assertEqual(classify_proximity(0.15, 0.0, config=cfg),
                         "very_near")


class StableGateTest(unittest.TestCase):
    def test_frames_dwell_cooldown_and_rearm(self):
        gate = StableGate(frames=3, dwell_ms=250, cooldown_ms=500)
        self.assertFalse(gate.feed(True, 0.0))
        self.assertFalse(gate.feed(True, 0.125))
        self.assertTrue(gate.feed(True, 0.25))
        # 触发后保持 active 不重复。
        self.assertFalse(gate.feed(True, 0.50))
        # 重新武装 + 冷却内不触发。
        gate.feed(False, 0.6)
        for index in range(4):
            gate.feed(True, 0.6 + index * 0.125)
        self.assertFalse(gate.feed(True, 0.99))
        # 冷却过后再稳定 3 帧才触发。
        gate.feed(False, 1.2)
        self.assertFalse(gate.feed(True, 1.3))
        self.assertFalse(gate.feed(True, 1.4))
        self.assertTrue(gate.feed(True, 1.55))


class EngineTest(unittest.TestCase):
    def _run(self, engine, frames, start=0.0, step=0.125):
        """按 (hands, duration) 喂帧，返回所有信号 + 最后状态。"""
        now = start
        signals = []
        state = engine.snapshot()
        for hands in frames:
            state = engine.update(hands, now=now)
            signals.extend(state.signals)
            now += step
        return signals, state

    def test_present_and_point(self):
        engine = HandRuleEngine()
        frames = [[hand(x=0.2, gesture="point", confidence=0.9)]
                  for _ in range(6)]
        signals, state = self._run(engine, frames)
        names = [signal.kind for signal in signals]
        self.assertIn("present", names)
        self.assertIn("point", names)
        point = [signal for signal in signals if signal.kind == "point"][0]
        self.assertEqual(point.zone, "left")

    def test_point_rejects_fast_sweep_and_low_confidence(self):
        engine = HandRuleEngine()
        frames = [[hand(x=0.2 if index % 2 else 0.27,
                        gesture="point", confidence=0.9)]
                  for index in range(8)]
        signals, _ = self._run(engine, frames)
        self.assertNotIn("point", [signal.kind for signal in signals])

        engine = HandRuleEngine()
        frames = [[hand(x=0.2, gesture="point", confidence=0.5)]
                  for _ in range(8)]
        signals, _ = self._run(engine, frames)
        self.assertNotIn("point", [signal.kind for signal in signals])

    def test_open_palm_and_cooldown(self):
        engine = HandRuleEngine()
        frames = [[hand()] for _ in range(6)]
        signals, _ = self._run(engine, frames)
        self.assertEqual([s.kind for s in signals].count("open_palm"), 1)

        # 手放下再张开，冷却内不再提示。
        engine2 = HandRuleEngine()
        self._run(engine2, [[hand()] for _ in range(6)])
        self._run(engine2, [[hand(gesture="fist")] for _ in range(4)],
                  start=1.0)
        signals, _ = self._run(engine2, [[hand()] for _ in range(6)],
                               start=1.6)
        self.assertNotIn("open_palm", [s.kind for s in signals])

    def test_ok_and_thumbs_limit_two_per_stage(self):
        engine = HandRuleEngine()
        now = 0.0
        emitted = []
        for _ in range(3):
            for _ in range(6):
                state = engine.update([hand(gesture="ok")], now=now,
                                      context="stage5")
                emitted.extend(s.kind for s in state.signals)
                now += 0.125
            # 手放下 + 等过 5 秒冷却。
            for _ in range(4):
                engine.update([hand(gesture="fist")], now=now,
                              context="stage5")
                now += 0.125
            now += 5.2
        self.assertEqual(emitted.count("ok"), 2)

        engine = HandRuleEngine()
        signals, _ = self._run(
            engine, [[hand(gesture="thumbs_up")] for _ in range(6)])
        self.assertIn("thumbs_up", [s.kind for s in signals])

    def test_wave_requires_reversals_not_monotonic(self):
        engine = HandRuleEngine()
        frames = [[hand(x=0.4 if index % 2 == 0 else 0.6)]
                  for index in range(16)]
        signals, _ = self._run(engine, frames)
        self.assertEqual([s.kind for s in signals].count("wave"), 1)

        engine = HandRuleEngine()
        frames = [[hand(x=0.2 + index * 0.03)] for index in range(16)]
        signals, _ = self._run(engine, frames)
        self.assertNotIn("wave", [s.kind for s in signals])

    def test_basket_enter_exit_and_cooldown(self):
        engine = HandRuleEngine()
        inside = [[hand(x=0.4, y=0.6, gesture="fist")] for _ in range(5)]
        signals, _ = self._run(engine, inside)
        self.assertIn("basket_enter", [s.kind for s in signals])

        outside = [[hand(x=0.9, y=0.2, gesture="fist")] for _ in range(3)]
        signals, _ = self._run(engine, outside, start=0.7)
        self.assertIn("basket_exit", [s.kind for s in signals])

        # 8 秒冷却内再次进入：不再触发。
        signals, _ = self._run(engine, inside, start=1.2)
        self.assertNotIn("basket_enter", [s.kind for s in signals])

    def test_baseline_approach_retreat(self):
        engine = HandRuleEngine()
        now = 0.0
        for _ in range(14):
            state = engine.update([hand(size=0.09)], now=now)
            now += 0.125
        self.assertAlmostEqual(state.baseline, 0.09, places=3)

        signals = []
        for size in (0.10, 0.11, 0.115, 0.12):
            state = engine.update([hand(size=size)], now=now)
            signals.extend(state.signals)
            now += 0.125
        self.assertIn("approach", [s.kind for s in signals])

        signals = []
        for size in (0.095, 0.085, 0.075, 0.07):
            state = engine.update([hand(size=size)], now=now)
            signals.extend(state.signals)
            now += 0.125
        self.assertIn("retreat", [s.kind for s in signals])

    def test_absent_resets_and_fires_once(self):
        engine = HandRuleEngine()
        self._run(engine, [[hand()] for _ in range(5)])
        now = 0.7
        produced = []
        for _ in range(8):
            state = engine.update([], now=now)
            produced.extend(s.kind for s in state.signals)
            now += 0.125
        self.assertEqual(produced.count("absent"), 1)
        self.assertFalse(state.seen)

    def test_time_jump_resets_without_false_trigger(self):
        engine = HandRuleEngine()
        self._run(engine, [[hand()] for _ in range(5)])
        state = engine.update([hand()], now=10.0)
        # 时间跳跃 >2 秒：先重置，不会沿用旧帧数触发。
        self.assertFalse(state.seen)
        self.assertEqual(state.signals, ())

    def test_ambiguous_hand_suppresses_actions(self):
        engine = HandRuleEngine()
        both = [[hand(x=0.1, score=0.95), hand(x=0.9, score=0.94)]
                for _ in range(8)]
        signals, state = self._run(engine, both)
        actions = [s.kind for s in signals
                   if s.kind not in ("present", "absent", "zone")]
        self.assertEqual(actions, [])
        self.assertTrue(state.ambiguous)

    def test_service_unavailable_returns_no_signal(self):
        engine = HandRuleEngine()
        state = engine.update(None, now=1.0)
        self.assertFalse(state.available)
        self.assertEqual(state.signals, ())


if __name__ == "__main__":
    unittest.main()

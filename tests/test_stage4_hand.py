"""阶段四：张开手只提示，视觉靠近绝不等于击掌成功。"""
from __future__ import annotations

import copy
import tempfile
import time
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog
from core.session import Session
from core.state_machine_stage4 import Stage4Machine, Stage4State
from fakes import (
    FakeASR, FakeHand, FakeHandRuntime, FakeScheduler, FakeUI, FakeVoice,
)
from services.hand_gesture_rules import HandSignal, HandState
from services.reward_gestures import RewardGesturePicker
from stages.stage4 import Stage4Controller


class UnavailableVision:
    available = False

    def detect_once(self):
        return None

    def close(self):
        self.available = False


def hand_state(kind="open_palm", gesture="open_palm", proximity="normal"):
    return HandState(
        available=True, seen=True, ambiguous=False, primary=None,
        zone="center", motion="steady", proximity=proximity,
        gesture=gesture, palm_size=0.12, baseline=0.09,
        signals=(HandSignal(kind, gesture=gesture, zone="center"),),
        ts=time.monotonic())


class Stage4HandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage4"].update({"intro_ms": 50, "tt_turn_ms": 50,
                                   "placed_ms": 50, "transition_ms": 50,
                                   "asr_retry_ms": 50, "hand_cue_ms": 5,
                                   "vision_actions": {"conflict_window_s": 6.0}})
        self.cfg["hand_vision"]["enabled"] = True
        self.cfg["parent_mode"]["hand_hints_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(
            Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-4h")
        self.session = Session.new("sess-4h")
        self.machine = Stage4Machine()
        self.ui = FakeUI()
        self.voice = FakeVoice()
        self.hand = FakeHand(supports_touch=True)
        self.scheduler = FakeScheduler()
        self.runtime = FakeHandRuntime(self.cfg)
        self.controller = Stage4Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg,
            rewards=RewardGesturePicker({"enabled": False}, events=self.events),
            asr=FakeASR(), vision_actions=UnavailableVision(),
            hand_runtime=self.runtime)
        self.controller.start()
        self.controller.choose("me", channel="touch")
        self.assertEqual(self.machine.state, Stage4State.S4_TURN_CHILD)

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def ready_views(self):
        return [view for view in self.ui.views
                if view.prompt_id == "S4_HAND_READY_01"]

    def test_open_palm_only_highlights_and_prompts(self):
        round_index = self.machine.round_index
        placed = list(self.machine.placed)
        self.controller.on_hand_state(hand_state("open_palm"))
        self.assertEqual(len(self.ready_views()), 1)
        self.assertIn("ready", self.ui.highlights)
        self.assertEqual(self.machine.round_index, round_index)
        self.assertEqual(self.machine.placed, placed)
        self.assertEqual(self.machine.state, Stage4State.S4_TURN_CHILD)
        self.assertEqual(self.rows("hand_ready_cue")[-1]["source"],
                         "hand_vision")

    def test_tt_turn_open_palm_is_ignored(self):
        self.machine._set_state(Stage4State.S4_TURN_TT, "test")
        self.assertEqual(self.machine.state, Stage4State.S4_TURN_TT)
        before = len(self.ready_views())
        self.controller.on_hand_state(hand_state("open_palm"))
        self.assertEqual(len(self.ready_views()), before)

    def test_ready_cue_max_two_per_stage(self):
        for _ in range(3):
            self.controller.on_hand_state(hand_state("open_palm"))
        self.assertEqual(len(self.ready_views()), 2)
        throttled = [row for row in self.rows("hand_vision_signal")
                     if row.get("outcome") == "throttled"]
        self.assertTrue(throttled)

    def test_visual_approach_only_logs_and_cues(self):
        self.controller._touch_hand_action = "high_five"
        self.controller.on_hand_state(hand_state("approach", "open_palm",
                                                 "near"))
        self.assertTrue(self.rows("highfive_visual_approach"))
        self.assertIn("团团在等你", self.ui.hand_cues)
        self.assertEqual(self.rows("stage4_highfive_success"), [])
        self.assertFalse(any(action == "H09" for action in self.hand.actions()))
        # 同一次 H09 等待只提示一次。
        before = len(self.rows("highfive_visual_approach"))
        self.controller.on_hand_state(hand_state("very_near", "open_palm",
                                                 "very_near"))
        self.assertEqual(len(self.rows("highfive_visual_approach")), before)

    def test_touch_remains_only_success_source(self):
        self.controller._touch_hand_action = "high_five"
        self.controller.on_touch_detected({"action": "high_five",
                                           "fingers": 3})
        self.assertTrue(self.rows("stage4_highfive_success"))
        self.assertNotIn("击掌成功", [view.subtitle for view in self.ui.views
                                      if view.prompt_id == "S4_HAND_READY_01"])

    def test_visual_near_without_touch_times_out_quietly(self):
        self.controller._touch_hand_action = "high_five"
        self.controller.on_hand_state(hand_state("very_near", "open_palm",
                                                 "very_near"))
        self.controller.on_hand_result("timeout")
        self.assertIn("H08", self.hand.actions())
        self.assertEqual(self.rows("stage4_highfive_success"), [])
        self.assertEqual(self.machine.state, Stage4State.S4_TURN_CHILD)

    def test_hand_disabled_keeps_round_machine_unchanged(self):
        self.cfg["parent_mode"]["hand_hints_enabled"] = False
        before = len(self.ready_views())
        self.controller.on_hand_state(hand_state("open_palm"))
        self.assertEqual(len(self.ready_views()), before)
        self.assertTrue(self.controller.choose("ready", channel="touch"))
        self.assertIs(self.machine.state, Stage4State.S4_PLACED)


if __name__ == "__main__":
    unittest.main()

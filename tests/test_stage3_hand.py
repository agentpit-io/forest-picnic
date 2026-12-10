"""阶段三：手部指向只出确认卡，绝不直接找到物品。"""
from __future__ import annotations

import copy
import tempfile
import time
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog
from core.prompts_stage3 import (
    HIGH_PRIORITY_STAGE3, S3_CLARIFY_01, S3_START_01, VOCABULARY_STAGE3,
)
from core.session import Session
from core.state_machine_stage3 import Stage3Machine, Stage3State
from fakes import (
    FakeASR, FakeHand, FakeHandRuntime, FakeScheduler, FakeUI, FakeVoice,
)
from services.hand_gesture_rules import HandSignal, HandState
from services.reward_gestures import RewardGesturePicker
from stages.stage3 import Stage3Controller


class UnavailableVision:
    available = False

    def detect_once(self):
        return None

    def close(self):
        self.available = False


def hand_state(kind="point", zone="left"):
    return HandState(
        available=True, seen=True, ambiguous=False, primary=None,
        zone=zone, motion="steady", proximity="normal", gesture="point",
        palm_size=0.09, baseline=0.09,
        signals=(HandSignal(kind, gesture="point", zone=zone),),
        ts=time.monotonic())


class Stage3HandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage3"].update({"transition_ms": 50, "asr_retry_ms": 50,
                                   "hand_cue_ms": 5, "explore_ms": 900000,
                                   "vision_actions": {
                                       "conflict_window_s": 6.0,
                                       "debounce_hits": 2}})
        self.cfg["hand_vision"]["enabled"] = True
        self.cfg["parent_mode"]["hand_hints_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(
            Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-3h")
        self.session = Session.new("sess-3h")
        self.machine = Stage3Machine()
        self.ui = FakeUI()
        self.voice = FakeVoice()
        self.hand = FakeHand()
        self.scheduler = FakeScheduler()
        self.runtime = FakeHandRuntime(self.cfg)
        self.controller = Stage3Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg,
            rewards=RewardGesturePicker({"enabled": False}, events=self.events),
            asr=FakeASR(vocabulary=VOCABULARY_STAGE3,
                        high_priority=HIGH_PRIORITY_STAGE3),
            vision_actions=UnavailableVision(),
            hand_runtime=self.runtime)
        self.controller.start()

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def test_point_left_proposes_leaf_confirmation_only(self):
        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertEqual(self.machine.state, Stage3State.S3_CONFIRM)
        self.assertEqual(self.machine.confirm_item, "leaf")
        self.assertEqual(self.ui.last_view.prompt_id, "S3_CONFIRM_01")
        self.assertEqual(self.machine.found_items, [])
        row = self.rows("hand_vision_signal")[-1]
        self.assertEqual(row["signal"], "point")
        self.assertEqual(row["outcome"], "proposed")
        self.assertNotIn("score", row)

    def test_confirm_yes_finds_and_change_returns_to_explore(self):
        self.controller.on_hand_state(hand_state("point", "center"))
        self.assertEqual(self.machine.confirm_item, "cloth")
        self.assertTrue(self.controller.choose("yes", channel="touch"))
        self.assertIn("cloth", self.machine.found_items)
        self.assertIs(self.machine.state, Stage3State.S3_FOUND)
        self.controller.choose("continue", channel="touch")
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)

        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertTrue(self.controller.choose("change", channel="touch"))
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertNotIn("leaf", self.machine.found_items)

    def test_zone_mapping_center_and_right(self):
        self.controller.on_hand_state(hand_state("point", "center"))
        self.assertEqual(self.machine.confirm_item, "cloth")
        self.controller.choose("change")
        time.sleep(0.01)
        self.controller._hand_rearm_at = 0.0
        self.controller.on_hand_state(hand_state("point", "right"))
        self.assertEqual(self.machine.confirm_item, "rabbit")

    def test_touch_conflict_shows_clarify_cards(self):
        self.controller.choose("rabbit", channel="touch")
        self.controller.choose("continue", channel="touch")
        self.controller._hand_rearm_at = 0.0
        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertEqual(self.ui.last_view.prompt_id, S3_CLARIFY_01)
        self.assertEqual(set(self.ui.last_view.choices), {"rabbit", "leaf"})
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)

    def test_already_found_reuses_already_prompt(self):
        self.controller.choose("leaf", channel="touch")
        self.controller.choose("continue", channel="touch")
        self.controller._hand_rearm_at = 0.0
        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertEqual(self.ui.last_view.prompt_id, "S3_ALREADY_01")
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertEqual(self.machine.found_items, ["leaf"])

    def test_confirm_pauses_rules_until_resolved(self):
        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertEqual(self.machine.state, Stage3State.S3_CONFIRM)
        self.controller.on_hand_state(hand_state("point", "right"))
        # 确认卡未解决：第二次指向不改变候选。
        self.assertEqual(self.machine.confirm_item, "leaf")

    def test_confirm_timeout_returns_to_main_prompt(self):
        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertTrue(self.scheduler.has("hand_confirm_timeout"))
        self.scheduler.fire("hand_confirm_timeout")
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertEqual(self.ui.last_view.prompt_id, S3_START_01)

    def test_hand_disabled_keeps_touch_path(self):
        self.cfg["parent_mode"]["hand_hints_enabled"] = False
        self.controller._hand_rearm_at = 0.0
        self.controller.on_hand_state(hand_state("point", "left"))
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertTrue(self.controller.choose("cloth", channel="touch"))


if __name__ == "__main__":
    unittest.main()

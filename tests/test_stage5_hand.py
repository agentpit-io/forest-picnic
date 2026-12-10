"""阶段五：OK/竖拇指只提示或确认加分，绝不映射心情。"""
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
from core.state_machine_stage5 import Stage5Machine, Stage5State
from fakes import (
    FakeASR, FakeHand, FakeHandRuntime, FakeScheduler, FakeUI, FakeVoice,
)
from services.hand_gesture_rules import HandSignal, HandState
from stages.stage5 import Stage5Controller


class UnavailableVision:
    available = False

    def detect_once(self):
        return None

    def close(self):
        self.available = False


def hand_state(kind="ok", gesture="ok"):
    return HandState(
        available=True, seen=True, ambiguous=False, primary=None,
        zone="center", motion="steady", proximity="normal",
        gesture=gesture, palm_size=0.10, baseline=0.09,
        signals=(HandSignal(kind, gesture=gesture, zone="center"),),
        ts=time.monotonic())


class Stage5HandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage5"].update({"done_ms": 50, "transition_ms": 50,
                                   "asr_retry_ms": 50, "hand_cue_ms": 5})
        self.cfg["hand_vision"]["enabled"] = True
        self.cfg["parent_mode"]["hand_hints_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(
            Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-5h")
        self.session = Session.new("sess-5h")
        self.machine = Stage5Machine()
        self.ui = FakeUI()
        self.voice = FakeVoice()
        self.hand = FakeHand()
        self.scheduler = FakeScheduler()
        self.runtime = FakeHandRuntime(self.cfg)
        self.controller = Stage5Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, asr=FakeASR(),
            vision_actions=UnavailableVision(), hand_runtime=self.runtime)
        self.controller.start()

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def choose_views(self):
        return [view for view in self.ui.views
                if view.prompt_id == "S5_HAND_CHOOSE_01"]

    def test_ok_prompts_without_setting_mood(self):
        self.controller.on_hand_state(hand_state("ok"))
        self.assertEqual(len(self.choose_views()), 1)
        self.assertIsNone(self.machine.mood)
        self.assertIs(self.machine.state, Stage5State.S5_ASK)
        for mood in ("m_continue", "m_rest", "m_help", "m_change",
                     "m_no", "m_unknown"):
            self.assertIn(mood, self.ui.highlights)

    def test_thumbs_up_prompts_but_fist_and_point_do_not(self):
        self.controller.on_hand_state(
            hand_state("thumbs_up", "thumbs_up"))
        self.assertEqual(len(self.choose_views()), 1)
        self.controller._hand_rearm_at = 0.0
        self.controller.on_hand_state(hand_state("open_palm", "open_palm"))
        self.controller.on_hand_state(hand_state("point", "point"))
        self.assertEqual(len(self.choose_views()), 1)
        self.assertIsNone(self.machine.mood)

    def test_choice_bonus_does_not_change_mood_or_rest(self):
        self.assertTrue(self.controller.choose("m_rest", channel="touch"))
        self.assertEqual(self.machine.mood, "m_rest")
        self.assertIs(self.machine.state, Stage5State.S5_REST)
        stopped = [entry for entry in self.runtime.stages
                   if entry == ("S5", False)]
        self.assertTrue(stopped)
        # 休息中 2 秒内的 OK：只记加分，不改休息/不发机械手奖励。
        calls_before = list(self.hand.calls)
        self.controller.on_hand_state(hand_state("ok"))
        self.assertTrue(self.rows("hand_confirm_bonus"))
        self.assertEqual(self.hand.calls, calls_before)
        self.assertEqual(self.machine.mood, "m_rest")
        self.assertIs(self.machine.state, Stage5State.S5_REST)

    def test_no_and_stop_stop_sampling(self):
        self.assertTrue(self.controller.choose("m_no", channel="touch"))
        self.assertIn(("S5", False), self.runtime.stages)
        self.controller._set_hand_runtime_active(True)
        self.assertTrue(self.controller.choose("stop", channel="touch"))
        self.assertIn(("S5", False), self.runtime.stages)

    def test_max_two_prompts_per_stage(self):
        self.controller.on_hand_state(hand_state("ok"))
        self.controller.on_hand_state(hand_state("thumbs_up", "thumbs_up"))
        self.controller.on_hand_state(hand_state("ok"))
        self.assertEqual(len(self.choose_views()), 2)
        self.assertTrue([row for row in self.rows("hand_vision_signal")
                         if row.get("outcome") == "throttled"])

    def test_logs_have_no_emotion_or_face_fields(self):
        self.controller.on_hand_state(hand_state("ok"))
        forbidden = ("emotion", "gaze", "attention", "face", "score",
                     "palm_center", "landmarks", "frame", "image")
        for row in self.rows("hand_vision_signal"):
            for key in forbidden:
                self.assertNotIn(key, row)

    def test_hand_disabled_keeps_mood_cards(self):
        self.cfg["parent_mode"]["hand_hints_enabled"] = False
        self.controller.on_hand_state(hand_state("ok"))
        self.assertEqual(self.choose_views(), [])
        self.assertIsNone(self.machine.mood)
        self.assertTrue(self.controller.choose("m_continue", channel="touch"))


if __name__ == "__main__":
    unittest.main()

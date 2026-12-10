"""阶段六：默认不采样；开启后挥手/靠近只做提前量，真实击掌由成人确认。"""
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
from core.state_machine_stage6 import Stage6Machine, Stage6State
from fakes import (
    FakeASR, FakeHand, FakeHandRuntime, FakeScheduler, FakeUI, FakeVoice,
)
from services.hand_gesture_rules import HandSignal, HandState
from services.hand_vision_runtime import HandVisionRuntime
from services.reward_gestures import RewardGesturePicker
from stages.stage6 import Stage6Controller


class UnavailableVision:
    available = False

    def detect_once(self):
        return None

    def close(self):
        self.available = False


def hand_state(kind="wave", gesture="open_palm", zone="center",
               proximity="normal"):
    return HandState(
        available=True, seen=True, ambiguous=False, primary=None,
        zone=zone, motion="steady", proximity=proximity,
        gesture=gesture, palm_size=0.13, baseline=0.09,
        signals=(HandSignal(kind, gesture=gesture, zone=zone),),
        ts=time.monotonic())


class Stage6HandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage6"].update({"summary_ms": 50, "summary_hold_ms": 50,
                                   "scene_ms": 50, "asr_retry_ms": 50,
                                   "hand_cue_ms": 5})
        self.cfg["hand_vision"]["enabled"] = True
        self.cfg["parent_mode"]["hand_hints_enabled"] = True
        self.cfg["parent_mode"]["touch_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(
            Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-6h")
        self.session = Session.new("sess-6h")
        self.machine = Stage6Machine()
        self.ui = FakeUI()
        self.voice = FakeVoice()
        self.hand = FakeHand(supports_touch=True)
        self.scheduler = FakeScheduler()
        self.runtime = FakeHandRuntime(self.cfg)
        self.controller = Stage6Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg,
            rewards=RewardGesturePicker({"enabled": False}, events=self.events),
            asr=FakeASR(), vision_actions=UnavailableVision(),
            hand_runtime=self.runtime)
        self.controller.start()
        self.controller.choose("continue", channel="touch")
        self.assertEqual(self.machine.state, Stage6State.S6_CHOOSE)

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def test_default_stage6_is_not_sampled(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["camera"]["enabled"] = True
        # DEFAULTS 里 stage_enabled[6] = False：成人不打开就永不采样。
        cfg["hand_vision"] = copy.deepcopy(DEFAULTS["hand_vision"])
        cfg["hand_vision"]["enabled"] = True
        runtime = HandVisionRuntime(
            cfg, client=_PingClient(),
            frame_provider=lambda: b"\xff\xd8frame")
        runtime.set_stage("S6", True)
        self.assertFalse(runtime.status()["active"])
        runtime.set_stage("S5", True)
        self.assertTrue(runtime.status()["active"])
        runtime.close()

    def test_wave_prompts_once_and_does_not_choose_scene(self):
        self.controller.on_hand_state(hand_state("wave"))
        self.assertEqual(self.ui.last_view.prompt_id, "S6_HAND_WAVE_01")
        self.assertIsNone(self.machine.extension)
        self.assertIs(self.machine.state, Stage6State.S6_CHOOSE)
        self.assertTrue(self.scheduler.has("hand_H01"))
        views = [view for view in self.ui.views
                 if view.prompt_id == "S6_HAND_WAVE_01"]
        self.controller._hand_rearm_at = 0.0
        self.controller.on_hand_state(hand_state("wave"))
        self.assertEqual(len([view for view in self.ui.views
                              if view.prompt_id == "S6_HAND_WAVE_01"]), 1)
        self.assertEqual(len(views), 1)

    def test_approach_invites_highfive_but_never_succeeds(self):
        self.controller.on_hand_state(
            hand_state("approach", proximity="near"))
        self.assertTrue(self.rows("highfive_visual_approach"))
        self.assertEqual(self.ui.last_view.prompt_id, "S6_HAND_HIGHFIVE_01")
        self.assertTrue(self.scheduler.has("hand_H09"))
        self.assertEqual(self.rows("stage6_highfive_success"), [])
        self.assertNotIn("H09", self.hand.actions())
        # 触觉事件才是唯一成功来源。
        self.scheduler.fire("hand_H09")
        self.assertIn("H09", self.hand.actions())
        self.controller.on_touch_detected({"action": "high_five",
                                           "fingers": 3})
        self.assertTrue(self.rows("stage6_highfive_success"))

    def test_approach_requires_adult_touch_enabled(self):
        self.cfg["parent_mode"]["touch_enabled"] = False
        self.controller.on_hand_state(
            hand_state("approach", proximity="near"))
        self.assertEqual(self.rows("highfive_visual_approach"), [])
        self.assertFalse(self.scheduler.has("hand_H09"))

    def test_adult_confirmation_logs_without_media(self):
        self.assertTrue(self.controller.confirm_real_highfive("看到了"))
        row = self.rows("adult_confirmed_real_highfive")[-1]
        self.assertEqual(row["source"], "adult")
        for key in ("image", "frame", "face", "emotion", "gaze", "attention"):
            self.assertNotIn(key, row)
        self.assertFalse(self.controller.confirm_real_highfive())

    def test_hand_disabled_keeps_extension_cards(self):
        self.cfg["parent_mode"]["hand_hints_enabled"] = False
        self.controller.on_hand_state(hand_state("wave"))
        self.assertEqual([view for view in self.ui.views
                          if view.prompt_id == "S6_HAND_WAVE_01"], [])
        self.assertTrue(self.controller.choose("kindergarten", channel="touch"))
        self.assertEqual(self.machine.extension, "kindergarten")


class _PingClient:
    last_error = None

    def ping(self):
        return {"type": "pong"}

    def detect_png(self, png, timeout_s=None):
        return []

    def close(self):
        pass


if __name__ == "__main__":
    unittest.main()

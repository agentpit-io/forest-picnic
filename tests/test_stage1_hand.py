"""阶段一：邀请等待时挥手 = 点「你好」的同一条路径，且只回应一次。"""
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
from core.state_machine import Stage1Machine, Stage1State
from fakes import FakeASR, FakeHand, FakeHandRuntime, FakeScheduler, FakeUI, FakeVoice
from services.hand_gesture_rules import HandSignal, HandState
from stages.stage1 import Stage1Controller


def wave_state(gesture="open_palm", seen=True, available=True):
    return HandState(
        available=available, seen=seen, ambiguous=False, primary=None,
        zone="center", motion="steady", proximity="normal",
        gesture=gesture, palm_size=0.10, baseline=0.09,
        signals=(HandSignal("wave", gesture=gesture, zone="center"),),
        ts=time.monotonic())


class Stage1HandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage1"].update({
            "appear_ms": 50, "response_hold_ms": 50, "highfive_hold_ms": 50,
            "highfive_retry_ms": 50, "hint_ms": 1000, "help_ms": 50,
            "transition_ms": 50, "asr_retry_ms": 50, "hand_cue_ms": 5,
        })
        self.cfg["hand_vision"]["enabled"] = True
        self.cfg["parent_mode"]["hand_hints_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(
            Path(self.tmp.name) / "progress.json")
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-1h")
        self.session = Session.new("sess-1h")
        self.machine = Stage1Machine()
        self.ui = FakeUI()
        self.voice = FakeVoice()
        self.hand = FakeHand()
        self.scheduler = FakeScheduler()
        self.runtime = FakeHandRuntime(self.cfg)
        self.controller = Stage1Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, asr=FakeASR(),
            safety=None, hand_runtime=self.runtime)
        self.controller.start()
        self.scheduler.fire("appear")
        self.assertEqual(self.machine.state, Stage1State.S1_INVITE)

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def greetings(self):
        return [row for row in self.events.tail(1000)
                if row.get("event_type") == "hand_wave_greeting"]

    def hello_views(self):
        return [view for view in self.ui.views
                if view.prompt_id == "S1_HELLO_01"]

    def test_wave_uses_hello_path_and_responds_once(self):
        self.controller.on_hand_state(wave_state())
        self.assertIs(self.machine.state, Stage1State.S1_HELLO)
        self.assertEqual(len(self.hello_views()), 1)
        self.assertEqual(len(self.greetings()), 1)
        row = self.greetings()[0]
        self.assertEqual(row["gesture"], "open_palm")
        self.assertEqual(row["zone"], "center")
        self.assertNotIn("frame", row)
        self.assertIn(("S1_HELLO_01", False), self.voice.spoken)
        self.assertTrue(self.scheduler.has("hand_cue"))
        self.scheduler.fire("hand_cue")
        self.assertIn("H01", self.hand.actions())

        # 同一阶段再次挥手（即使人为回到邀请页）也不再回应。
        self.machine.state = Stage1State.S1_INVITE
        self.machine.choice_count = 0
        self.controller._child_responded = False
        self.controller.on_hand_state(wave_state())
        self.assertEqual(len(self.greetings()), 1)
        self.assertEqual(len(self.hello_views()), 1)

    def test_eight_second_cooldown_blocks_second_response(self):
        self.controller._wave_responded = False
        self.controller._wave_cooldown_until = time.monotonic() + 8.0
        self.controller.on_hand_state(wave_state())
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(self.greetings(), [])
        # 冷却结束且未被“只回应一次”占用时，才能再次触发。
        self.controller._wave_cooldown_until = 0.0
        self.controller.on_hand_state(wave_state())
        self.assertIs(self.machine.state, Stage1State.S1_HELLO)
        self.assertEqual(len(self.greetings()), 1)

    def test_touch_choice_disables_wave_greeting(self):
        self.assertTrue(self.controller.choose("hello", channel="touch"))
        before = len(self.greetings())
        self.machine.state = Stage1State.S1_INVITE
        self.machine.choice_count = 0
        self.controller._wave_responded = False
        self.controller._wave_cooldown_until = 0.0
        self.controller.on_hand_state(wave_state())
        self.assertEqual(len(self.greetings()), before)

    def test_service_unavailable_or_empty_changes_nothing(self):
        before = len(self.ui.views)
        self.controller.on_hand_state(None)
        self.controller.on_hand_state(wave_state(seen=False))
        self.controller.on_hand_state(wave_state(available=False))
        unavailable = HandState(available=True, seen=True, ambiguous=False,
                                primary=None, signals=(), ts=time.monotonic())
        self.controller.on_hand_state(unavailable)
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(len(self.greetings()), 0)
        self.assertEqual(len(self.ui.views), before)
        # 非 open_palm 的手势不触发。
        self.controller.on_hand_state(wave_state(gesture="fist"))
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(self.greetings(), [])


if __name__ == "__main__":
    unittest.main()

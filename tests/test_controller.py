from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog, has_forbidden_field
from core.session import Session, load_progress
from core.state_machine import Stage1Machine, Stage1State
from fakes import FakeASR, FakeHand, FakeScheduler, FakeUI, FakeVoice
from services.asr import ASRResult
from services.safety import SafetyWatcher
from stages.stage1 import Stage1Controller


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage1"].update({
            "appear_ms": 100, "response_hold_ms": 100,
            "highfive_hold_ms": 100, "highfive_retry_ms": 100,
            "hint_ms": 1000, "help_ms": 100, "transition_ms": 100,
            "asr_retry_ms": 100, "hand_cue_ms": 10,
        })
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(Path(self.tmp.name) / "progress.json")
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-1", echo=False)
        self.session = Session.new("sess-1")
        self.machine = Stage1Machine()
        self.order = []
        self.ui = FakeUI(self.order)
        self.voice = FakeVoice(self.order)
        self.hand = FakeHand(self.order)
        self.scheduler = FakeScheduler()
        self.asr = FakeASR(events=self.events)
        self.controller = Stage1Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, asr=self.asr,
            safety=None, session_factory=lambda: Session.new("sess-2"),
        )

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    # ---------- helpers ----------
    def _to_invite(self):
        self.controller.start()
        self.scheduler.fire("appear")

    def _rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    # ---------- 启动/三模态 ----------
    def test_start_emits_intro_and_safe_rest(self):
        self.assertTrue(self.controller.start())
        self.assertIs(self.machine.state, Stage1State.S1_APPEAR)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_INTRO_01")
        self.assertIn(("S1_INTRO_01", False), self.voice.spoken)
        self.assertIn(("H08", "S1_INTRO_01", "prompt"), self.hand.calls)
        self.assertTrue(self.scheduler.has("appear"))
        self.assertTrue(self._rows("session_start"))
        self.assertTrue(self._rows("stage_start"))
        self.assertTrue(self._rows("prompt_shown"))

    def test_subtitle_is_rendered_before_voice(self):
        self.controller.start()
        ui_index = self.order.index(("ui", "S1_INTRO_01"))
        voice_index = self.order.index(("voice", "S1_INTRO_01"))
        self.assertLess(ui_index, voice_index)

    def test_appear_goes_to_invite_with_four_cards(self):
        self._to_invite()
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        view = self.ui.last_view
        self.assertEqual(view.prompt_id, "S1_INVITE_01")
        self.assertEqual(view.choices, ("hello", "highfive", "skip", "rest"))
        self.assertTrue(view.show_repeat_help)
        self.assertTrue(view.show_rest_stop)
        self.assertTrue(self.scheduler.has("hint"))

    def test_hint_fires_once(self):
        self._to_invite()
        self.scheduler.fire("hint")
        self.assertEqual(len(self._rows("hint_shown")), 1)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_HINT_01")
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertFalse(self.scheduler.has("hint"))

    def test_hello_same_prompt_drives_ui_voice_hand(self):
        """SY-01：屏幕、语音、H01 都由 S1_HELLO_01 触发。"""
        self._to_invite()
        self.assertTrue(self.controller.choose("hello", "touch"))
        self.assertIs(self.machine.state, Stage1State.S1_HELLO)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_HELLO_01")
        self.assertEqual(self.ui.last_view.subtitle, "你好！")
        self.assertIn("团团要挥挥手", self.ui.hand_cues)
        self.assertTrue(self.scheduler.has("hand_cue"))
        self.assertNotIn("H01", self.hand.actions())

        self.scheduler.fire("hand_cue")
        self.assertIn(("H01", "S1_HELLO_01", None), self.hand.calls)
        self.assertIn(("S1_HELLO_01", False), self.voice.spoken)
        self.assertTrue(self._rows("choice_selected"))
        row = self._rows("choice_selected")[-1]
        self.assertEqual(row["input_channel"], "touch")
        self.assertEqual(row["result"], "accepted")

    def test_rest_cancels_pending_wave_and_stops_voice(self):
        self._to_invite()
        self.controller.choose("hello", "touch")
        self.assertTrue(self.scheduler.has("hand_cue"))
        self.voice.busy = True
        self.assertTrue(self.controller.choose("rest", "touch"))
        self.assertIs(self.machine.state, Stage1State.S1_PAUSE)
        self.assertFalse(self.scheduler.has("hand_cue"))
        self.assertNotIn("H01", self.hand.actions())
        self.assertIn("rest", self.voice.stops)
        self.assertIn("S1_REST_01", self.voice.suppressed)
        self.assertNotIn(("S1_REST_01", False), self.voice.spoken)
        self.assertEqual(self.ui.last_view.state, "S1_PAUSE")
        self.assertEqual(self.ui.last_view.choices, ("continue", "end"))
        self.assertTrue(self._rows("pause"))
        self.assertTrue(self._rows("choice_selected"))

    def test_rest_from_highfive_resumes_invite(self):
        self._to_invite()
        self.controller.choose("highfive", "touch")
        self.assertIs(self.machine.state, Stage1State.S1_HIGHFIVE)
        self.controller.choose("rest", "touch")
        self.assertIs(self.machine.state, Stage1State.S1_PAUSE)
        self.controller.choose("continue", "touch")
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_INVITE_01")

    def test_stop_is_highest_priority_and_saves_progress(self):
        self._to_invite()
        self.voice.busy = True
        self.assertTrue(self.controller.choose("stop", "touch"))
        self.assertIs(self.machine.state, Stage1State.S1_END)
        self.assertIn("stop", self.voice.stops)
        self.assertIn("S1_END_01", self.voice.suppressed)
        self.assertIn(("H08", "S1_END_01", "prompt"), self.hand.calls)
        self.assertTrue(self._rows("session_end"))
        self.assertTrue(self._rows("stage_end"))
        self.assertTrue(self._rows("progress_saved"))
        self.assertEqual(self.ui.last_view.state, "S1_END")
        self.assertTrue(self.ui.last_view.show_restart)
        self.assertFalse(self.controller.choose("stop", "touch"))
        progress = load_progress(Path(self.tmp.name) / "progress.json")
        self.assertEqual(progress["ended_reason"], "child")
        self.assertIsNotNone(progress["ended_at"])

    def test_late_response_done_cannot_override_rest(self):
        self._to_invite()
        self.controller.choose("hello", "touch")
        self.controller.choose("rest", "touch")
        self.assertFalse(self.machine.response_done())
        self.assertIs(self.machine.state, Stage1State.S1_PAUSE)

    def test_repeat_replays_without_hand_action(self):
        self._to_invite()
        before = len(self.hand.calls)
        self.assertTrue(self.controller.repeat())
        self.assertEqual(self.ui.flashed, 1)
        self.assertEqual(sum(1 for pid, _ in self.voice.spoken
                             if pid == "S1_INVITE_01"), 2)
        self.assertEqual(len(self.hand.calls), before)
        self.assertTrue(self._rows("prompt_repeated"))

    def test_help_returns_to_invite(self):
        self._to_invite()
        self.assertTrue(self.controller.choose("help", "touch"))
        self.assertIs(self.machine.state, Stage1State.S1_HELP)
        self.assertTrue(self.scheduler.has("help"))
        self.scheduler.fire("help")
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_INVITE_01")

    def test_highfive_virtual_touch_plays_applause_and_transitions(self):
        self._to_invite()
        self.assertTrue(self.controller.choose("highfive", "touch"))
        self.assertIs(self.machine.state, Stage1State.S1_HIGHFIVE)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_HIGHFIVE_CUE_01")
        self.assertEqual(self.ui.last_view.choices, ())
        self.assertIn("把手放到团团的手上", self.ui.hand_cues)
        self.assertTrue(self.scheduler.has("hand_cue"))

        # FakeHand 没有触觉能力 → 走屏幕虚拟击掌
        self.scheduler.fire("hand_cue")
        self.assertIs(self.machine.state, Stage1State.S1_HIGHFIVE_OK)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_HIGHFIVE_OK_01")
        self.assertEqual(self.ui.last_view.subtitle, "击掌成功！")
        self.assertTrue(self._rows("touch_detected"))
        self.assertTrue(self.scheduler.has("highfive_hold"))

        self.scheduler.fire("highfive_hold")
        self.assertIs(self.machine.state, Stage1State.S1_TRANSITION)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_TRANSITION_01")

    def test_highfive_timeout_returns_to_cards(self):
        self._to_invite()
        self.hand.supports_touch = True
        self.controller.choose("highfive", "touch")
        self.scheduler.fire("hand_cue")
        self.assertIn(("H09", "S1_HIGHFIVE_CUE_01", None), self.hand.calls)
        self.assertIs(self.machine.state, Stage1State.S1_HIGHFIVE)

        self.controller.on_highfive_result("timeout")
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_HIGHFIVE_WAIT_01")
        self.assertEqual(self.ui.last_view.subtitle, "可以点图片")
        self.assertTrue(self._rows("highfive_timeout"))
        self.assertTrue(self.scheduler.has("highfive_retry"))

        self.scheduler.fire("highfive_retry")
        self.assertEqual(self.ui.last_view.prompt_id, "S1_INVITE_01")

    def test_skip_to_stub_then_end(self):
        self._to_invite()
        self.controller.choose("skip", "touch")
        self.assertIs(self.machine.state, Stage1State.S1_TRANSITION)
        self.assertTrue(self.scheduler.has("transition"))
        self.scheduler.fire("transition")
        self.assertIs(self.machine.state, Stage1State.S2_STUB)
        self.assertEqual(self.ui.last_view.prompt_id, "S2_STUB_01")
        self.assertTrue(self.ui.last_view.show_restart)
        self.assertTrue(any(row.get("stage_id") == "S2_STUB"
                            for row in self._rows("stage_start")))
        self.controller.choose("end", "touch")
        self.assertIs(self.machine.state, Stage1State.S1_END)

    # ---------- ASR ----------
    def test_asr_high_confidence_executes(self):
        self._to_invite()
        self.asr.result = ASRResult("你好", 0.95)
        self.controller.handle_asr_result(self.asr.result)
        self.assertIs(self.machine.state, Stage1State.S1_HELLO)
        row = self._rows("choice_selected")[-1]
        self.assertEqual(row["input_channel"], "asr")
        self.assertTrue(self._rows("asr_result"))

    def test_asr_low_confidence_falls_back_without_error(self):
        self._to_invite()
        self.asr.result = ASRResult("你好", 0.30)
        self.controller.handle_asr_result(self.asr.result)
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_ASR_RETRY_01")
        self.assertEqual(self.ui.last_view.subtitle, "没听清，可以点图片")
        self.assertTrue(self._rows("asr_low_confidence"))
        self.assertTrue(self.scheduler.has("asr_restore"))
        self.scheduler.fire("asr_restore")
        self.assertEqual(self.ui.last_view.prompt_id, "S1_INVITE_01")

    def test_asr_medium_confidence_highlights_card(self):
        self._to_invite()
        self.asr.result = ASRResult("击掌", 0.65)
        self.controller.handle_asr_result(self.asr.result)
        self.assertIs(self.machine.state, Stage1State.S1_INVITE)
        self.assertIn("highfive", self.ui.highlights)
        self.assertTrue(self._rows("asr_medium_confidence"))

    def test_asr_medium_rest_executes_as_high_priority(self):
        self._to_invite()
        self.asr.result = ASRResult("休息", 0.65)
        self.controller.handle_asr_result(self.asr.result)
        self.assertIs(self.machine.state, Stage1State.S1_PAUSE)

    def test_asr_unavailable_keeps_cards_working(self):
        self._to_invite()
        self.asr.available = False
        self.assertFalse(self.controller.begin_listening())
        self.assertIn("麦克风没有打开", self.ui.listening)
        self.assertTrue(self.controller.choose("hello", "touch"))
        self.assertIs(self.machine.state, Stage1State.S1_HELLO)

    def test_begin_listening_interrupts_voice(self):
        self._to_invite()
        self.voice.busy = True
        self.assertTrue(self.controller.begin_listening())
        self.assertIn("asr_interrupt", self.voice.stops)
        self.assertIn("我在听", self.ui.listening)
        self.assertEqual(self.asr.started, 1)
        self.assertEqual(self.controller.end_listening(), b"x" * 4000)
        self.assertEqual(self.asr.stopped, 1)

    # ---------- 低刺激/降级 ----------
    def test_mute(self):
        self._to_invite()
        self.controller.set_muted(True)
        self.assertTrue(self.voice.muted)
        self.assertIn(True, self.ui.muted)

    def test_reduced_cards(self):
        self.cfg["ui"]["reduced_cards"] = True
        self._to_invite()
        self.assertEqual(self.ui.last_view.choices, ("hello", "rest"))

    def test_safety_pause_skips_wave(self):
        self.controller.safety = SafetyWatcher(
            {"enabled": True}, self.events, zone_check=lambda: True)
        self._to_invite()
        self.controller.choose("hello", "touch")
        self.assertFalse(self.scheduler.has("hand_cue"))
        self.assertNotIn("H01", self.hand.actions())
        self.assertTrue(any(row.get("reason") == "safety_pause"
                            for row in self._rows("hand_unavailable")))

    def test_unavailable_hand_does_not_block_game(self):
        self.hand.enabled = False
        self.hand.available = False
        self.hand.accepts = False
        self._to_invite()
        self.assertTrue(self.controller.choose("hello", "touch"))
        self.scheduler.fire("hand_cue")
        self.assertIs(self.machine.state, Stage1State.S1_HELLO)

    def test_status_keys(self):
        status = self.controller.status()
        for key in ("hand", "voice", "mic", "camera", "state"):
            self.assertIn(key, status)

    def test_shutdown_saves_progress(self):
        self._to_invite()
        self.controller.shutdown()
        progress = load_progress(Path(self.tmp.name) / "progress.json")
        self.assertIsNotNone(progress)
        self.assertIsNone(progress["ended_at"])
        self.assertTrue(self._rows("app_close"))

    def test_restart_starts_new_session(self):
        self._to_invite()
        self.controller.choose("stop", "touch")
        self.assertTrue(self.controller.restart())
        self.assertEqual(self.events.session_id, "sess-2")
        self.assertIs(self.machine.state, Stage1State.S1_APPEAR)
        self.assertEqual(self.ui.last_view.prompt_id, "S1_INTRO_01")

    def test_log_view_and_clear(self):
        self._to_invite()
        text = self.controller.log_text()
        self.assertIn("prompt_shown", text)
        self.assertTrue(self._rows("log_viewed"))
        count = self.controller.clear_logs()
        self.assertGreater(count, 0)
        self.assertTrue(self._rows("log_cleared"))

    def test_event_log_has_no_raw_media(self):
        self._to_invite()
        self.controller.choose("hello", "touch")
        self.scheduler.fire("hand_cue")
        self.controller.choose("rest", "touch")
        rows = self.events.tail(2000)
        self.assertIsNone(has_forbidden_field(rows))
        for row in rows:
            if row.get("event_type") == "asr_result":
                self.assertNotIn("text", row)


if __name__ == "__main__":
    unittest.main()

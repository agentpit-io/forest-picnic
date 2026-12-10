from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog, has_forbidden_field
from core.prompts_stage2 import (
    HIGH_PRIORITY_STAGE2,
    S2_APPLE_01,
    S2_ASR_RETRY_01,
    S2_CONFIRM_APPLE_01,
    S2_HELP_01,
    S2_NEXT_01,
    S2_NO_01,
    S2_REST_01,
    S2_START_01,
    S2_STOP_01,
    S2_TRANSITION_01,
    S2_VISION_FALLBACK_01,
    VOCABULARY_STAGE2,
)
from core.session import Session
from core.state_machine_stage2 import Stage2Machine, Stage2State
from fakes import FakeASR, FakeScheduler, FakeUI, FakeVoice
from hand_client import NullHand
from services.asr import ASRResult
from services.hand_stage2 import Stage2Hand
from services.vision_stage2 import VisionResult
from stages.stage2 import Stage2Controller


class RawFakeHand:
    available = True

    def __init__(self):
        self.actions = []

    def action(self, name):
        self.actions.append(name)
        return True

    def stop_and_rest(self):
        self.actions.append("stop")

    def close(self):
        pass


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage2"].update({
            "transition_ms": 100,
            "asr_retry_ms": 100,
            "hand_cue_ms": 10,
        })
        self.cfg["stage2"]["vision"]["cooldown_ms"] = 0
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(Path(self.tmp.name) / "progress.json")
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-2", echo=False)
        self.session = Session.new("sess-2")
        self.machine = Stage2Machine()
        self.order = []
        self.ui = FakeUI(self.order)
        self.voice = FakeVoice(self.order)
        self.raw_hand = RawFakeHand()
        self.hand = Stage2Hand(self.raw_hand, events=self.events, enabled=True)
        self.scheduler = FakeScheduler()
        self.asr = FakeASR(events=self.events, vocabulary=VOCABULARY_STAGE2,
                           high_priority=HIGH_PRIORITY_STAGE2)
        self.controller = Stage2Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, asr=self.asr,
            vision=None, session_factory=lambda: Session.new("sess-2b"),
        )

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    # ---------- helpers ----------
    def _to_basket(self):
        self.controller.start()

    def _rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def _asr(self, text, confidence=0.95):
        self.asr.result = ASRResult(text, confidence)
        self.controller.begin_listening()
        self.controller.handle_asr_result(self.asr.result)

    # ---------- 启动/三模态 ----------
    def test_start_emits_stage2_events_and_no_hand_action(self):
        self.assertTrue(self.controller.start())
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self.ui.last_view.prompt_id, S2_START_01)
        self.assertIn(("S2_START_01", False), self.voice.spoken)
        self.assertEqual(self.raw_hand.actions, [])
        self.assertTrue(self._rows("stage2_start"))
        self.assertTrue(self._rows("stage_start"))
        self.assertTrue(self._rows("stage2_prompt"))
        self.assertTrue(self._rows("session_start"))

    def test_subtitle_is_rendered_before_voice(self):
        self.controller.start()
        self.assertLess(self.order.index(("ui", S2_START_01)),
                        self.order.index(("voice", S2_START_01)))

    def test_apple_added_logs_basket_and_points_to_item(self):
        self._to_basket()
        self.assertTrue(self.controller.choose("apple"))
        self.assertIs(self.machine.state, Stage2State.S2_AFTER_ADD)
        self.assertEqual(self.ui.last_view.items, ("apple",))
        added = self._rows("stage2_basket_added")
        self.assertEqual(added[-1]["item"], "apple")
        # 选择后由 H02/H04 指向道具所在桌面区域；不再记录 pointing_not_supported。
        pointing = [row for row in self._rows("hand_action")
                    if row.get("hand_action_id") in ("H02", "H03", "H04")]
        self.assertTrue(pointing)
        self.assertNotIn("pointing_not_supported",
                         {row.get("reason") for row in self._rows("hand_unavailable")})

    # ---------- 机械手 ----------
    def test_help_fires_h05_open_palm(self):
        self._to_basket()
        self.assertTrue(self.controller.choose("help"))
        self.assertIs(self.machine.state, Stage2State.S2_HELP)
        self.assertTrue(self.scheduler.has("hand_cue"))
        self.scheduler.fire("hand_cue")
        self.assertIn("open_palm", self.raw_hand.actions)
        view = self.ui.last_view
        self.assertTrue(view.simplified)
        self.assertEqual(view.choices, ("ready", "none", "continue"))
        row = [r for r in self._rows("hand_action")
               if r.get("hand_action_id") == "H05"][-1]
        self.assertEqual(row["result"], "accepted")
        self.assertEqual(row["prompt_id"], S2_HELP_01)

    def test_rest_and_stop_use_h08(self):
        self._to_basket()
        self.controller.choose("apple")
        self.assertTrue(self.controller.choose("rest"))
        self.assertIs(self.machine.state, Stage2State.S2_PAUSE)
        self.assertIn("rest", self.voice.stops)
        self.assertIn("stop", self.raw_hand.actions)
        self.assertTrue(any(row.get("hand_action_id") == "H08"
                            and row.get("prompt_id") == S2_REST_01
                            for row in self._rows("hand_action")))
        self.assertTrue(self.controller.choose("stop"))
        self.assertIs(self.machine.state, Stage2State.S2_END)
        self.assertTrue(any(row.get("hand_action_id") == "H08"
                            and row.get("prompt_id") == S2_STOP_01
                            for row in self._rows("hand_action")))
        self.assertIn("stop", self.voice.stops)

    def test_hand_unavailable_is_silent(self):
        wrapper = Stage2Hand(NullHand(), events=self.events, enabled=True)
        self.controller.hand = wrapper
        self._to_basket()
        self.assertTrue(self.controller.choose("help"))
        self.scheduler.fire("hand_cue")
        self.assertIs(self.machine.state, Stage2State.S2_HELP)
        self.assertTrue(any(row.get("event_type") == "hand_unavailable"
                            and row.get("hand_action_id") == "H05"
                            for row in self._rows()))
        self.assertEqual(self.ui.last_view.subtitle, "一起看看")

    def test_shutdown_sends_safe_rest(self):
        self._to_basket()
        self.controller.shutdown()
        self.assertIn("stop", self.raw_hand.actions)
        self.assertTrue(any(row.get("hand_action_id") == "H08"
                            and row.get("prompt_id") == "app_close"
                            for row in self._rows("hand_action")))

    # ---------- 语音确认 ----------
    def test_asr_high_apple_requires_card_confirmation(self):
        self._to_basket()
        self._asr("苹果", 0.95)
        self.assertIs(self.machine.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.ui.last_view.prompt_id, S2_CONFIRM_APPLE_01)
        self.assertEqual(self.machine.items, [])
        self.assertEqual(self.ui.last_view.choices, ("yes", "change"))
        self.assertTrue(self.controller.choose("yes"))
        self.assertIs(self.machine.state, Stage2State.S2_AFTER_ADD)
        self.assertEqual(self.machine.items, ["apple"])
        self.assertEqual(self._rows("stage2_basket_added")[-1]["source"], "asr_high")

    def test_asr_medium_apple_also_confirms(self):
        self._to_basket()
        self._asr("苹果", 0.65)
        self.assertIs(self.machine.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.machine.items, [])
        self.assertTrue(self._rows("asr_medium_confidence"))

    def test_asr_low_confidence_falls_back_to_cards(self):
        self._to_basket()
        self._asr("苹果", 0.30)
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self.ui.last_view.prompt_id, S2_ASR_RETRY_01)
        self.assertEqual(self.machine.items, [])
        self.assertTrue(self.scheduler.has("transient_restore"))
        self.scheduler.fire("transient_restore")
        self.assertEqual(self.ui.last_view.prompt_id, S2_START_01)

    def test_asr_no_removes_candidate_immediately(self):
        self._to_basket()
        self.controller.choose("apple")
        self._asr("不要", 0.65)
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self.machine.items, [])
        self.assertEqual(self.ui.last_view.subtitle, "不要也可以")
        self.assertIsNot(self.machine.state, Stage2State.S2_PAUSE)

    def test_asr_stop_beats_everything(self):
        self._to_basket()
        self.controller.choose("apple")
        self._asr("停止", 0.65)
        self.assertIs(self.machine.state, Stage2State.S2_END)

    # ---------- 视觉 ----------
    def test_vision_high_confidence_confirms_without_adding(self):
        self._to_basket()
        self.controller.on_vision_result(VisionResult("apple", 0.92, "high"))
        self.assertIs(self.machine.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.machine.items, [])
        self.assertEqual(self.ui.last_view.prompt_id, S2_CONFIRM_APPLE_01)
        confirm = [row for row in self._rows("stage2_vision_result")
                   if row.get("result") == "confirm"]
        self.assertEqual(confirm[-1]["item"], "apple")

    def test_vision_arbitrary_item_uses_chinese_label(self):
        self._to_basket()
        self.controller.on_vision_result(VisionResult("手机", 0.91, "high"))
        self.assertIs(self.machine.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.ui.last_view.subtitle, "你放了手机。对吗？")
        self.assertEqual(self.machine.items, [])
        self.assertTrue(self.controller.choose("yes"))
        self.assertEqual(self.machine.items, ["手机"])
        self.assertEqual(self.ui.last_view.subtitle, "手机放进篮子啦")
        self.assertEqual(self.ui.last_view.items, ("手机",))

    def test_ready_card_starts_scan_and_keeps_main_flow(self):
        self._to_basket()
        self.assertFalse(self.controller.request_scan())
        self.assertEqual(self.ui.last_view.prompt_id, "S2_LOOK_01")
        self.assertTrue(self.scheduler.has("scan_retry"))
        self.scheduler.fire("scan_retry")
        self.assertEqual(self.ui.last_view.prompt_id, "S2_SCAN_RETRY_01")

    def test_vision_person_label_is_rejected(self):
        self._to_basket()
        self.controller.on_vision_result(VisionResult("人脸", 0.99, "high"))
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self.machine.items, [])

    def test_vision_low_confidence_falls_back(self):
        self._to_basket()
        self.controller.on_vision_result(VisionResult("apple", 0.20, "low"))
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self.machine.items, [])
        self.assertTrue([row for row in self._rows("stage2_vision_result")
                         if row.get("result") == "fallback"])

    def test_vision_unknown_item_ignored(self):
        self._to_basket()
        self.controller.on_vision_result(VisionResult("unknown", 0.99, "high"))
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self.machine.items, [])

    def test_vision_fallback_prompt_can_be_shown(self):
        self._to_basket()
        self.assertTrue(self.machine.vision_fallback())
        self.assertEqual(self.ui.last_view.prompt_id, S2_VISION_FALLBACK_01)

    # ---------- 转场/日志/隐私 ----------
    def test_enough_transitions_to_stage3_placeholder(self):
        self._to_basket()
        self.controller.choose("apple")
        self.controller.choose("enough")
        self.assertIs(self.machine.state, Stage2State.S2_TRANSITION)
        self.assertEqual(self.ui.last_view.prompt_id, S2_TRANSITION_01)
        self.assertTrue(self.scheduler.has("transition"))
        self.scheduler.fire("transition")
        self.assertIs(self.machine.state, Stage2State.S2_NEXT)
        self.assertEqual(self.ui.last_view.prompt_id, S2_NEXT_01)
        self.assertTrue(self._rows("stage2_transition"))
        self.assertTrue(any(row.get("stage_id") == "S3_STUB"
                            for row in self._rows("stage_start")))

    def test_stop_saves_progress_and_session_end(self):
        self._to_basket()
        self.controller.choose("apple")
        self.controller.choose("stop")
        self.assertTrue(self._rows("stage2_stop"))
        self.assertTrue(self._rows("session_end"))
        saved = self._rows("progress_saved")
        self.assertTrue(any(row.get("ended") is True for row in saved))

    def test_restart_starts_new_session(self):
        self._to_basket()
        self.controller.choose("stop")
        old = self.events.session_id
        self.assertTrue(self.controller.restart())
        self.assertNotEqual(self.events.session_id, old)
        self.assertEqual(self.machine.items, [])
        self.assertIs(self.machine.state, Stage2State.S2_BASKET)

    def test_privacy_no_media_fields(self):
        self._to_basket()
        self.controller.choose("apple")
        self._asr("香蕉", 0.95)
        self.controller.on_vision_result(VisionResult("banana", 0.91, "high"))
        self.controller.choose("stop")
        rows = self._rows()
        self.assertIsNone(has_forbidden_field(rows))
        asr_rows = self._rows("asr_result")
        self.assertTrue(asr_rows)
        self.assertNotIn("text", asr_rows[-1])

    def test_first_item_fires_ok_gesture_and_applause(self):
        self._to_basket()
        self.assertTrue(self.controller.choose("apple"))
        self.assertTrue(self.scheduler.has("hand_H10"))
        self.scheduler.fire("hand_H10")
        self.assertIn("ok_sign", self.raw_hand.actions)
        self.assertTrue(any(row.get("hand_action_id") == "H10"
                            for row in self._rows("hand_action")))
        self.assertTrue(self.scheduler.has("success_applause"))
        self.scheduler.fire("success_applause")
        self.assertTrue(self._rows("applause_played") or
                        self._rows("applause_unavailable"))

    def test_second_item_fires_high_five_and_applause_on_touch(self):
        self._to_basket()
        self.controller.choose("apple")
        self.scheduler.fire("hand_H10")
        self.scheduler.cancel("success_applause")
        self.controller.choose("continue")
        self.controller.choose("banana")
        self.assertTrue(self.scheduler.has("hand_H09"))
        self.scheduler.fire("hand_H09")
        self.assertIn("high_five", self.raw_hand.actions)
        self.controller.on_touch_detected(
            {"action": "high_five", "fingers": 3, "peak": 128})
        self.assertTrue(self._rows("stage2_highfive_success"))
        self.assertTrue(self._rows("applause_played") or
                        self._rows("applause_unavailable"))
        self.assertNotIn("stop", self.raw_hand.actions)

    def test_none_fires_fist_bump_and_logs_touch(self):
        self._to_basket()
        self.controller.choose("none")
        self.assertTrue(self.scheduler.has("hand_H11"))
        self.scheduler.fire("hand_H11")
        self.assertIn("fist_bump", self.raw_hand.actions)
        self.controller.on_touch_detected(
            {"action": "fist_bump", "fingers": 2, "peak": 96})
        self.assertTrue(self._rows("stage2_fist_bump_success"))
        self.assertFalse(self._rows("applause_played"))

    def test_touch_timeout_rests_without_failure(self):
        self._to_basket()
        self.controller.choose("none")
        self.scheduler.fire("hand_H11")
        self.controller.on_hand_result("timeout")
        self.assertIn("stop", self.raw_hand.actions)
        self.assertTrue(any(row.get("result") == "timeout"
                            for row in self._rows("stage2_touch_result")))

    def test_leaving_state_cancels_pending_touch_action(self):
        self._to_basket()
        self.controller.choose("apple")
        self.scheduler.fire("hand_H10")
        self.controller.choose("continue")
        self.controller.choose("banana")
        self.scheduler.fire("hand_H09")
        self.assertEqual(self.controller._touch_hand_action, "high_five")
        self.controller.choose("continue")
        self.assertIsNone(self.controller._touch_hand_action)
        self.assertTrue(self._rows("stage2_touch_cancelled"))
        self.assertIn("stop", self.raw_hand.actions)

    def test_help_and_rest_use_h05_h08_and_pointing(self):
        self._to_basket()
        self.controller.choose("apple")
        self.controller.choose("help")
        self.scheduler.fire("hand_cue")
        self.controller.choose("rest")
        self.controller.choose("stop")
        ids = {row.get("hand_action_id") for row in self._rows("hand_action")
               if row.get("hand_action_id")}
        self.assertEqual(ids, {"H02", "H05", "H08"})

    def test_no_uses_h08_safe_rest(self):
        self._to_basket()
        self.assertTrue(self.controller.choose("no"))
        self.assertIn("stop", self.raw_hand.actions)
        self.assertTrue(any(row.get("hand_action_id") == "H08"
                            and row.get("prompt_id") == S2_NO_01
                            for row in self._rows("hand_action")))


if __name__ == "__main__":
    unittest.main()

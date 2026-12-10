from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog, has_forbidden_field
from core.prompts_stage3 import (
    HIGH_PRIORITY_STAGE3, S3_CLARIFY_01, S3_FOUND_OTHER_01,
    S3_FOUND_TARGET_01, S3_HINT_01, S3_REST_01, S3_START_01, S3_STOP_01,
    VOCABULARY_STAGE3,
)
from core.session import Session
from core.state_machine_stage3 import Stage3Machine, Stage3State
from fakes import FakeASR, FakeHand, FakeScheduler, FakeUI, FakeVoice
from services.asr import ASRResult
from services.reward_gestures import RewardGesturePicker
from services.vision_actions import VisionActionResult
from stages.stage3 import Stage3Controller


class UnavailableVision:
    available = False

    def detect_once(self):
        return None

    def close(self):
        self.available = False


class Stage3ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage3"].update({
            "transition_ms": 50, "asr_retry_ms": 50, "hand_cue_ms": 5,
            "explore_ms": 900000,
        })
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-3")
        self.session = Session.new("sess-3")
        self.machine = Stage3Machine()
        self.order = []
        self.ui = FakeUI(self.order)
        self.voice = FakeVoice(self.order)
        self.hand = FakeHand(self.order)
        self.scheduler = FakeScheduler()
        self.asr = FakeASR(events=self.events, vocabulary=VOCABULARY_STAGE3,
                           high_priority=HIGH_PRIORITY_STAGE3)
        self.rewards = RewardGesturePicker({"enabled": False}, events=self.events)
        self.controller = self._controller()

    def _controller(self):
        return Stage3Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, rewards=self.rewards,
            asr=self.asr, vision_actions=UnavailableVision(),
            session_factory=lambda: Session.new("sess-3b"))

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def _rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    # ------------------------------------------------------------ 启动/手部
    def test_start_renders_and_cues_h05(self):
        self.assertTrue(self.controller.start())
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertEqual(self.ui.last_view.prompt_id, S3_START_01)
        self.assertEqual(self.ui.last_view.title, "一起找一找")
        self.assertEqual(self.ui.last_view.choices, ("found", "hint", "change"))
        self.assertIn(("S3_START_01", False), self.voice.spoken)
        self.assertTrue(self.scheduler.has("hand_H05"))
        self.scheduler.fire("hand_H05")
        self.assertIn("H05", self.hand.actions())

    def test_hint_points_to_target_region_and_highlights(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("hint"))
        self.assertEqual(self.ui.last_view.prompt_id, S3_HINT_01)
        # 默认目标野餐布在中间 -> H03；高亮区域由场景/字幕给出。
        self.assertTrue(self.scheduler.has("hand_H03"))
        self.assertEqual(self._rows("stage3_hint")[-1]["region"], "center")

    def test_found_target_and_non_target_are_both_accepted(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("cloth"))
        self.assertIs(self.machine.state, Stage3State.S3_FOUND)
        self.assertEqual(self.ui.last_view.prompt_id, S3_FOUND_TARGET_01)
        self.assertTrue(self._rows("stage3_found")[-1]["is_target"])
        self.controller.choose("continue")
        self.assertTrue(self.controller.choose("leaf"))
        self.assertEqual(self.ui.last_view.prompt_id, S3_FOUND_OTHER_01)
        self.assertEqual(self.ui.last_view.subtitle, "你发现了树叶")
        self.assertFalse(self._rows("stage3_found")[-1]["is_target"])
        self.assertEqual(self.session.game_summary()["found_items"], ["cloth", "leaf"])

    def test_scan_without_camera_falls_back_to_cards(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("found"))
        self.assertEqual(self.ui.last_view.prompt_id, "S3_VISION_FALLBACK_01")
        self.assertTrue(any(row.get("result") == "unavailable"
                            for row in self._rows("stage3_vision_result")))

    # ------------------------------------------------------------ 视觉
    def _vision(self, item="树叶", confidence=0.9, action="point_left",
                region="left"):
        return VisionActionResult(action=action, confidence=confidence,
                                  region=region, item=item)

    def test_high_confidence_requires_two_same_results(self):
        self.controller.start()
        self.controller.on_vision_action(self._vision())
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertTrue(self._rows("stage3_vision_result")[-1]["result"] == "debounced"
                        or self._rows("stage3_vision_result")[-1]["result"] == "applied")
        self.controller.on_vision_action(self._vision())
        self.assertIs(self.machine.state, Stage3State.S3_FOUND)
        self.assertEqual(self.machine.found_items, ["leaf"])

    def test_medium_confidence_asks_confirmation(self):
        self.controller.start()
        result = self._vision(item="小兔子", confidence=0.62,
                              action="point_right", region="right")
        self.controller.on_vision_action(result)
        self.controller.on_vision_action(result)
        self.assertIs(self.machine.state, Stage3State.S3_CONFIRM)
        self.assertEqual(self.ui.last_view.choices, ("yes", "change"))
        self.assertTrue(self.controller.choose("yes"))
        self.assertIs(self.machine.state, Stage3State.S3_FOUND)
        self.assertEqual(self.machine.found_items, ["rabbit"])

    def test_low_confidence_never_changes_state(self):
        self.controller.start()
        result = self._vision(confidence=0.3)
        self.controller.on_vision_action(result)
        self.controller.on_vision_action(result)
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertEqual(self.machine.found_items, [])

    def test_conflict_between_touch_and_vision_shows_two_cards(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("leaf"))
        self.controller.on_vision_action(self._vision(item="野餐布",
                                                      action="point_center",
                                                      region="center"))
        self.controller.on_vision_action(self._vision(item="野餐布",
                                                      action="point_center",
                                                      region="center"))
        self.assertEqual(self.ui.last_view.prompt_id, S3_CLARIFY_01)
        self.assertEqual(self.ui.last_view.subtitle, "你想选哪个？")
        self.assertEqual(self.ui.last_view.choices, ("leaf", "cloth"))
        self.assertTrue(self._rows("stage3_clarify"))

    # ------------------------------------------------------------ 奖励/击掌
    def test_reward_gesture_once_per_stage(self):
        self.cfg["reward_gestures"] = {"enabled": True, "pool": ["H07"],
                                       "seed": 1, "max_per_stage": 1}
        self.rewards = RewardGesturePicker(self.cfg["reward_gestures"],
                                           events=self.events)
        self.controller.shutdown()
        self.machine = Stage3Machine()
        self.controller = self._controller()
        self.controller.start()
        self.assertTrue(self.controller.choose("cloth"))
        self.assertTrue(self.scheduler.has("hand_H07"))
        self.scheduler.fire("hand_H07")
        self.assertIn("H07", self.hand.actions())
        self.assertEqual(len(self._rows("reward_gesture_selected")), 1)
        self.controller.choose("continue")
        self.controller.choose("leaf")
        self.assertEqual(len(self._rows("reward_gesture_selected")), 1)

    def test_highfive_uses_touch_and_applause(self):
        self.cfg["reward_gestures"] = {"enabled": True, "pool": ["H09"],
                                       "seed": 1, "max_per_stage": 1}
        self.rewards = RewardGesturePicker(self.cfg["reward_gestures"],
                                           events=self.events)
        self.controller.shutdown()
        self.machine = Stage3Machine()
        self.controller = self._controller()
        self.controller.start()
        self.controller.choose("cloth")
        self.assertTrue(self.scheduler.has("hand_H09"))
        self.scheduler.fire("hand_H09")
        self.assertEqual(self.controller._touch_hand_action, "high_five")
        self.controller.on_touch_detected({"action": "high_five", "fingers": 3})
        self.assertTrue(self._rows("stage3_highfive_success"))
        self.assertTrue(self._rows("applause_played") or
                        self._rows("applause_unavailable"))
        self.assertTrue(self.session.game_summary())

    # ------------------------------------------------------------ 语音/优先级
    def test_asr_rest_is_immediate(self):
        self.controller.start()
        self.asr.result = ASRResult("休息", 0.96)
        self.controller.begin_listening()
        self.controller.handle_asr_result(self.asr.result)
        self.assertIs(self.machine.state, Stage3State.S3_PAUSE)
        self.assertEqual(self.ui.last_view.prompt_id, S3_REST_01)
        self.assertIn("rest", self.voice.stops)
        self.assertIn("H08", self.hand.actions())

    def test_stop_priority_and_privacy(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("stop"))
        self.assertIs(self.machine.state, Stage3State.S3_END)
        self.assertEqual(self.ui.last_view.prompt_id, S3_STOP_01)
        self.assertTrue(self._rows("session_end"))
        self.assertTrue(self._rows("progress_saved"))
        self.assertIsNone(has_forbidden_field(self._rows()))

    def test_restart_creates_new_session(self):
        self.controller.start()
        old = self.events.session_id
        self.controller.choose("stop")
        self.assertTrue(self.controller.restart())
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertNotEqual(self.events.session_id, old)
        self.assertEqual(self.controller.session.session_id, "sess-3b")


if __name__ == "__main__":
    unittest.main()

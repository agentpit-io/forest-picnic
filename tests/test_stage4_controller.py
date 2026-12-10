from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog, has_forbidden_field
from core.prompts_stage4 import (
    HIGH_PRIORITY_STAGE4, S4_ALL_DONE_01, S4_PLACED_01, S4_PLACED_01,
    S4_START_01, S4_TURN_CHILD_01, S4_TURN_TT_01, VOCABULARY_STAGE4,
    assert_stage4_prompts_valid,
)
from core.session import Session
from core.state_machine_stage4 import Stage4Machine, Stage4State
from fakes import FakeASR, FakeHand, FakeScheduler, FakeUI, FakeVoice
from services.asr import ASRResult
from services.reward_gestures import RewardGesturePicker
from services.vision_actions import VisionActionResult
from stages.stage4 import Stage4Controller


class Stage4PromptTest(unittest.TestCase):
    def test_prompt_table_valid(self):
        self.assertIsNone(assert_stage4_prompts_valid())


class Stage4MachineTest(unittest.TestCase):
    def setUp(self):
        self.prompts = []
        self.machine = Stage4Machine(on_prompt=self.prompts.append)

    def test_rounds_and_skip_order(self):
        self.machine.start()
        self.assertIs(self.machine.state, Stage4State.S4_INTRO)
        self.assertTrue(self.machine.begin_round())
        self.assertIs(self.machine.state, Stage4State.S4_TURN_TT)
        # 孩子抢先：立刻轮到自己，不扣分。
        self.assertTrue(self.machine.choose("me"))
        self.assertIs(self.machine.state, Stage4State.S4_TURN_CHILD)
        self.assertTrue(self.machine.complete_round("child"))
        self.assertIs(self.machine.state, Stage4State.S4_PLACED)
        self.assertEqual(len(self.machine.placed), 1)
        self.assertTrue(self.machine.next_round())
        self.assertIs(self.machine.state, Stage4State.S4_TURN_TT)
        self.assertEqual(self.machine.round_index, 1)

    def test_together_and_you_complete_rounds(self):
        self.machine.start()
        self.machine.begin_round()
        self.assertTrue(self.machine.choose("together"))
        self.assertEqual(self.machine.placed[-1]["source"], "together")
        self.machine.next_round()
        self.machine.begin_round()
        self.assertTrue(self.machine.choose("you"))
        self.assertEqual(self.machine.placed[-1]["source"], "tt")

    def test_all_done_transitions(self):
        self.machine.start()
        for _ in range(3):
            self.machine.begin_round()
            self.machine.complete_round("child")
            if not self.machine.all_done:
                self.machine.next_round()
        self.assertTrue(self.machine.all_done)
        self.assertEqual(self.prompts[-1], S4_ALL_DONE_01)
        self.assertTrue(self.machine.next_round())
        self.assertIs(self.machine.state, Stage4State.S4_TRANSITION)

    def test_confirm_flow_and_skip(self):
        self.machine.start()
        self.machine.begin_round()
        self.machine.child_turn()
        self.assertTrue(self.machine.propose_place("basket", source="vision_medium"))
        self.assertTrue(self.machine.confirm_yes())
        self.assertEqual(self.machine.placed[-1]["item"], "basket")
        self.machine.next_round()
        self.assertTrue(self.machine.choose("skip"))
        self.assertIs(self.machine.state, Stage4State.S4_TRANSITION)


class Stage4ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage4"].update({"intro_ms": 5, "tt_turn_ms": 5,
                                   "placed_ms": 5, "transition_ms": 5,
                                   "asr_retry_ms": 5, "hand_cue_ms": 5})
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-4")
        self.session = Session.new("sess-4")
        self.machine = Stage4Machine()
        self.order = []
        self.ui = FakeUI(self.order)
        self.voice = FakeVoice(self.order)
        self.hand = FakeHand(self.order)
        self.scheduler = FakeScheduler()
        self.asr = FakeASR(events=self.events, vocabulary=VOCABULARY_STAGE4,
                           high_priority=HIGH_PRIORITY_STAGE4)
        self.rewards = RewardGesturePicker({"enabled": False}, events=self.events)
        self.controller = Stage4Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, rewards=self.rewards,
            asr=self.asr, vision_actions=None)

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def _rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def test_start_to_child_turn_with_pointing(self):
        self.controller.start()
        self.assertEqual(self.ui.last_view.prompt_id, S4_START_01)
        self.assertTrue(self.scheduler.has("intro"))
        self.scheduler.fire("intro")
        self.assertIs(self.machine.state, Stage4State.S4_TURN_TT)
        self.assertEqual(self.ui.last_view.prompt_id, S4_TURN_TT_01)
        self.assertTrue(self.scheduler.has("hand_H02"))
        self.scheduler.fire("hand_H02")
        self.assertIn("H02", self.hand.actions())
        self.scheduler.fire("tt_turn")
        self.assertIs(self.machine.state, Stage4State.S4_TURN_CHILD)
        self.assertEqual(self.ui.last_view.prompt_id, S4_TURN_CHILD_01)
        self.assertEqual(self.ui.last_view.choices,
                         ("ready", "you", "together", "skip"))

    def test_three_rounds_record_layout_and_highfive(self):
        self.controller.start()
        self.scheduler.fire("intro")
        self.scheduler.fire("tt_turn")
        self.controller.choose("ready")
        self.assertEqual(len(self.machine.placed), 1)
        self.scheduler.fire("next_round")
        self.scheduler.fire("tt_turn")
        self.controller.choose("together")
        self.assertEqual(len(self.machine.placed), 2)
        self.scheduler.fire("next_round")
        self.scheduler.fire("tt_turn")
        self.controller.choose("you")
        self.assertEqual(len(self.machine.placed), 3)
        self.assertTrue(self.machine.all_done)
        self.assertEqual(self.ui.last_view.prompt_id, S4_ALL_DONE_01)
        self.assertTrue(self.scheduler.has("hand_H09"))
        self.assertEqual(len(self.session.game_summary()["layout"]), 3)

    def test_vision_high_confidence_completes_child_round(self):
        self.controller.start()
        self.scheduler.fire("intro")
        self.scheduler.fire("tt_turn")
        result = VisionActionResult("place_item", 0.9, "blanket", "野餐布")
        self.controller.on_vision_action(result)
        self.controller.on_vision_action(result)
        self.assertEqual(len(self.machine.placed), 1)
        self.assertEqual(self._rows("stage4_round_completed")[-1]["source"],
                         "vision_high")

    def test_vision_medium_needs_confirmation(self):
        self.controller.start()
        self.scheduler.fire("intro")
        self.scheduler.fire("tt_turn")
        result = VisionActionResult("place_item", 0.65, "blanket", "篮子")
        self.controller.on_vision_action(result)
        self.controller.on_vision_action(result)
        self.assertIs(self.machine.state, Stage4State.S4_CONFIRM)
        self.assertTrue(self.controller.choose("yes"))
        self.assertEqual(len(self.machine.placed), 1)

    def test_safety_event_stops_hand_immediately(self):
        self.controller.start()
        self.controller.on_safety_event(True)
        self.assertIn("H08", self.hand.actions())
        self.assertTrue(self._rows("safety_pause"))

    def test_asr_stop_and_privacy(self):
        self.controller.start()
        self.asr.result = ASRResult("停止", 0.97)
        self.controller.begin_listening()
        self.controller.handle_asr_result(self.asr.result)
        self.assertIs(self.machine.state, Stage4State.S4_END)
        self.assertIsNone(has_forbidden_field(self._rows()))


if __name__ == "__main__":
    unittest.main()

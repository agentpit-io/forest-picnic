from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog, has_forbidden_field
from core.prompts_stage6 import (
    HIGH_PRIORITY_STAGE6, S6_ASK_01, S6_END_01, S6_HOME_01, S6_START_01,
    S6_SUMMARY_01, S6_THANKS_01, VOCABULARY_STAGE6,
    assert_stage6_prompts_valid, extension_suggestion,
)
from core.session import Session
from core.state_machine_stage6 import Stage6Machine, Stage6State
from fakes import FakeASR, FakeHand, FakeScheduler, FakeUI, FakeVoice
from services.asr import ASRResult
from services.reward_gestures import RewardGesturePicker
from stages.stage6 import Stage6Controller


class Stage6PromptTest(unittest.TestCase):
    def test_prompt_table_valid(self):
        self.assertIsNone(assert_stage6_prompts_valid())
        self.assertTrue(extension_suggestion("home"))


class Stage6MachineTest(unittest.TestCase):
    def setUp(self):
        self.prompts = []
        self.machine = Stage6Machine(on_prompt=self.prompts.append)

    def test_flow_to_thanks_and_end(self):
        self.machine.start()
        self.assertIs(self.machine.state, Stage6State.S6_PICNIC)
        self.machine.summary()
        self.machine.ask_extensions()
        self.assertIs(self.machine.state, Stage6State.S6_CHOOSE)
        self.assertTrue(self.machine.choose_extension("kindergarten"))
        self.assertIs(self.machine.state, Stage6State.S6_SCENE)
        self.assertTrue(self.machine.thanks())
        self.assertIs(self.machine.state, Stage6State.S6_THANKS)
        self.assertTrue(self.machine.choose("today_end"))
        self.assertIs(self.machine.state, Stage6State.S6_END)
        self.assertTrue(self.machine.is_ended())

    def test_today_end_is_valid_and_rest(self):
        self.machine.start()
        self.machine.ask_extensions()
        self.assertTrue(self.machine.choose("today_end"))
        self.assertIs(self.machine.state, Stage6State.S6_END)
        self.machine.state = Stage6State.S6_CHOOSE
        self.assertTrue(self.machine.rest())
        self.assertIs(self.machine.state, Stage6State.S6_PAUSE)
        self.assertTrue(self.machine.resume())
        self.assertIs(self.machine.state, Stage6State.S6_CHOOSE)


class Stage6ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage6"].update({"summary_ms": 5, "summary_hold_ms": 5,
                                   "scene_ms": 5, "asr_retry_ms": 5,
                                   "hand_cue_ms": 5})
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": True, "pool": ["H07"],
                                       "seed": 1, "max_per_stage": 1}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-6")
        self.session = Session.new("sess-6")
        self.session.record_food("apple")
        self.session.record_found("leaf")
        self.session.record_layout("blanket", "child")
        self.session.record_mood("m_continue")
        self.machine = Stage6Machine()
        self.order = []
        self.ui = FakeUI(self.order)
        self.voice = FakeVoice(self.order)
        self.hand = FakeHand(self.order)
        self.scheduler = FakeScheduler()
        self.asr = FakeASR(events=self.events, vocabulary=VOCABULARY_STAGE6,
                           high_priority=HIGH_PRIORITY_STAGE6)
        self.rewards = RewardGesturePicker(self.cfg["reward_gestures"],
                                           events=self.events)
        self.controller = Stage6Controller(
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

    def test_start_summarizes_previous_choices_and_rewards(self):
        self.controller.start()
        self.assertEqual(self.ui.last_view.prompt_id, S6_START_01)
        self.assertTrue(self.scheduler.has("hand_H07"))
        self.scheduler.fire("hand_H07")
        self.assertIn("H07", self.hand.actions())
        self.assertTrue(self._rows("reward_gesture_selected"))
        self.assertTrue(self.scheduler.has("summary"))
        self.scheduler.fire("summary")
        text = self.ui.last_view.subtitle
        self.assertEqual(text, "看看我们的野餐")
        spoken = [prompt for prompt, _ in self.voice.spoken]
        self.assertIn(S6_SUMMARY_01, spoken)

    def test_extension_records_suggestion_and_offers_highfive(self):
        self.controller.start()
        self.scheduler.fire("summary")
        self.scheduler.fire("ask")
        self.assertEqual(self.ui.last_view.prompt_id, S6_ASK_01)
        self.assertTrue(self.controller.choose("home"))
        self.assertEqual(self.ui.last_view.prompt_id, S6_HOME_01)
        ext = self.session.game_summary()["extension"]
        self.assertEqual(ext["key"], "home")
        self.assertIn("水果", ext["suggestion"])
        suggestion = self._rows("stage6_adult_suggestion")[-1]
        self.assertTrue(suggestion["suggestion"])
        self.assertTrue(self.scheduler.has("hand_H09"))
        self.assertTrue(self.scheduler.has("thanks"))

    def test_thanks_and_today_end_saves_progress(self):
        self.controller.start()
        self.scheduler.fire("summary")
        self.scheduler.fire("ask")
        self.controller.choose("friends")
        self.scheduler.fire("thanks")
        self.assertEqual(self.ui.last_view.prompt_id, S6_THANKS_01)
        self.assertTrue(self.controller.choose("today_end"))
        self.assertIs(self.machine.state, Stage6State.S6_END)
        self.assertEqual(self.ui.last_view.prompt_id, S6_END_01)
        self.assertIn("H08", self.hand.actions())
        self.assertTrue(self._rows("session_end"))
        self.assertTrue(any(row.get("ended") is True
                            for row in self._rows("progress_saved")))
        self.assertIsNone(has_forbidden_field(self._rows()))

    def test_asr_home_extension(self):
        self.controller.start()
        self.scheduler.fire("summary")
        self.scheduler.fire("ask")
        self.asr.result = ASRResult("家里", 0.95)
        self.controller.begin_listening()
        self.controller.handle_asr_result(self.asr.result)
        self.assertEqual(self.ui.last_view.prompt_id, S6_HOME_01)
        self.assertEqual(self.session.game_summary()["extension"]["key"], "home")


if __name__ == "__main__":
    unittest.main()

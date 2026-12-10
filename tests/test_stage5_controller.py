from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog, has_forbidden_field
from core.prompts_stage5 import (
    HIGH_PRIORITY_STAGE5, S5_CHANGE_01, S5_COMFORT_01, S5_COMFORT_OK_01,
    S5_CONTINUE_01, S5_HELP_01, S5_NO_01, S5_REST_01, S5_START_01,
    S5_STORY_01, S5_UNKNOWN_01, VOCABULARY_STAGE5,
    assert_stage5_prompts_valid,
)
from core.session import Session
from core.state_machine_stage5 import Stage5Machine, Stage5State
from fakes import FakeASR, FakeHand, FakeScheduler, FakeUI, FakeVoice
from services.asr import ASRResult
from services.reward_gestures import RewardGesturePicker
from stages.stage5 import Stage5Controller


class Stage5PromptTest(unittest.TestCase):
    def test_prompt_table_valid_and_six_cards(self):
        self.assertIsNone(assert_stage5_prompts_valid())
        from core.prompts_stage5 import MOOD_CHOICES
        self.assertEqual(len(MOOD_CHOICES), 6)


class Stage5MachineTest(unittest.TestCase):
    def setUp(self):
        self.prompts = []
        self.logs = []
        self.machine = Stage5Machine(
            on_prompt=self.prompts.append,
            on_log=lambda event, fields: self.logs.append((event, fields)))

    def test_mood_paths(self):
        self.machine.start()
        for mood, state in (("m_continue", Stage5State.S5_DONE),
                            ("m_help", Stage5State.S5_HELP),
                            ("m_change", Stage5State.S5_CHANGE),
                            ("m_no", Stage5State.S5_DONE)):
            self.machine.state = Stage5State.S5_ASK
            self.assertTrue(self.machine.choose(mood))
            self.assertIs(self.machine.state, state)

    def test_rest_is_pause_and_resume_returns_to_cards(self):
        self.machine.start()
        self.assertTrue(self.machine.choose("m_rest"))
        self.assertIs(self.machine.state, Stage5State.S5_REST)
        self.assertEqual(self.prompts[-1], S5_REST_01)
        self.assertTrue(self.machine.resume())
        self.assertIs(self.machine.state, Stage5State.S5_ASK)

    def test_unknown_does_not_keep_asking(self):
        self.machine.start()
        self.assertTrue(self.machine.choose("m_unknown"))
        self.assertIs(self.machine.state, Stage5State.S5_ASK)
        self.assertEqual(self.prompts[-1], S5_UNKNOWN_01)
        unknown_logs = [fields for event, fields in self.logs
                        if event == "stage5_mood" and fields["mood"] == "m_unknown"]
        self.assertTrue(unknown_logs)

    def test_comfort_and_alternative(self):
        self.machine.start()
        self.assertTrue(self.machine.comfort())
        self.assertIs(self.machine.state, Stage5State.S5_COMFORT)
        self.assertTrue(self.machine.comfort_done())
        self.assertEqual(self.prompts[-1], S5_COMFORT_OK_01)
        self.machine.state = Stage5State.S5_CHANGE
        self.assertTrue(self.machine.choose("story"))
        self.assertIs(self.machine.state, Stage5State.S5_DONE)
        self.assertEqual(self.prompts[-1], S5_STORY_01)


class Stage5ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage5"].update({"done_ms": 5, "transition_ms": 5,
                                   "asr_retry_ms": 5, "hand_cue_ms": 5})
        self.cfg["parent_mode"]["touch_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-5")
        self.session = Session.new("sess-5")
        self.machine = Stage5Machine()
        self.order = []
        self.ui = FakeUI(self.order)
        self.voice = FakeVoice(self.order)
        self.hand = FakeHand(self.order)
        self.scheduler = FakeScheduler()
        self.asr = FakeASR(events=self.events, vocabulary=VOCABULARY_STAGE5,
                           high_priority=HIGH_PRIORITY_STAGE5)
        self.rewards = RewardGesturePicker({"enabled": False}, events=self.events)
        self.controller = Stage5Controller(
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

    def test_start_shows_six_cards_and_title(self):
        self.controller.start()
        self.assertEqual(self.ui.last_view.prompt_id, S5_START_01)
        self.assertEqual(len(self.ui.last_view.choices), 6)
        self.assertEqual(self.ui.last_view.title, "现在，你想怎样？")
        self.assertEqual(self.ui.last_view.subtitle, "你想怎样？")

    def test_rest_lowers_stimulation_and_uses_h08(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("m_rest"))
        self.assertIs(self.machine.state, Stage5State.S5_REST)
        self.assertTrue(self.ui.last_view.calm)
        self.assertFalse(self.ui.last_view.title)
        self.assertIn("H08", self.hand.actions())
        self.assertIn("rest", self.voice.stops)
        self.assertEqual(self.session.game_summary()["mood"], "m_rest")

    def test_continue_reaches_next_stage(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("m_continue"))
        self.assertEqual(self.ui.last_view.prompt_id, S5_CONTINUE_01)
        self.assertTrue(self.scheduler.has("done"))
        self.scheduler.fire("done")
        self.assertIs(self.machine.state, Stage5State.S5_TRANSITION)
        self.assertTrue(self.scheduler.has("transition"))
        self.scheduler.fire("transition")
        self.assertIs(self.machine.state, Stage5State.S5_NEXT)

    def test_help_and_comfort_touch(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("m_help"))
        self.assertEqual(self.ui.last_view.prompt_id, S5_HELP_01)
        self.assertTrue(self.controller.choose("comfort"))
        self.assertEqual(self.ui.last_view.prompt_id, S5_COMFORT_01)
        self.assertTrue(self.scheduler.has("hand_T02"))
        self.scheduler.fire("hand_T02")
        self.assertEqual(self.controller._touch_hand_action, "comfort_touch")
        self.controller.on_touch_detected({"action": "comfort_touch", "fingers": 2})
        self.assertEqual(self.ui.last_view.prompt_id, S5_COMFORT_OK_01)
        self.assertTrue(self._rows("stage5_comfort_success"))
        self.assertTrue(self.session.game_summary())

    def test_change_menu(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("m_change"))
        self.assertEqual(self.ui.last_view.prompt_id, S5_CHANGE_01)
        self.assertTrue(self.controller.choose("look"))
        self.assertEqual(self.ui.last_view.prompt_id, "S5_LOOK_01")
        self.assertTrue(self.scheduler.has("done"))

    def test_unknown_remains_without_followup(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("m_unknown"))
        self.assertIs(self.machine.state, Stage5State.S5_ASK)
        self.assertEqual(self.ui.last_view.prompt_id, S5_UNKNOWN_01)
        self.assertEqual(len(self.ui.last_view.choices), 6)

    def test_no_path_uses_h08_safe_rest(self):
        self.controller.start()
        self.assertTrue(self.controller.choose("m_no"))
        self.assertEqual(self.ui.last_view.prompt_id, S5_NO_01)
        self.assertIn("H08", self.hand.actions())

    def test_no_emotion_inference_and_privacy(self):
        self.controller.start()
        self.controller.choose("m_rest")
        self.controller.choose("stop")
        rows = self._rows()
        self.assertIsNone(has_forbidden_field(rows))
        for row in rows:
            self.assertNotIn("emotion", str(row.get("event_type", "")))
            self.assertNotIn("mood_score", row)
        self.assertTrue(any(row.get("event_type") == "stage5_mood"
                            and row.get("mood") for row in rows))


if __name__ == "__main__":
    unittest.main()

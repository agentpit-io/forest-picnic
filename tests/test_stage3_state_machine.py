from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from core.prompts import FORBIDDEN_DISPLAY_WORDS
from core.prompts_stage3 import (
    S3_CHANGE_01, S3_FOUND_OTHER_01, S3_FOUND_TARGET_01, S3_HINT_01,
    S3_NEXT_01, S3_REST_01, S3_START_01, S3_STOP_01, S3_TRANSITION_01,
    assert_stage3_prompts_valid, target_label,
)
from core.state_machine_stage3 import Stage3Machine, Stage3State


class Stage3PromptTest(unittest.TestCase):
    def test_prompt_table_is_valid(self):
        self.assertEqual(assert_stage3_prompts_valid(), None)

    def test_no_failure_words(self):
        from core.prompts_stage3 import PROMPTS
        for prompt in PROMPTS.values():
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, prompt.subtitle)
                self.assertNotIn(word, prompt.voice_text)


class Stage3MachineTest(unittest.TestCase):
    def setUp(self):
        self.prompts = []
        self.logs = []
        self.machine = Stage3Machine(
            on_prompt=self.prompts.append,
            on_log=lambda event, fields: self.logs.append((event, fields)))

    def test_start_enters_explore(self):
        self.assertTrue(self.machine.start())
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertEqual(self.prompts, [S3_START_01])
        self.assertEqual(self.machine.target, "cloth")

    def test_found_target_and_neutral_other(self):
        self.machine.start()
        self.assertTrue(self.machine.discover("cloth", source="touch"))
        self.assertIs(self.machine.state, Stage3State.S3_FOUND)
        self.assertTrue(self.machine.found_target)
        self.assertEqual(self.prompts[-1], S3_FOUND_TARGET_01)
        self.machine.choose("continue")
        self.assertTrue(self.machine.discover("leaf", source="vision"))
        self.assertFalse(self.machine.found_target)
        self.assertEqual(self.prompts[-1], S3_FOUND_OTHER_01)
        found = [fields for event, fields in self.logs if event == "stage3_found"]
        self.assertEqual(found[-1]["label"], "树叶")
        self.assertFalse(found[-1]["is_target"])

    def test_duplicate_found_is_gentle(self):
        self.machine.start()
        self.machine.discover("leaf")
        self.machine.choose("continue")
        self.assertFalse(self.machine.discover("leaf"))
        self.assertEqual(self.prompts[-1], "S3_ALREADY_01")

    def test_hint_and_change_target(self):
        self.machine.start()
        self.assertTrue(self.machine.hint())
        self.assertEqual(self.prompts[-1], S3_HINT_01)
        self.assertEqual(self.machine.hint_count, 1)
        self.assertTrue(self.machine.change_target())
        self.assertEqual(self.machine.target, "leaf")
        self.assertEqual(self.prompts[-1], S3_CHANGE_01)

    def test_confirm_flow(self):
        self.machine.start()
        self.assertTrue(self.machine.propose_found("rabbit", source="vision_medium"))
        self.assertIs(self.machine.state, Stage3State.S3_CONFIRM)
        self.assertTrue(self.machine.confirm_yes())
        self.assertIs(self.machine.state, Stage3State.S3_FOUND)
        self.assertEqual(self.machine.found_items, ["rabbit"])

    def test_rest_resume_and_stop(self):
        self.machine.start()
        self.assertTrue(self.machine.rest())
        self.assertIs(self.machine.state, Stage3State.S3_PAUSE)
        self.assertEqual(self.prompts[-1], S3_REST_01)
        self.assertTrue(self.machine.choose("continue"))
        self.assertIs(self.machine.state, Stage3State.S3_EXPLORE)
        self.assertTrue(self.machine.stop("child"))
        self.assertIs(self.machine.state, Stage3State.S3_END)
        self.assertEqual(self.prompts[-1], S3_STOP_01)

    def test_transition_after_found_or_timeout(self):
        self.machine.start()
        self.machine.discover("leaf")
        self.assertTrue(self.machine.transition("explore_time"))
        self.assertEqual(self.prompts[-1], S3_TRANSITION_01)
        self.assertTrue(self.machine.transition_done())
        self.assertIs(self.machine.state, Stage3State.S3_NEXT)
        self.assertEqual(self.prompts[-1], S3_NEXT_01)

    def test_restart_resets_found_items(self):
        self.machine.start()
        self.machine.discover("cloth")
        self.machine.stop("child")
        self.assertTrue(self.machine.restart())
        self.assertEqual(self.machine.found_items, [])
        self.assertEqual(self.machine.target, "cloth")
        self.assertEqual(self.prompts[-1], S3_START_01)

    def test_target_label_is_chinese(self):
        self.assertEqual(target_label("cloth"), "蓝色野餐布")


if __name__ == "__main__":
    unittest.main()

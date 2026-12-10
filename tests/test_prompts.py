from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from core import state_machine as sm
from core.prompts import (
    ALLOWED_HAND_ACTIONS,
    FORBIDDEN_DISPLAY_WORDS,
    PROMPTS,
    S1_END_01,
    S1_HELLO_01,
    S1_HIGHFIVE_CUE_01,
    S1_REST_01,
    S1_REPEAT_01,
    STAGE1_PROMPT_IDS,
    validate_prompts,
)


class PromptTableTest(unittest.TestCase):
    def test_table_is_valid(self):
        self.assertEqual(validate_prompts(), [])

    def test_every_stage1_prompt_has_bindings(self):
        for prompt_id in STAGE1_PROMPT_IDS:
            prompt = PROMPTS[prompt_id]
            self.assertTrue(prompt.animation, prompt_id)
            self.assertIn(prompt.hand_action_id, ALLOWED_HAND_ACTIONS, prompt_id)
            if prompt_id != S1_REPEAT_01:
                self.assertTrue(prompt.subtitle, prompt_id)
                self.assertTrue(prompt.voice_text, prompt_id)

    def test_subtitles_within_twelve_chars(self):
        for prompt in PROMPTS.values():
            if prompt.prompt_id == S1_REPEAT_01:
                continue
            self.assertLessEqual(len(prompt.subtitle), 12,
                                 f"{prompt.prompt_id}: {prompt.subtitle}")

    def test_no_failure_words(self):
        for prompt in PROMPTS.values():
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, prompt.subtitle, prompt.prompt_id)
                self.assertNotIn(word, prompt.voice_text, prompt.prompt_id)

    def test_only_h01_h08_h09_hand_actions(self):
        used = {prompt.hand_action_id for prompt in PROMPTS.values()
                if prompt.hand_action_id}
        self.assertEqual(used, {"H01", "H08", "H09"})
        self.assertEqual(PROMPTS[S1_HELLO_01].hand_action_id, "H01")
        self.assertEqual(PROMPTS[S1_HIGHFIVE_CUE_01].hand_action_id, "H09")
        self.assertEqual(PROMPTS[S1_REST_01].hand_action_id, "H08")
        self.assertEqual(PROMPTS[S1_END_01].hand_action_id, "H08")
        for prompt in PROMPTS.values():
            self.assertNotIn(prompt.hand_action_id, ("H02", "H03", "H04", "H05",
                                                     "H06", "H07", "T01", "T02",
                                                     "T03", "T04"))

    def test_state_machine_prompt_ids_exist(self):
        referenced = {
            value for name, value in vars(sm).items()
            if name.startswith(("S1_", "S2_")) and isinstance(value, str)
        }
        self.assertTrue(referenced)
        for prompt_id in referenced:
            self.assertIn(prompt_id, PROMPTS)

    def test_to_dict_contains_multimodal_bindings(self):
        data = PROMPTS[S1_HELLO_01].to_dict()
        for key in ("prompt_id", "character", "voice_profile_id", "voice_text",
                    "subtitle", "screen_animation", "hand_action_id",
                    "interruptible"):
            self.assertIn(key, data)
        self.assertEqual(data["hand_action_id"], "H01")
        self.assertEqual(data["character"], "团团")
        self.assertEqual(data["voice_profile_id"], "tuantuan_zh_cn_v1")

    def test_repeat_is_runtime_template(self):
        self.assertEqual(PROMPTS[S1_REPEAT_01].subtitle, "")
        self.assertEqual(PROMPTS[S1_REPEAT_01].voice_text, "")
        self.assertIsNone(PROMPTS[S1_REPEAT_01].hand_action_id)

    def test_rest_and_end_do_not_start_new_voice(self):
        self.assertFalse(PROMPTS[S1_REST_01].voice_on_enter)
        self.assertFalse(PROMPTS[S1_END_01].voice_on_enter)


if __name__ == "__main__":
    unittest.main()

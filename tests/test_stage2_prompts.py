from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from core import state_machine_stage2 as sm
from core.prompts_stage2 import (
    BASKET_ITEMS,
    CONFIRMABLE,
    FORBIDDEN_DISPLAY_WORDS,
    HIGH_PRIORITY_STAGE2,
    PROMPTS,
    S2_HELP_01,
    S2_REST_01,
    S2_STOP_01,
    STAGE2_HAND_ACTIONS,
    STAGE2_PROMPT_IDS,
    VOCABULARY_STAGE2,
    validate_stage2_prompts,
)
from services.asr import HIGH_PRIORITY_INTENTS, classify


class Stage2PromptTableTest(unittest.TestCase):
    def test_table_is_valid(self):
        self.assertEqual(validate_stage2_prompts(), [])

    def test_every_prompt_has_multimodal_bindings(self):
        for prompt_id in STAGE2_PROMPT_IDS:
            prompt = PROMPTS[prompt_id]
            self.assertTrue(prompt.subtitle, prompt_id)
            self.assertTrue(prompt.voice_text, prompt_id)
            self.assertTrue(prompt.animation, prompt_id)
            self.assertIn(prompt.hand_action_id, STAGE2_HAND_ACTIONS, prompt_id)

    def test_subtitles_within_twelve_chars(self):
        for prompt in PROMPTS.values():
            self.assertLessEqual(len(prompt.subtitle), 12,
                                 f"{prompt.prompt_id}: {prompt.subtitle}")

    def test_no_failure_words(self):
        for prompt in PROMPTS.values():
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, prompt.subtitle, prompt.prompt_id)
                self.assertNotIn(word, prompt.voice_text, prompt.prompt_id)

    def test_only_h05_and_h08(self):
        used = {prompt.hand_action_id for prompt in PROMPTS.values()
                if prompt.hand_action_id}
        self.assertEqual(used, {"H05", "H08"})
        self.assertEqual(PROMPTS[S2_HELP_01].hand_action_id, "H05")
        self.assertEqual(PROMPTS[S2_REST_01].hand_action_id, "H08")
        self.assertEqual(PROMPTS[S2_STOP_01].hand_action_id, "H08")
        for prompt in PROMPTS.values():
            self.assertNotIn(prompt.hand_action_id,
                             ("H01", "H02", "H03", "H04", "H06", "H07",
                              "H09", "T01", "T02", "T03", "T04"))

    def test_rest_and_stop_do_not_start_new_voice(self):
        self.assertFalse(PROMPTS[S2_REST_01].voice_on_enter)
        self.assertFalse(PROMPTS[S2_STOP_01].voice_on_enter)

    def test_state_machine_prompt_ids_exist(self):
        referenced = {
            value for name, value in vars(sm).items()
            if name.startswith("S2_") and isinstance(value, str)
        }
        self.assertTrue(referenced)
        for prompt_id in referenced:
            self.assertIn(prompt_id, PROMPTS)

    def test_required_vocabulary(self):
        expected = {
            "苹果": "apple", "香蕉": "banana", "不要": "no",
            "帮帮我": "help", "休息": "rest", "停止": "stop",
            "够了": "enough",
        }
        for word, intent in expected.items():
            decision = classify(word, 0.95, vocabulary=VOCABULARY_STAGE2,
                                high_priority=HIGH_PRIORITY_STAGE2)
            self.assertEqual(decision.intent, intent, word)
            self.assertEqual(decision.bucket, "high", word)

    def test_stage2_no_is_high_priority_but_stage1_unchanged(self):
        stage2 = classify("不要", 0.65, vocabulary=VOCABULARY_STAGE2,
                          high_priority=HIGH_PRIORITY_STAGE2)
        self.assertEqual(stage2.intent, "no")
        self.assertTrue(stage2.is_high_priority)
        # 阶段一默认词表里「不要」仍然是 rest，行为未被阶段二改坏。
        stage1 = classify("不要", 0.65)
        self.assertEqual(stage1.intent, "rest")
        self.assertEqual(stage1.bucket, "medium")
        self.assertTrue(HIGH_PRIORITY_INTENTS >= {"stop", "rest"})

    def test_confirmable_targets_have_prompts(self):
        for action in CONFIRMABLE:
            self.assertTrue(action in BASKET_ITEMS or action in ("enough", "none", "skip"))


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from core.prompts_stage2 import (
    S2_ALREADY_01,
    S2_APPLE_01,
    S2_BANANA_01,
    S2_CONFIRM_APPLE_01,
    S2_CONFIRM_ENOUGH_01,
    S2_HELP_01,
    S2_MORE_01,
    S2_NEXT_01,
    S2_NO_01,
    S2_NONE_01,
    S2_REMOVE_01,
    S2_REST_01,
    S2_START_01,
    S2_STOP_01,
    S2_TRANSITION_01,
)
from core.state_machine_stage2 import Stage2Machine, Stage2State


class Recorder:
    def __init__(self):
        self.states = []
        self.prompts = []
        self.logs = []

    def machine(self):
        return Stage2Machine(
            on_state=lambda state, reason: self.states.append((state, reason)),
            on_prompt=self.prompts.append,
            on_log=lambda event, fields: self.logs.append((event, dict(fields))),
        )

    @property
    def last_prompt(self):
        return self.prompts[-1] if self.prompts else None

    def log(self, event):
        return [fields for name, fields in self.logs if name == event]


class Stage2MachineTest(unittest.TestCase):
    def setUp(self):
        self.rec = Recorder()
        self.m = self.rec.machine()

    def _start(self):
        self.assertTrue(self.m.start())
        return self.m

    def test_start_basket_empty_three_cards(self):
        self._start()
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.m.items, [])
        self.assertEqual(self.m.choices_visible(), ("ready", "none"))
        self.assertEqual(self.rec.prompts, [S2_START_01])
        self.assertTrue(self.m.show_help())
        self.assertTrue(self.m.show_no())
        self.assertTrue(self.m.show_rest())
        self.assertTrue(self.m.show_stop())
        self.assertFalse(self.m.show_restart())

    def test_apple_added_then_enough_transitions_to_next(self):
        self._start()
        self.assertTrue(self.m.choose("apple"))
        self.assertIs(self.m.state, Stage2State.S2_AFTER_ADD)
        self.assertEqual(self.m.items, ["apple"])
        self.assertEqual(self.rec.last_prompt, S2_APPLE_01)
        self.assertEqual(self.m.choices_visible(), ("continue", "enough", "change"))
        self.assertEqual(self.rec.log("stage2_basket_added")[-1]["item"], "apple")
        self.assertTrue(self.m.choose("enough"))
        self.assertIs(self.m.state, Stage2State.S2_TRANSITION)
        self.assertEqual(self.rec.last_prompt, S2_TRANSITION_01)
        self.assertTrue(self.m.transition_done())
        self.assertIs(self.m.state, Stage2State.S2_NEXT)
        self.assertEqual(self.rec.last_prompt, S2_NEXT_01)
        self.assertEqual(self.m.choices_visible(), ("end",))
        self.assertTrue(self.m.show_restart())

    def test_banana_added(self):
        self._start()
        self.assertTrue(self.m.choose("banana"))
        self.assertEqual(self.m.items, ["banana"])
        self.assertEqual(self.rec.last_prompt, S2_BANANA_01)

    def test_continue_offers_remaining_item_and_enough(self):
        self._start()
        self.m.choose("apple")
        self.assertTrue(self.m.choose("continue"))
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.rec.last_prompt, S2_MORE_01)
        self.assertEqual(self.m.choices_visible(), ("ready", "enough"))
        self.m.choose("banana")
        self.m.choose("continue")
        self.assertEqual(self.m.choices_visible(), ("ready", "enough"))

    def test_none_keeps_basket_empty_and_does_not_urge(self):
        self._start()
        self.assertTrue(self.m.choose("none"))
        self.assertIs(self.m.state, Stage2State.S2_NONE)
        self.assertEqual(self.m.items, [])
        self.assertEqual(self.rec.last_prompt, S2_NONE_01)
        self.assertEqual(self.m.choices_visible(), ("continue", "enough", "skip"))
        # 「先不放」没有催促计时器，也没有任何失败/错误日志。
        joined = " ".join(name for name, _ in self.rec.logs)
        self.assertNotIn("error", joined.lower())
        self.assertTrue(self.m.choose("skip"))
        self.assertIs(self.m.state, Stage2State.S2_TRANSITION)

    def test_change_removes_last_item(self):
        self._start()
        self.m.choose("apple")
        self.assertTrue(self.m.choose("change"))
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.m.items, [])
        self.assertEqual(self.rec.last_prompt, S2_REMOVE_01)
        self.assertEqual(self.rec.log("stage2_basket_removed")[-1]["item"], "apple")

    def test_no_removes_current_candidate_without_questioning(self):
        self._start()
        self.m.choose("apple")
        self.assertTrue(self.m.choose("no"))
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.m.items, [])
        self.assertEqual(self.rec.last_prompt, S2_NO_01)
        fields = self.rec.log("stage2_basket_removed")[-1]
        self.assertEqual(fields["item"], "apple")
        self.assertNotIn("why", fields)
        self.assertNotIn("reason_detail", fields)
        # 篮子是空的也平静接受。
        self.assertTrue(self.m.choose("no"))
        self.assertEqual(self.m.items, [])
        self.assertEqual(self.rec.last_prompt, S2_NO_01)

    def test_help_shows_simplified_choices_then_adds(self):
        self._start()
        self.assertTrue(self.m.choose("help"))
        self.assertIs(self.m.state, Stage2State.S2_HELP)
        self.assertEqual(self.rec.last_prompt, S2_HELP_01)
        self.assertEqual(self.m.choices_visible(), ("ready", "none", "continue"))
        self.assertTrue(self.m.simplified())
        self.assertTrue(self.m.show_help())  # 固定沟通栏保持可见
        self.assertTrue(self.m.choose("help"))  # 再点一次收起帮助
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.m.choose("help")
        self.m.choose("apple")
        self.assertIs(self.m.state, Stage2State.S2_AFTER_ADD)
        self.assertEqual(self.m.items, ["apple"])

    def test_confirm_yes_adds_and_change_does_not(self):
        self._start()
        self.assertTrue(self.m.propose_confirm("apple", source="asr_high"))
        self.assertIs(self.m.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.rec.last_prompt, S2_CONFIRM_APPLE_01)
        self.assertEqual(self.m.choices_visible(), ("yes", "change"))
        self.assertEqual(self.m.items, [])
        self.assertTrue(self.m.choose("change"))
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.m.items, [])

        self.m.propose_confirm("apple", source="asr_high")
        self.assertTrue(self.m.choose("yes"))
        self.assertIs(self.m.state, Stage2State.S2_AFTER_ADD)
        self.assertEqual(self.m.items, ["apple"])
        self.assertEqual(self.rec.log("stage2_basket_added")[-1]["source"], "asr_high")

    def test_confirm_enough_transitions(self):
        self._start()
        self.m.choose("apple")
        self.m.propose_confirm("enough", source="asr_high")
        self.assertIs(self.m.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.rec.last_prompt, S2_CONFIRM_ENOUGH_01)
        self.m.choose("yes")
        self.assertIs(self.m.state, Stage2State.S2_TRANSITION)

    def test_duplicate_item_is_calm(self):
        self._start()
        self.m.choose("apple")
        self.m.choose("continue")
        # 篮子里已有苹果时，即使被重复提出也不重复添加、不报错。
        self.assertFalse(self.m.add_item("apple"))
        self.assertEqual(self.m.items, ["apple"])
        self.assertEqual(self.rec.last_prompt, S2_ALREADY_01)

    def test_rest_and_resume_keeps_items(self):
        self._start()
        self.m.choose("apple")
        self.assertTrue(self.m.choose("rest"))
        self.assertIs(self.m.state, Stage2State.S2_PAUSE)
        self.assertEqual(self.rec.last_prompt, S2_REST_01)
        self.assertEqual(self.m.items, ["apple"])
        self.assertEqual(self.m.choices_visible(), ("continue", "end"))
        self.assertTrue(self.m.choose("continue"))
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.m.items, ["apple"])

    def test_stop_has_highest_priority(self):
        self._start()
        self.m.choose("apple")
        self.m.choose("rest")
        self.assertTrue(self.m.choose("stop"))
        self.assertIs(self.m.state, Stage2State.S2_END)
        self.assertEqual(self.rec.last_prompt, S2_STOP_01)
        self.assertFalse(self.m.choose("continue"))
        self.assertTrue(self.m.is_ended())
        self.assertTrue(self.m.show_restart())

    def test_next_placeholder_end(self):
        self._start()
        self.m.choose("none")
        self.m.choose("enough")
        self.m.transition_done()
        self.assertIs(self.m.state, Stage2State.S2_NEXT)
        self.assertTrue(self.m.choose("end"))
        self.assertIs(self.m.state, Stage2State.S2_END)

    def test_restart_resets_basket(self):
        self._start()
        self.m.choose("apple")
        self.m.stop("test")
        self.m.restart()
        self.assertIs(self.m.state, Stage2State.S2_BASKET)
        self.assertEqual(self.m.items, [])


if __name__ == "__main__":
    unittest.main()

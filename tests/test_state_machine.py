from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from core.prompts import (
    S1_ASR_RETRY_01,
    S1_END_01,
    S1_HELLO_01,
    S1_HELP_01,
    S1_HIGHFIVE_CUE_01,
    S1_HIGHFIVE_OK_01,
    S1_HIGHFIVE_WAIT_01,
    S1_HINT_01,
    S1_INTRO_01,
    S1_INVITE_01,
    S1_REST_01,
    S1_SKIP_01,
    S1_TRANSITION_01,
    S2_STUB_01,
)
from core.state_machine import Stage1Machine, Stage1State


class Recorder:
    def __init__(self):
        self.states = []
        self.prompts = []
        self.repeats = []
        self.transients = []
        self.logs = []

    def machine(self) -> Stage1Machine:
        return Stage1Machine(
            on_state=lambda state, reason: self.states.append((state, reason)),
            on_prompt=self.prompts.append,
            on_repeat=self.repeats.append,
            on_transient=self.transients.append,
            on_log=lambda event, fields: self.logs.append((event, dict(fields))),
        )

    @property
    def last_prompt(self):
        return self.prompts[-1] if self.prompts else None


def to_invite(machine):
    machine.start()
    machine.appear_done()


class Stage1MachineTest(unittest.TestCase):
    def setUp(self):
        self.rec = Recorder()
        self.m = self.rec.machine()

    def test_start_and_appear(self):
        self.assertTrue(self.m.start())
        self.assertFalse(self.m.start())
        self.assertIs(self.m.state, Stage1State.S1_APPEAR)
        self.assertEqual(self.rec.prompts, [S1_INTRO_01])
        self.assertTrue(self.m.appear_done())
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.assertEqual(self.rec.last_prompt, S1_INVITE_01)
        self.assertEqual(self.m.choices_visible(), ("hello", "highfive", "skip", "rest"))

    def test_hello_then_transition_to_stub(self):
        to_invite(self.m)
        self.assertTrue(self.m.choose("hello"))
        self.assertIs(self.m.state, Stage1State.S1_HELLO)
        self.assertEqual(self.rec.last_prompt, S1_HELLO_01)
        self.assertTrue(self.m.response_done())
        self.assertIs(self.m.state, Stage1State.S1_TRANSITION)
        self.assertEqual(self.rec.last_prompt, S1_TRANSITION_01)
        self.assertTrue(self.m.transition_done())
        self.assertIs(self.m.state, Stage1State.S2_STUB)
        self.assertEqual(self.rec.last_prompt, S2_STUB_01)

    def test_highfive_touch_then_transition(self):
        to_invite(self.m)
        self.assertTrue(self.m.choose("highfive"))
        self.assertIs(self.m.state, Stage1State.S1_HIGHFIVE)
        self.assertEqual(self.rec.last_prompt, S1_HIGHFIVE_CUE_01)
        self.assertEqual(self.m.choices_visible(), ())
        self.assertTrue(self.m.highfive_touched())
        self.assertIs(self.m.state, Stage1State.S1_HIGHFIVE_OK)
        self.assertEqual(self.rec.last_prompt, S1_HIGHFIVE_OK_01)
        self.assertEqual(self.m.choices_visible(), ())
        self.assertTrue(self.m.highfive_done())
        self.assertIs(self.m.state, Stage1State.S1_TRANSITION)
        self.assertEqual(self.rec.last_prompt, S1_TRANSITION_01)
        self.assertTrue(self.m.choose("skip") is False)

    def test_highfive_timeout_then_cards(self):
        to_invite(self.m)
        self.assertTrue(self.m.choose("highfive"))
        self.assertTrue(self.m.highfive_timeout())
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.assertEqual(self.rec.last_prompt, S1_HIGHFIVE_WAIT_01)
        self.assertEqual(self.m.choices_visible(),
                         ("hello", "highfive", "skip", "rest"))
        self.assertTrue(self.m.highfive_wait_done())
        self.assertEqual(self.rec.last_prompt, S1_INVITE_01)
        self.assertFalse(self.m.highfive_touched())

    def test_skip_goes_straight_to_transition(self):
        to_invite(self.m)
        self.assertTrue(self.m.choose("skip"))
        self.assertIs(self.m.state, Stage1State.S1_TRANSITION)
        self.assertEqual(self.rec.last_prompt, S1_SKIP_01)

    def test_help_returns_to_invite(self):
        to_invite(self.m)
        self.assertTrue(self.m.choose("help"))
        self.assertIs(self.m.state, Stage1State.S1_HELP)
        self.assertEqual(self.rec.last_prompt, S1_HELP_01)
        self.assertEqual(self.m.choices_visible(), ())
        self.assertTrue(self.m.help_done())
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.assertEqual(self.rec.last_prompt, S1_INVITE_01)

    def test_help_not_allowed_during_highfive(self):
        to_invite(self.m)
        self.m.choose("highfive")
        self.assertFalse(self.m.help())
        self.assertIs(self.m.state, Stage1State.S1_HIGHFIVE)

    def test_pause_and_resume_invite(self):
        to_invite(self.m)
        self.assertTrue(self.m.choose("rest"))
        self.assertIs(self.m.state, Stage1State.S1_PAUSE)
        self.assertEqual(self.rec.last_prompt, S1_REST_01)
        self.assertEqual(self.m.choices_visible(), ("continue", "end"))
        self.assertFalse(self.m.show_rest_stop())
        self.assertTrue(self.m.resume())
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.assertEqual(self.rec.last_prompt, S1_INVITE_01)

    def test_pause_from_highfive_resumes_invite(self):
        to_invite(self.m)
        self.m.choose("highfive")
        self.assertTrue(self.m.rest())
        self.assertTrue(self.m.resume())
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.assertEqual(self.rec.last_prompt, S1_INVITE_01)

    def test_end_from_pause_and_stub(self):
        to_invite(self.m)
        self.m.rest()
        self.assertTrue(self.m.choose("end"))
        self.assertIs(self.m.state, Stage1State.S1_END)

    def test_end_from_stub(self):
        to_invite(self.m)
        self.m.choose("skip")
        self.m.transition_done()
        self.assertTrue(self.m.choose("end"))
        self.assertIs(self.m.state, Stage1State.S1_END)

    def _drive_to(self, target: Stage1State) -> Stage1Machine:
        rec = Recorder()
        m = rec.machine()
        to_invite(m)
        if target is Stage1State.S1_HELLO:
            m.choose("hello")
        elif target is Stage1State.S1_HIGHFIVE:
            m.choose("highfive")
        elif target is Stage1State.S1_HELP:
            m.choose("help")
        elif target is Stage1State.S1_TRANSITION:
            m.choose("skip")
        elif target is Stage1State.S1_PAUSE:
            m.choose("rest")
        return m

    def test_stop_has_priority_from_every_state(self):
        for target in (Stage1State.S1_APPEAR, Stage1State.S1_INVITE,
                       Stage1State.S1_HELLO, Stage1State.S1_HIGHFIVE,
                       Stage1State.S1_HELP, Stage1State.S1_TRANSITION,
                       Stage1State.S1_PAUSE):
            with self.subTest(state=target):
                m = self.m if target is Stage1State.S1_APPEAR else self._drive_to(target)
                if target is Stage1State.S1_APPEAR:
                    m.start()
                self.assertTrue(m.stop("child"))
                self.assertIs(m.state, Stage1State.S1_END)
                self.assertFalse(m.stop("child"))

    def test_late_callbacks_cannot_override_stop(self):
        to_invite(self.m)
        self.m.choose("hello")
        self.m.stop("child")
        self.assertFalse(self.m.response_done())
        self.assertFalse(self.m.transition_done())
        self.assertFalse(self.m.rest())
        self.assertIs(self.m.state, Stage1State.S1_END)

    def test_rest_priority_during_hello_and_transition(self):
        to_invite(self.m)
        self.m.choose("hello")
        self.assertTrue(self.m.rest())
        self.assertIs(self.m.state, Stage1State.S1_PAUSE)
        self.assertFalse(self.m.response_done())
        self.assertIs(self.m.state, Stage1State.S1_PAUSE)

        rec = Recorder()
        m = rec.machine()
        to_invite(m)
        m.choose("skip")
        self.assertTrue(m.rest())
        self.assertFalse(m.transition_done())
        self.assertIs(m.state, Stage1State.S1_PAUSE)

    def test_hint_only_once_and_only_in_invite(self):
        to_invite(self.m)
        self.assertTrue(self.m.hint())
        self.assertEqual(self.rec.last_prompt, S1_HINT_01)
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.assertFalse(self.m.hint())
        self.m.choose("hello")
        self.assertFalse(self.m.hint())

    def test_repeat_current_line(self):
        to_invite(self.m)
        self.assertTrue(self.m.repeat())
        self.assertEqual(self.rec.repeats, [S1_INVITE_01])
        self.m.choose("highfive")
        self.assertTrue(self.m.repeat())
        self.assertEqual(self.rec.repeats, [S1_INVITE_01, S1_HIGHFIVE_CUE_01])
        self.m.rest()
        self.assertFalse(self.m.repeat())

    def test_asr_low_confidence_is_transient(self):
        to_invite(self.m)
        self.assertTrue(self.m.asr_low_confidence())
        self.assertEqual(self.rec.transients, [S1_ASR_RETRY_01])
        self.assertIs(self.m.state, Stage1State.S1_INVITE)
        self.m.choose("hello")
        self.assertFalse(self.m.asr_low_confidence())

    def test_restart_resets_session_flags(self):
        to_invite(self.m)
        self.m.hint()
        self.m.stop("child")
        self.assertIs(self.m.state, Stage1State.S1_END)
        self.assertTrue(self.m.restart())
        self.assertIs(self.m.state, Stage1State.S1_APPEAR)
        self.assertEqual(self.rec.last_prompt, S1_INTRO_01)
        self.assertFalse(self.m.hint_used)
        self.assertIsNone(self.m.ended_reason)

    def test_invalid_choices_are_ignored(self):
        to_invite(self.m)
        self.assertFalse(self.m.choose("continue"))
        self.m.choose("highfive")
        self.assertFalse(self.m.choose("hello"))
        self.assertFalse(self.m.choose("skip"))
        self.m.highfive_timeout()
        self.assertTrue(self.m.choose("skip"))
        self.assertFalse(self.m.choose("highfive"))
        self.m.transition_done()
        self.assertFalse(self.m.choose("hello"))

    def test_show_flags(self):
        to_invite(self.m)
        self.assertTrue(self.m.show_repeat_help())
        self.assertTrue(self.m.show_rest_stop())
        self.m.choose("highfive")
        self.assertTrue(self.m.show_repeat_help())
        self.assertTrue(self.m.show_rest_stop())
        self.m.choose("rest")
        self.assertFalse(self.m.show_repeat_help())
        self.assertFalse(self.m.show_rest_stop())
        self.m.resume()  # 回到 INVITE
        self.assertTrue(self.m.show_repeat_help())
        self.m.choose("skip")  # TRANSITION
        self.assertFalse(self.m.show_repeat_help())
        self.assertTrue(self.m.show_rest_stop())

    def test_stage_id(self):
        self.assertEqual(self.m.stage_id, "S1")
        to_invite(self.m)
        self.m.choose("skip")
        self.m.transition_done()
        self.assertEqual(self.m.stage_id, "S2_STUB")
        self.m.stop()
        self.assertEqual(self.m.stage_id, "S1")

    def test_choices_visible_all_states(self):
        to_invite(self.m)
        self.assertEqual(self.m.choices_visible(), ("hello", "highfive", "skip", "rest"))
        self.m.choose("highfive")
        self.assertEqual(self.m.choices_visible(), ())
        self.m.highfive_timeout()  # 回退提示期间图卡保持可见
        self.assertEqual(self.m.choices_visible(), ("hello", "highfive", "skip", "rest"))
        self.m.choose("rest")
        self.assertEqual(self.m.choices_visible(), ("continue", "end"))
        self.m.resume()  # 回到 INVITE
        self.assertEqual(self.m.choices_visible(), ("hello", "highfive", "skip", "rest"))
        self.m.choose("skip")  # TRANSITION
        self.assertEqual(self.m.choices_visible(), ())
        self.m.stop()
        self.assertEqual(self.m.choices_visible(), ())


if __name__ == "__main__":
    unittest.main()

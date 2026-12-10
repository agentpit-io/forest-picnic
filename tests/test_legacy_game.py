from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from event_log import EventLog
from game import GameStateMachine, State
from hand_client import MockHand


class FakeBrain:
    def line(self, intent):
        return {"invite": "你好呀", "hello": "谢谢你",
                "look": "看我的手", "grasp": "让我看看",
                "rest": "休息一下", "hint": "点我或说话"}[intent]

    def source(self, intent):
        return "template"

    def grasp_line(self, label):
        return f"拿着{label}"


class StateMachineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logger = EventLog(Path(self.tmp.name) / "events.jsonl")
        self.hand = MockHand(self.logger)
        self.sm = GameStateMachine(self.hand, FakeBrain(), self.logger)

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_path(self):
        self.sm.start()
        self.assertEqual(self.sm.state, State.INVITE)
        self.assertEqual(self.hand.actions, ["greet"])
        self.sm.invite_done()
        self.assertEqual(self.sm.state, State.WAIT)

        self.sm.hello()
        self.assertEqual(self.sm.state, State.HELLO)
        self.assertIn("wave", self.hand.actions)
        self.sm.response_done()
        self.assertEqual(self.sm.state, State.WAIT)

        self.sm.look()
        self.assertEqual(self.sm.state, State.GRASP)
        self.sm.grasp_result("holding", "兔子", "我看到你拿着兔子")
        self.assertEqual(self.sm.state, State.LOOK)
        self.assertIn("wave", self.hand.actions)

    def test_grasp_uncertain_returns_to_wait(self):
        self.sm.start(); self.sm.invite_done()
        self.sm.look()
        self.sm.grasp_result("uncertain", "不确定", "没看清")
        self.assertEqual(self.sm.state, State.WAIT)
        self.assertEqual(self.sm.line, "没看清")

    def test_look_opens_palm_before_vision_result(self):
        self.sm.start(); self.sm.invite_done()
        self.sm.look()
        # 一按「看看」就先张开手，不等视觉
        self.assertIn("open_palm", self.hand.actions)

    def test_hand_failure_is_silent(self):
        """手部动作失败也不能阻断游戏，更不能出现报错文案。"""
        self.hand.action = lambda name: False
        self.sm.start()
        self.assertEqual(self.sm.state, State.INVITE)
        self.assertTrue(self.sm.line)
        self.sm.invite_done()
        self.assertEqual(self.sm.state, State.WAIT)
        self.sm.hello()
        self.assertEqual(self.sm.state, State.HELLO)

    def test_hand_exception_is_silent(self):
        def boom(name):
            raise RuntimeError("bridge down")

        self.hand.action = boom
        self.sm.start()
        self.assertEqual(self.sm.state, State.INVITE)
        self.assertTrue(self.sm.line)

    def test_speech_triggers_hello(self):
        self.sm.start(); self.sm.invite_done()
        self.assertEqual(self.sm.on_speech("你好呀"), "hello")
        self.assertEqual(self.sm.state, State.HELLO)
        self.assertIn("wave", self.hand.actions)

    def test_speech_triggers_look(self):
        self.sm.start(); self.sm.invite_done()
        self.assertEqual(self.sm.on_speech("我想看看"), "look")
        self.assertEqual(self.sm.state, State.GRASP)

    def test_speech_triggers_rest(self):
        self.sm.start(); self.sm.invite_done()
        self.assertEqual(self.sm.on_speech("我们休息吧"), "rest")
        self.assertEqual(self.sm.state, State.REST)

    def test_unknown_speech_does_nothing(self):
        self.sm.start(); self.sm.invite_done()
        before = self.sm.state
        self.assertIsNone(self.sm.on_speech("今天天气不错"))
        self.assertEqual(self.sm.state, before)

    def test_hint_only_once(self):
        calls = []

        class CountingBrain(FakeBrain):
            def line(self, intent):
                calls.append(intent)
                return super().line(intent)

        self.sm.brain = CountingBrain()
        self.sm.start(); self.sm.invite_done()
        self.sm.hint()
        self.sm.hint()
        self.assertEqual(calls.count("hint"), 1)
        self.assertEqual(self.sm.line, "点我或说话")

    def test_vision_disabled_look_opens_palm(self):
        self.sm.vision_enabled = False
        self.sm.start(); self.sm.invite_done()
        self.sm.look()
        self.assertEqual(self.sm.state, State.LOOK)
        self.assertIn("open_palm", self.hand.actions)

    def test_soft_wait_hides_hello(self):
        self.sm.start(); self.sm.invite_done()
        self.sm.soft_timeout()
        self.assertEqual(self.sm.state, State.SOFT_WAIT)
        self.assertFalse(self.sm.show_hello_button())
        self.assertTrue(self.sm.show_look_button())
        self.sm.hello()  # 软等待时不允许“你好”
        self.assertEqual(self.sm.state, State.SOFT_WAIT)

    def test_rest_from_any_state(self):
        self.sm.start()
        self.sm.rest("child")
        self.assertEqual(self.sm.state, State.REST)
        self.assertIn("stop", self.hand.actions)

    def test_rest_has_priority_during_response(self):
        self.sm.start(); self.sm.invite_done(); self.sm.hello()
        self.sm.rest("adult")
        self.assertEqual(self.sm.state, State.REST)
        self.sm.response_done()  # 迟到回调不能覆盖 REST
        self.assertEqual(self.sm.state, State.REST)

    def test_replay_from_rest(self):
        self.sm.start(); self.sm.rest("child")
        self.sm.replay()
        self.assertEqual(self.sm.state, State.INVITE)


if __name__ == "__main__":
    unittest.main()

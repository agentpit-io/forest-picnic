"""击掌奖励：触觉与视觉双通道，任一成立都算完成。"""
from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: F401,E402
from core.config import DEFAULTS  # noqa: E402
from stages.highfive_reward import build_reward_highfive  # noqa: E402


class FakeState(SimpleNamespace):
    pass


class FakeRuntime:
    """只实现击掌用到的三个接口：enabled / set_stage / poll。"""

    def __init__(self, states=None):
        self.enabled = True
        self.stages = []
        self.states = list(states or [])
        self.state = FakeState(available=True, seen=False,
                               gesture="unknown", proximity="unknown")

    def set_stage(self, stage_id, active):
        self.stages.append((stage_id, bool(active)))

    def poll(self):
        if self.states:
            self.state = self.states.pop(0)
        return self.state

    def push(self, *, seen=True, gesture="unknown", proximity="unknown",
             available=True):
        self.states.append(FakeState(available=available, seen=seen,
                                     gesture=gesture, proximity=proximity))


def _state(**kwargs) -> FakeState:
    data = dict(available=True, seen=True, gesture="open_palm",
                proximity="normal")
    data.update(kwargs)
    return FakeState(**data)


class HighFiveVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmps = []
        self.rewards = []
        self.finished = []

    def tearDown(self):
        for reward in self.rewards:
            try:
                reward.shutdown()
            except Exception:
                pass
        for tmp in self.tmps:
            tmp.cleanup()
        self.app.processEvents()

    def _cfg(self) -> dict:
        tmp = tempfile.TemporaryDirectory()
        self.tmps.append(tmp)
        cfg = copy.deepcopy(DEFAULTS)
        cfg["voice"].update({"enabled": False, "mode": "silent"})
        cfg["voice_input"]["enabled"] = False
        cfg["camera"]["enabled"] = False
        cfg["ui"]["reduce_motion"] = True
        cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
        cfg["hand"]["enabled"] = True
        cfg["hand"]["url"] = "ws://127.0.0.1:9/hand"
        cfg["hand"]["timeout_s"] = 0.3
        cfg["reward_games"]["high_five"]["applause_ms"] = 60
        cfg["reward_games"]["high_five"]["applause_volume"] = 0.0
        return cfg

    def _build(self, runtime=None, check=None):
        reward = build_reward_highfive(
            config=self._cfg(), mock_hand=False, hand_enabled=True,
            check=check, hand_runtime_override=runtime,
            on_finished=self.finished.append)
        self.rewards.append(reward)
        return reward

    def _wait(self, predicate, timeout=4.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return bool(predicate())

    def _log_text(self, reward) -> str:
        path = Path(reward.events.path)
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def test_three_open_palm_frames_finish_by_vision(self):
        runtime = FakeRuntime()
        for _ in range(3):
            runtime.push(gesture="open_palm", proximity="normal")
        reward = self._build(
            runtime=runtime, check=lambda: (True, ["检测通过"]))
        reward.controller.start()
        self.assertTrue(self._wait(
            lambda: reward.window.invite_btn.isEnabled()))
        reward.window.invite_btn.click()
        self.app.processEvents()
        self.assertTrue(reward.controller._vision_active)
        self.assertIn(("REWARD_HIGHFIVE", True), runtime.stages)

        for _ in range(3):
            reward.controller._poll_vision()
        self.assertIn("团团看到你的小手", reward.window.status_label.text())
        self.assertTrue(self._wait(lambda: bool(self.finished), 3.0))
        self.assertEqual(self.finished[-1], "highfive")
        text = self._log_text(reward)
        self.assertIn("highfive_vision_detected", text)

    def test_single_frame_does_not_finish(self):
        runtime = FakeRuntime(states=[
            _state(gesture="open_palm"),
            _state(seen=False, gesture="unknown"),
            _state(gesture="open_palm"),
        ])
        reward = self._build(
            runtime=runtime, check=lambda: (True, ["检测通过"]))
        reward.controller.start()
        self.assertTrue(self._wait(
            lambda: reward.window.invite_btn.isEnabled()))
        reward.controller.invite()
        for _ in range(3):
            reward.controller._poll_vision()
        self.assertFalse(reward.controller._success_done)
        self.assertEqual(reward.controller._vision_hits, 1)
        self.assertNotIn("击掌成功", reward.window.status_label.text())

    def test_near_hand_counts_without_open_palm(self):
        runtime = FakeRuntime(states=[_state(gesture="unknown",
                                             proximity="very_near")
                                      for _ in range(3)])
        reward = self._build(
            runtime=runtime, check=lambda: (True, ["检测通过"]))
        reward.controller.start()
        self.assertTrue(self._wait(
            lambda: reward.window.invite_btn.isEnabled()))
        reward.controller.invite()
        for _ in range(3):
            reward.controller._poll_vision()
        self.assertTrue(reward.controller._success_done)

    def test_check_failure_with_camera_offers_vision_invite(self):
        runtime = FakeRuntime(states=[_state(gesture="open_palm")
                                      for _ in range(3)])
        reward = self._build(
            runtime=runtime,
            check=lambda: (False, ["手部传感器：没有回传数据"]))
        reward.controller.start()
        win = reward.window
        self.assertTrue(self._wait(
            lambda: "检测未通过" in win.status_label.text(), 4.0))
        self.assertTrue(win.invite_btn.isEnabled())
        self.assertIn("镜头", win.detail_label.text())
        self.assertIsNone(reward.controller.worker)

        win.invite_btn.click()
        self.app.processEvents()
        self.assertTrue(reward.controller._vision_active)
        self.assertIn("vision_only", self._log_text(reward))
        for _ in range(3):
            reward.controller._poll_vision()
        self.assertTrue(reward.controller._success_done)

    def test_check_failure_without_runtime_keeps_palm_only(self):
        reward = self._build(
            runtime=None, check=lambda: (False, ["检测失败"]))
        reward.controller.start()
        win = reward.window
        self.assertTrue(self._wait(
            lambda: "检测未通过" in win.status_label.text(), 4.0))
        self.assertFalse(win.invite_btn.isEnabled())
        self.assertFalse(win.palm_btn.isHidden())
        self.assertFalse(reward.controller._vision_only)

    def test_vision_frame_while_not_invited_is_ignored(self):
        runtime = FakeRuntime(states=[_state(gesture="open_palm")
                                      for _ in range(5)])
        reward = self._build(
            runtime=runtime, check=lambda: (True, ["检测通过"]))
        reward.controller.start()
        self.assertTrue(self._wait(
            lambda: reward.window.invite_btn.isEnabled()))
        for _ in range(5):
            reward.controller._poll_vision()
        self.assertFalse(reward.controller._success_done)


if __name__ == "__main__":
    unittest.main()

"""击掌奖励：检测通过才允许招手；触觉/超时/虚拟三条路径都不卡死。"""
from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: F401,E402
from core.config import DEFAULTS  # noqa: E402
from stages.highfive_reward import build_reward_highfive  # noqa: E402


class HighFiveRewardTest(unittest.TestCase):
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
        # 检测/驱动都指向一个没有服务监听的端口：绝不碰真机。
        cfg["hand"]["enabled"] = True
        cfg["hand"]["url"] = "ws://127.0.0.1:9/hand"
        cfg["hand"]["timeout_s"] = 0.3
        cfg["reward_games"]["high_five"]["applause_ms"] = 60
        cfg["reward_games"]["high_five"]["applause_volume"] = 0.0
        return cfg

    def _build(self, check=None, mock_hand=False, hand_enabled=True):
        reward = build_reward_highfive(
            config=self._cfg(), mock_hand=mock_hand,
            hand_enabled=hand_enabled, check=check,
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

    def test_mock_hand_uses_virtual_palm_and_finishes(self):
        reward = self._build(mock_hand=True)
        reward.controller.start()
        win = reward.window
        self.assertTrue(reward.controller.virtual_mode)
        self.assertIn("图片", win.status_label.text())
        self.assertTrue(win.invite_btn.isEnabled())
        self.assertFalse(win.palm_btn.isHidden())

        win.palm_btn.click()
        self.app.processEvents()
        self.assertIn("击掌成功", win.status_label.text())
        self.assertTrue(self._wait(lambda: bool(self.finished), 3.0))
        self.assertEqual(self.finished[-1], "highfive")

    def test_check_pass_enables_invite_and_builds_hand(self):
        reward = self._build(check=lambda: (True, ["结论：灵巧手检测通过"]))
        reward.controller.start()
        win = reward.window
        self.assertTrue(self._wait(lambda: win.invite_btn.isEnabled(), 4.0))
        self.assertIsNotNone(reward.controller.worker)
        self.assertIsNotNone(reward.controller.hand)
        self.assertFalse(reward.controller.virtual_mode)

    def test_check_failure_shows_unplug_hint_and_palm_fallback(self):
        lines = ["手部传感器：异常", "请把灵巧手的电源拔掉，等 5 秒再插上，"
                 "然后点【重新测试】"]
        reward = self._build(check=lambda: (False, lines))
        reward.controller.start()
        win = reward.window
        self.assertTrue(self._wait(
            lambda: "检测未通过" in win.status_label.text(), 4.0))
        self.assertIn("拔掉", win.detail_label.text())
        self.assertFalse(win.palm_btn.isHidden())
        self.assertTrue(win.retest_btn.isEnabled())
        self.assertFalse(win.invite_btn.isEnabled())
        self.assertIsNone(reward.controller.worker)

    def test_timeout_copy_is_kind_and_offers_palm(self):
        reward = self._build(mock_hand=True)
        reward.controller.start()
        win = reward.window
        reward.controller.invited = True
        reward.controller._on_invite_timeout()
        self.assertIn("没关系，我们也可以点图片", win.status_label.text())
        self.assertFalse(win.palm_btn.isHidden())
        self.assertTrue(win.invite_btn.isEnabled())

    def test_touch_reports_fingers_then_finishes(self):
        reward = self._build(mock_hand=True)
        reward.controller.start()
        win = reward.window
        reward.controller.invited = True
        reward.controller._on_touch(
            {"fingers": 3, "peak": 88, "duration_ms": 420})
        self.assertIn("击掌成功", win.status_label.text())
        self.assertIn("3 根手指", win.status_label.text())
        self.assertTrue(self._wait(lambda: bool(self.finished), 3.0))
        self.assertEqual(self.finished[-1], "highfive")

    def test_shutdown_is_idempotent(self):
        reward = self._build(mock_hand=True)
        reward.controller.start()
        reward.shutdown()
        reward.shutdown()
        self.assertTrue(reward.controller.finished)


if __name__ == "__main__":
    unittest.main()

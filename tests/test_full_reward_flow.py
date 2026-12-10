"""六阶段集成：过关后进入 G01，结束/跳过/关闭后回到总目录或下一关。"""
from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: F401
from app_full import build_full_game  # noqa: E402
from core.config import DEFAULTS  # noqa: E402


class FakeWindow:
    def __init__(self):
        self.visible = False
        self.closed = False
        self.fullscreen = False

    def show(self):
        self.visible = True

    def showFullScreen(self):
        self.visible = True
        self.fullscreen = True

    def setMaximumWidth(self, _value):
        pass

    def close(self):
        self.closed = True
        self.visible = False


class FakeController:
    def __init__(self, on_finished):
        self.on_finished = on_finished
        self.started = False
        self.finished = []
        self.rested = 0

    def start(self):
        self.started = True

    def finish(self, reason="complete"):
        self.finished.append(reason)
        if self.on_finished is not None:
            self.on_finished(reason)

    def rest(self):
        self.rested += 1
        return True


class FakeReward:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.window = FakeWindow()
        self.controller = FakeController(kwargs.get("on_finished"))
        self.shutdowns = 0

    def shutdown(self):
        self.shutdowns += 1


class FakeFactory:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("reward build failed")
        return FakeReward(**kwargs)


class FullRewardFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmps = []
        self.games = []

    def tearDown(self):
        for game in self.games:
            try:
                game.shutdown()
            except Exception:
                pass
        for tmp in self.tmps:
            tmp.cleanup()
        self.app.processEvents()

    def _cfg(self, reward_enabled: bool) -> dict:
        tmp = tempfile.TemporaryDirectory()
        self.tmps.append(tmp)
        cfg = copy.deepcopy(DEFAULTS)
        cfg["voice"].update({"enabled": False, "mode": "silent"})
        cfg["voice_input"]["enabled"] = False
        cfg["hand"]["enabled"] = False
        cfg["camera"]["enabled"] = False
        cfg["stage2"]["vision"]["enabled"] = False
        for key in ("stage3", "stage4", "stage5", "stage6"):
            cfg[key].setdefault("vision_actions", {})["enabled"] = False
        cfg["ui"]["reduce_motion"] = True
        cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
        cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
        cfg["reward_games"] = {"g01": {
            "enabled": bool(reward_enabled),
            "rounds": 1, "countdown_s": 0, "capture_window_s": 5,
            "intro_ms": 40, "demo_ms": 40, "ready_ms": 30,
            "result_hold_ms": 100, "end_hold_ms": 100,
            "stability_frames": 3, "dwell_ms": 50, "cooldown_ms": 50,
        }}
        return cfg

    def _game(self, reward_enabled: bool, menu_mode: bool = False,
              factory=None, start_stage: int = 1):
        game = build_full_game(config=self._cfg(reward_enabled),
                               start_stage=start_stage,
                               menu_mode=menu_mode)
        if factory is not None:
            game.reward_factory = factory
        self.games.append(game)
        self.app.processEvents()
        return game

    def _wait(self, predicate, timeout=4.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return bool(predicate())

    def test_real_reward_builder_end_to_end(self):
        """不走假工厂：真实 G01 窗口结束回原流程。"""
        game = self._game(True)
        game._advance()
        self.app.processEvents()
        self.assertIsNotNone(game.reward_ctx)
        ctx = game.reward_ctx
        ctx.controller.on_action("start")
        self.assertTrue(self._wait(
            lambda: ctx.controller.game.phase == "CAPTURE", 4.0))
        ctx.window.gesture_buttons["ROCK"].click()
        self.assertTrue(self._wait(
            lambda: ctx.controller.game.phase == "END", 3.0))
        self.assertTrue(self._wait(lambda: game.plan.stage_no == 2, 4.0))
        self.assertIsNone(game.reward_ctx)
        self.assertIsNotNone(game.current_ctx)

    def test_advance_opens_reward_then_continues_next_stage(self):
        factory = FakeFactory()
        game = self._game(True, factory=factory)
        game._advance()
        self.app.processEvents()
        self.assertIsNotNone(game.reward_ctx)
        self.assertTrue(game.reward_ctx.controller.started)
        self.assertTrue(game.reward_ctx.window.visible)
        # 奖励期间阶段索引不前进、旧阶段窗口已拆除。
        self.assertEqual(game.plan.stage_no, 1)
        self.assertIsNone(game.current_ctx)
        self.assertIn(1, game.reward_played)

        game._on_reward_finished("complete")
        self.app.processEvents()
        self.assertIsNone(game.reward_ctx)
        self.assertEqual(game.plan.stage_no, 2)
        self.assertIsNotNone(game.current_ctx)
        self.assertEqual(game.reward_ctx, None)

    def test_reward_disabled_keeps_old_advance_behavior(self):
        factory = FakeFactory()
        game = self._game(False, factory=factory)
        game._advance()
        self.app.processEvents()
        self.assertIsNone(game.reward_ctx)
        self.assertEqual(factory.calls, [])
        self.assertEqual(game.plan.stage_no, 2)
        self.assertIsNotNone(game.current_ctx)

    def test_reward_factory_failure_falls_back_to_next_stage(self):
        factory = FakeFactory(fail=True)
        game = self._game(True, factory=factory)
        game._advance()
        self.app.processEvents()
        self.assertIsNone(game.reward_ctx)
        self.assertEqual(game.plan.stage_no, 2)
        self.assertIsNotNone(game.current_ctx)
        self.assertEqual(len(factory.calls), 1)

    def test_menu_mode_shows_reward_button_then_returns_to_directory(self):
        """总目录模式：过关先回目录，点「奖励随机游戏」才进入奖励。"""
        factory = FakeFactory()
        game = self._game(True, menu_mode=True, factory=factory)
        game._on_stage_selected(2)
        self.app.processEvents()
        game._advance()
        self.app.processEvents()

        # 不自动开奖励，先回目录并显示奖励按钮。
        self.assertIsNone(game.reward_ctx)
        self.assertEqual(factory.calls, [])
        self.assertEqual(game.completed_stages, {2})
        self.assertTrue(game.in_directory)
        self.assertTrue(game.directory.isVisible())
        self.assertIn("第 2 关完成", game.directory.banner_label.text())
        self.assertEqual(game.directory._next_stage, 3)
        self.assertTrue(game.directory.reward_btn.isVisible())

        # 点奖励按钮：打开随机奖励，目录暂时隐藏。
        game.directory.reward_btn.click()
        self.app.processEvents()
        self.assertIsNotNone(game.reward_ctx)
        self.assertEqual(len(factory.calls), 1)
        self.assertFalse(game.directory.isVisible())

        # 奖励结束：回同一个完成态目录，不再重复推进关卡。
        game._on_reward_finished("complete")
        self.app.processEvents()
        self.assertIsNone(game.reward_ctx)
        self.assertEqual(game.plan.stage_no, 3)
        self.assertTrue(game.in_directory)
        self.assertTrue(game.directory.isVisible())
        self.assertIn("第 2 关完成", game.directory.banner_label.text())
        self.assertTrue(game.directory.reward_btn.isVisible())

    def test_menu_mode_hides_reward_button_when_disabled(self):
        game = self._game(False, menu_mode=True)
        game._on_stage_selected(1)
        self.app.processEvents()
        game._advance()
        self.app.processEvents()
        self.assertTrue(game.directory.isVisible())
        self.assertFalse(game.directory.reward_btn.isVisible())

    def test_skip_during_reward_returns_to_flow(self):
        factory = FakeFactory()
        game = self._game(True, factory=factory)
        game._advance()
        self.app.processEvents()
        self.assertTrue(game.skip("child_skip"))
        self.app.processEvents()
        self.assertEqual(game.reward_ctx, None)
        self.assertEqual(game.plan.stage_no, 2)
        self.assertIsNotNone(game.current_ctx)
        self.assertEqual(game.reward_ctx, None)

    def test_stop_during_reward_ends_session(self):
        factory = FakeFactory()
        game = self._game(True, factory=factory)
        game._advance()
        self.app.processEvents()
        reward = game.reward_ctx
        self.assertTrue(game.stop("adult_stop"))
        self.app.processEvents()
        self.assertTrue(game.finished)
        self.assertIsNone(game.reward_ctx)
        self.assertTrue(reward.window.closed)
        self.assertGreaterEqual(reward.shutdowns, 1)
        self.assertIn("stop", reward.controller.finished)

    def test_pause_and_close_during_reward(self):
        factory = FakeFactory()
        game = self._game(True, factory=factory)
        game._advance()
        self.app.processEvents()
        self.assertTrue(game.pause())
        self.assertEqual(game.reward_ctx.controller.rested, 1)
        game._on_reward_finished("closed")
        self.app.processEvents()
        self.assertEqual(game.plan.stage_no, 2)

    def test_reward_triggers_once_per_stage(self):
        factory = FakeFactory()
        game = self._game(True, factory=factory)
        game._advance()
        self.app.processEvents()
        self.assertEqual(len(factory.calls), 1)
        game._on_reward_finished("complete")
        self.app.processEvents()
        # 重复回调不会再次推进/重复触发
        game._on_reward_finished("complete")
        self.assertEqual(game.plan.stage_no, 2)
        self.assertEqual(len(factory.calls), 1)
        # 下一关完成后会再次进入 G01
        game._advance()
        self.app.processEvents()
        self.assertEqual(len(factory.calls), 2)
        self.assertEqual(game.plan.stage_no, 2)

    def test_second_stage_completion_finishes_at_six(self):
        factory = FakeFactory()
        game = self._game(True, factory=factory, start_stage=6)
        game._advance()
        self.app.processEvents()
        self.assertIsNotNone(game.reward_ctx)
        game._on_reward_finished("complete")
        self.app.processEvents()
        self.assertTrue(game.finished)
        self.assertEqual(game.end_reason, "complete")


if __name__ == "__main__":
    unittest.main()

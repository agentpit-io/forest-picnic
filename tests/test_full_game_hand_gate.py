"""六阶段灵巧手闸门：每关开始先检测；不通过不拆窗口、不开新关。"""
from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: F401,E402
import app_full  # noqa: E402
from app_full import build_full_game  # noqa: E402
from core.config import DEFAULTS  # noqa: E402


class Recorder:
    def __init__(self, result=True):
        self.result = bool(result)
        self.calls = []

    def __call__(self, stage_no):
        self.calls.append(int(stage_no))
        return self.result


class FakeWindow:
    def __init__(self):
        self.visible = False
        self.closed = False

    def show(self):
        self.visible = True

    def showFullScreen(self):
        self.visible = True

    def setMaximumWidth(self, _value):
        pass

    def close(self):
        self.closed = True
        self.visible = False


class FakeReward:
    def __init__(self, game_id, **kwargs):
        self.game_id = game_id
        self.kwargs = kwargs
        self.window = FakeWindow()
        self.controller = self

    def start(self):
        pass

    def finish(self, reason="complete"):
        callback = self.kwargs.get("on_finished")
        if callback is not None:
            callback(reason)

    def rest(self):
        return True

    def shutdown(self):
        pass


class FakeFactory:
    def __init__(self, game_id):
        self.game_id = game_id
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return FakeReward(self.game_id, **kwargs)


class FullGameHandGateTest(unittest.TestCase):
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

    def _cfg(self) -> dict:
        tmp = tempfile.TemporaryDirectory()
        self.tmps.append(tmp)
        cfg = copy.deepcopy(DEFAULTS)
        cfg["voice"].update({"enabled": False, "mode": "silent"})
        cfg["voice_input"]["enabled"] = False
        cfg["hand"]["enabled"] = False
        cfg["camera"]["enabled"] = False
        cfg["ui"]["reduce_motion"] = True
        cfg["stage2"]["vision"]["enabled"] = False
        for key in ("stage3", "stage4", "stage5", "stage6"):
            cfg[key].setdefault("vision_actions", {})["enabled"] = False
        cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
        cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
        cfg["reward_games"] = {
            "high_five": {"enabled": True},
            "web_rps": {"enabled": True},
            "g01": {"enabled": False},
        }
        return cfg

    def _game(self, checker, menu_mode=False, start_stage=1):
        game = build_full_game(config=self._cfg(), start_stage=start_stage,
                               menu_mode=menu_mode, hand_check=checker)
        self.games.append(game)
        self.app.processEvents()
        return game

    def test_start_gate_failure_does_not_enter_stage(self):
        rec = Recorder(False)
        game = self._game(rec)
        self.assertEqual(rec.calls, [1])
        self.assertIsNone(game.current_ctx)
        self.assertEqual(game.plan.stage_no, 1)
        self.assertNotIn(1, game.plan.visited)

    def test_menu_select_gate_failure_returns_to_directory(self):
        rec = Recorder(False)
        game = self._game(rec, menu_mode=True)
        self.assertIsNotNone(game.directory)
        game._on_stage_selected(2)
        self.app.processEvents()
        self.assertEqual(rec.calls, [2])
        self.assertIsNone(game.current_ctx)
        self.assertTrue(game.in_directory)
        self.assertTrue(game.directory.isVisible())
        self.assertEqual(game.plan.stage_no, 1)

    def test_menu_select_gate_pass_enters_stage_once(self):
        rec = Recorder(True)
        game = self._game(rec, menu_mode=True)
        game._on_stage_selected(2)
        self.app.processEvents()
        # 只在入口检测一次；replay 后的 _build_current 走 hand_checked 跳过重测。
        self.assertEqual(rec.calls, [2])
        self.assertIsNotNone(game.current_ctx)
        self.assertEqual(game.plan.stage_no, 2)
        self.assertIn(2, game.plan.visited)
        self.assertFalse(game.in_directory)

    def test_restart_gate_failure_keeps_current_window(self):
        rec = Recorder(True)
        game = self._game(rec)
        ctx = game.current_ctx
        self.assertIsNotNone(ctx)
        rec.result = False
        self.assertFalse(game.restart_stage())
        self.assertEqual(rec.calls, [1, 1])
        self.assertIs(game.current_ctx, ctx)
        self.assertEqual(game.plan.stage_no, 1)

    def test_replay_gate_failure_keeps_current_window(self):
        rec = Recorder(True)
        game = self._game(rec)
        ctx = game.current_ctx
        rec.result = False
        self.assertFalse(game.replay_stage(1))
        self.assertEqual(rec.calls, [1, 1])
        self.assertIs(game.current_ctx, ctx)

    def test_directory_reward_enters_high_five(self):
        """同时开着猜拳时，目录的「游戏奖励」也默认进击掌游戏。"""
        hf = FakeFactory("HIGH_FIVE")
        wr = FakeFactory("WEB_RPS")
        saved = (app_full.REWARD_GAMES["HIGH_FIVE"]["factory"],
                 app_full.REWARD_GAMES["WEB_RPS"]["factory"])
        app_full.REWARD_GAMES["HIGH_FIVE"]["factory"] = hf
        app_full.REWARD_GAMES["WEB_RPS"]["factory"] = wr
        try:
            game = self._game(Recorder(True), menu_mode=True)
            game._on_directory_reward()
            self.app.processEvents()
            self.assertEqual(len(hf.calls), 1)
            self.assertEqual(wr.calls, [])
            self.assertIsNotNone(game.reward_ctx)
            self.assertEqual(game.reward_ctx.game_id, "HIGH_FIVE")
            self.assertFalse(game.directory.isVisible())
            game._on_reward_finished("complete")
            self.app.processEvents()
            self.assertIsNone(game.reward_ctx)
        finally:
            (app_full.REWARD_GAMES["HIGH_FIVE"]["factory"],
             app_full.REWARD_GAMES["WEB_RPS"]["factory"]) = saved


    def test_directory_rps_button_enters_web_rps(self):
        """目录的「灵巧手猜拳」入口直连 WEB_RPS，不走击掌的默认选择。"""
        hf = FakeFactory("HIGH_FIVE")
        wr = FakeFactory("WEB_RPS")
        saved = (app_full.REWARD_GAMES["HIGH_FIVE"]["factory"],
                 app_full.REWARD_GAMES["WEB_RPS"]["factory"])
        app_full.REWARD_GAMES["HIGH_FIVE"]["factory"] = hf
        app_full.REWARD_GAMES["WEB_RPS"]["factory"] = wr
        try:
            game = self._game(Recorder(True), menu_mode=True)
            game._on_directory_rps()
            self.app.processEvents()
            self.assertEqual(len(wr.calls), 1)
            self.assertEqual(hf.calls, [])
            self.assertEqual(game.reward_ctx.game_id, "WEB_RPS")
            self.assertFalse(game.directory.isVisible())
            game._on_reward_finished("complete")
            self.app.processEvents()
            self.assertIsNone(game.reward_ctx)
        finally:
            (app_full.REWARD_GAMES["HIGH_FIVE"]["factory"],
             app_full.REWARD_GAMES["WEB_RPS"]["factory"]) = saved

    def test_unfinished_stage_still_offers_reward_entries(self):
        """没通关就手动回目录，两个奖励入口也要在。"""
        game = self._game(Recorder(True), menu_mode=True)
        game._on_stage_selected(2)
        self.app.processEvents()
        self.assertIn(2, game.plan.visited)
        self.assertTrue(game.open_directory())
        self.app.processEvents()
        self.assertTrue(game.directory.reward_btn.isVisible())
        self.assertTrue(game.directory.rps_btn.isVisible())
        self.assertIn("第 2 关先到这里",
                      game.directory.banner_label.text())


if __name__ == "__main__":
    unittest.main()

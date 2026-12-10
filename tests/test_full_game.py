from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: F401
from app_full import build_full_game  # noqa: E402
from core.config import DEFAULTS  # noqa: E402
from core.full_game import (  # noqa: E402
    FullGamePlan, harvest_stage, summary_lines,
)
from core.session import Session  # noqa: E402


class FullGamePlanTest(unittest.TestCase):
    def test_stage_order_and_advance(self):
        plan = FullGamePlan()
        self.assertEqual(plan.stage_no, 1)
        self.assertEqual([plan.advance() for _ in range(5)], [2, 3, 4, 5, 6])
        self.assertIsNone(plan.advance())
        self.assertTrue(plan.ended)

    def test_complete_states(self):
        plan = FullGamePlan()
        self.assertTrue(plan.is_complete("S2_STUB"))
        self.assertFalse(plan.is_complete("S1_INVITE"))
        plan.replay(5)
        self.assertTrue(plan.is_complete("S5_NEXT"))

    def test_skip_records_stage(self):
        session = Session.new("s1")
        plan = FullGamePlan()
        self.assertEqual(plan.skip(session), 2)
        self.assertEqual(session.game_summary()["skipped"][0]["stage_id"], "S1")

    def test_harvest_stage_story_state(self):
        session = Session.new("s2")
        harvest_stage(session, 2, SimpleNamespace(items=["apple", "玩具车"]))
        harvest_stage(session, 3, SimpleNamespace(found_items=["cloth", "leaf"],
                                                 target="cloth"))
        harvest_stage(session, 4, SimpleNamespace(placed=[
            {"item": "blanket", "source": "child"},
            {"item": "basket", "source": "vision_high"}]))
        harvest_stage(session, 5, SimpleNamespace(mood="m_continue",
                                                 mood_detail=""))
        harvest_stage(session, 6, SimpleNamespace(extension="home"))
        summary = session.game_summary()
        self.assertEqual(summary["foods"], ["apple", "玩具车"])
        self.assertEqual(summary["found_items"], ["cloth", "leaf"])
        self.assertEqual(summary["layout_count"], 2)
        self.assertEqual(summary["mood"], "m_continue")
        self.assertEqual(summary["extension"]["key"], "home")
        self.assertTrue(any("篮子" in line for line in summary_lines(session)))


class FullGameIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_start_and_skip_through_all_six_stages(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg = copy.deepcopy(DEFAULTS)
            cfg["voice"].update({"enabled": False, "mode": "silent"})
            cfg["voice_input"]["enabled"] = False
            cfg["hand"]["enabled"] = False
            cfg["camera"]["enabled"] = False
            cfg["stage2"]["vision"]["enabled"] = False
            for key in ("stage3", "stage4", "stage5", "stage6"):
                cfg[key].setdefault("vision_actions", {})["enabled"] = False
            cfg["ui"]["reduce_motion"] = True
            cfg["logging"]["path"] = str(tmp / "events.jsonl")
            cfg["logging"]["progress_path"] = str(tmp / "progress.json")
            game = build_full_game(config=cfg, start_stage=1)
            try:
                self.assertEqual(game.plan.stage_no, 1)
                for expected in (2, 3, 4, 5, 6):
                    self.assertTrue(game.skip("test_skip"))
                    self.assertFalse(game.finished)
                    self.assertEqual(game.plan.stage_no, expected)
                self.assertTrue(game.skip("test_skip"))
                self.assertTrue(game.finished)
                self.assertEqual(game.session.game_summary()["skipped"][0]["stage_id"],
                                 "S1")
                self.assertEqual(len(game.session.game_summary()["skipped"]), 6)
                self.assertTrue((tmp / "progress.json").exists())
            finally:
                game.shutdown()
                self.app.processEvents()


class MenuModeTest(unittest.TestCase):
    """总目录模式：先停在六关目录，选关进入，玩完回目录继续下一关。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _cfg(self, tmp: Path) -> dict:
        cfg = copy.deepcopy(DEFAULTS)
        cfg["voice"].update({"enabled": False, "mode": "silent"})
        cfg["voice_input"]["enabled"] = False
        cfg["hand"]["enabled"] = False
        cfg["camera"]["enabled"] = False
        cfg["stage2"]["vision"]["enabled"] = False
        for key in ("stage3", "stage4", "stage5", "stage6"):
            cfg[key].setdefault("vision_actions", {})["enabled"] = False
        cfg["ui"]["reduce_motion"] = True
        cfg["logging"]["path"] = str(tmp / "events.jsonl")
        cfg["logging"]["progress_path"] = str(tmp / "progress.json")
        return cfg

    def test_directory_select_and_return(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            game = build_full_game(config=self._cfg(tmp), menu_mode=True)
            try:
                self.assertIsNone(game.current_ctx)
                self.assertTrue(game.in_directory)
                self.assertIsNotNone(game.directory)
                self.assertEqual(game.plan.stage_no, 1)
                self.app.processEvents()

                # 选第 2 关
                game._on_stage_selected(2)
                self.app.processEvents()
                self.assertEqual(game.plan.stage_no, 2)
                self.assertIsNotNone(game.current_ctx)
                self.assertTrue(hasattr(game.current_ctx.window, "menu_btn"))
                self.assertFalse(game.directory.isVisible())

                # 点「目录」回到总目录
                game.open_directory()
                self.app.processEvents()
                self.assertIsNone(game.current_ctx)
                self.assertTrue(game.directory.isVisible())
                self.assertTrue(game.directory.banner_label.isVisible())

                # 过关后回到目录，有「继续下一关」
                game._on_stage_selected(2)
                self.app.processEvents()
                game._advance()  # 模拟第 2 关完成
                self.app.processEvents()
                self.assertEqual(game.completed_stages, {2})
                self.assertIn("第 2 关完成", game.directory.banner_label.text())
                self.assertEqual(game.directory._next_stage, 3)
                self.assertTrue(game.directory.next_btn.isVisible())

                game.directory._on_next_clicked()
                self.app.processEvents()
                self.assertEqual(game.plan.stage_no, 3)
                self.assertIsNotNone(game.current_ctx)
            finally:
                game.shutdown()
                self.app.processEvents()

    def test_restart_this_stage_and_back_to_planet(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            game = build_full_game(config=self._cfg(tmp), menu_mode=True)
            try:
                game._on_stage_selected(2)
                self.app.processEvents()
                window = game.current_ctx.window
                self.assertFalse(window.planet_btn.isHidden())
                self.assertEqual(window.planet_btn.text(), "回到星球")
                self.assertEqual(window.restart_btn.text(), "回到本关开始")

                old_ctx = game.current_ctx
                game.stop()
                self.assertTrue(game.finished)
                # 结束后点「回到本关开始」：只重开当前关，不能停在已结束状态。
                window.action_requested.emit("restart")
                self.app.processEvents()
                self.assertFalse(game.finished)
                self.assertFalse(game.plan.ended)
                self.assertEqual(game.plan.stage_no, 2)
                self.assertIsNot(game.current_ctx, old_ctx)
                self.assertIsNotNone(game.current_ctx)

                # 点「回到星球」回总目录。
                game.current_ctx.window.planet_btn.click()
                self.app.processEvents()
                self.assertTrue(game.in_directory)
                self.assertIsNone(game.current_ctx)
                self.assertTrue(game.directory.isVisible())
            finally:
                game.shutdown()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()

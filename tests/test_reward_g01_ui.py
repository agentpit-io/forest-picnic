"""G01 离屏 UI 冒烟：三张手势卡、一回合、休息/停止、截图与正常退出。"""
from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: E402
from core.config import DEFAULTS  # noqa: E402
from core.reward_game import PHASE_CAPTURE, PHASE_END, PHASE_RESULT  # noqa: E402
from fakes import FakeHand, FakeVoice  # noqa: E402
from services.rps_classifier import PAPER, ROCK, SCISSORS  # noqa: E402
from stages.reward_g01 import build_reward_g01  # noqa: E402


class RewardG01UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmps = []
        self.ctxs = []

    def tearDown(self):
        for ctx in self.ctxs:
            try:
                ctx.controller.shutdown()
                ctx.window.close()
            except Exception:
                pass
        for tmp in self.tmps:
            tmp.cleanup()
        self.app.processEvents()

    # ------------------------------------------------------------ 工具
    def _cfg(self, **g01) -> dict:
        tmp = tempfile.TemporaryDirectory()
        self.tmps.append(tmp)
        cfg = copy.deepcopy(DEFAULTS)
        cfg["voice"].update({"enabled": True, "mode": "silent"})
        cfg["voice_input"]["enabled"] = False
        cfg["hand"]["enabled"] = False
        cfg["camera"]["enabled"] = False
        cfg["hand_vision"]["enabled"] = False
        cfg["ui"]["reduce_motion"] = True
        cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
        cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
        base = {
            "enabled": True, "difficulty": "standard", "rounds": 1,
            "countdown_s": 0, "capture_window_s": 5,
            "intro_ms": 50, "demo_ms": 50, "ready_ms": 30,
            "result_hold_ms": 100, "end_hold_ms": 120,
            "stability_frames": 3, "dwell_ms": 50, "cooldown_ms": 50,
        }
        base.update(g01)
        cfg["reward_games"] = {"g01": base}
        return cfg

    def _ctx(self, hand=None, voice=None, on_finished=None, **g01):
        cfg = self._cfg(**g01)
        voice = voice or FakeVoice()
        hand = hand or FakeHand(enabled=False)
        ctx = build_reward_g01(config=cfg, voice_override=voice,
                               hand_override=hand,
                               hand_enabled=False,
                               hand_runtime_override=None,
                               on_finished=on_finished)
        ctx.window.show()
        self.app.processEvents()
        ctx.controller.start()
        self.ctxs.append(ctx)
        return ctx

    def _wait(self, predicate, timeout=4.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            QTest.qWait(15)
        return bool(predicate())

    def _to_capture(self, ctx):
        self.assertTrue(self._wait(
            lambda: ctx.controller.game.phase == PHASE_CAPTURE, 4.0))
        return ctx

    # ------------------------------------------------------------ 用例
    def test_touch_round_screenshot_and_finish(self):
        ctx = self._ctx(rounds=1)
        self.assertTrue(self._to_capture(ctx))
        window = ctx.window
        self.assertTrue(all(button.isEnabled()
                            for button in window.gesture_buttons.values()))
        self.assertEqual(len(window.gesture_buttons), 3)
        self.assertIn("按钮", window.input_hint_label.text())
        self.assertEqual(window.gesture_buttons[ROCK].minimumWidth(), 220)
        self.assertEqual(window.gesture_buttons[ROCK].minimumHeight(), 130)

        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        round_shot = logs / "g01_ui_round.png"
        QTest.qWait(80)
        window.repaint()
        self.assertTrue(window.screenshot(str(round_shot)))
        self.assertGreater(round_shot.stat().st_size, 1000)

        window.gesture_buttons[ROCK].click()
        self.assertTrue(self._wait(
            lambda: ctx.controller.game.phase == PHASE_RESULT, 2.0))
        outcome = ctx.controller.game.last_outcome
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.source, "touch")
        self.assertTrue(window.scene.child_gesture)
        self.assertTrue(window.scene.robot_gesture)
        self.assertIn(outcome.line, window.subtitle_label.text())
        result_shot = logs / "g01_ui_result.png"
        window.repaint()
        self.assertTrue(window.screenshot(str(result_shot)))

        self.assertTrue(self._wait(
            lambda: ctx.controller.game.phase == PHASE_END, 3.0))
        self.assertEqual(ctx.controller.game.star_count, 1)
        rows = ctx.events.tail(500)
        self.assertTrue(any(row.get("event_type") == "g01_end"
                            for row in rows))
        self.assertTrue(any(row.get("event_type") == "g01_child_choice"
                            and row.get("source") == "touch" for row in rows))

    def test_rest_pauses_timers_and_mutes_then_resumes(self):
        voice = FakeVoice()
        ctx = self._ctx(voice=voice, rounds=2)
        self._to_capture(ctx)
        self.assertTrue(ctx.controller.rest())
        self.assertTrue(ctx.controller.paused)
        self.assertTrue(ctx.controller.muted)
        self.assertIn("rest", voice.stops)
        self.assertTrue(ctx.window.resume_btn.isVisible())
        self.assertFalse(any(button.isEnabled()
                             for button in ctx.window.gesture_buttons.values()))
        self.assertTrue(ctx.controller.resume())
        self.assertFalse(ctx.controller.paused)
        self.assertFalse(ctx.controller.muted)
        self.assertTrue(all(button.isEnabled()
                            for button in ctx.window.gesture_buttons.values()))

    def test_stop_mutes_and_sends_h08(self):
        hand = FakeHand()
        ctx = self._ctx(hand=hand, rounds=2)
        self._to_capture(ctx)
        ctx.controller.on_action("stop")
        self.assertTrue(ctx.controller.finished)
        self.assertEqual(ctx.controller.finish_reason, "stop")
        self.assertIn("H08", hand.actions())
        self.assertTrue(self._wait(
            lambda: any(row.get("event_type") == "g01_end"
                        and row.get("reason") == "stop"
                        for row in ctx.events.tail(500)), 2.0))

    def test_window_close_notifies_finished(self):
        finished = []
        ctx = self._ctx(rounds=2, end_hold_ms=60,
                        on_finished=finished.append)
        self._to_capture(ctx)
        ctx.window.close()
        self.assertTrue(self._wait(lambda: bool(finished), 3.0))
        self.assertEqual(finished[0], "closed")
        self.assertTrue(ctx.controller.finished)

    def test_three_gesture_buttons_cover_rps(self):
        ctx = self._ctx(rounds=1)
        self._to_capture(ctx)
        self.assertEqual(set(ctx.window.gesture_buttons),
                         {ROCK, SCISSORS, PAPER})
        ctx.window.gesture_buttons[PAPER].click()
        self.assertTrue(self._wait(
            lambda: ctx.controller.game.phase == PHASE_RESULT, 2.0))
        self.assertEqual(ctx.controller.game.last_outcome.child, PAPER)


    def test_rules_camera_preview_and_planet_button(self):
        finished = []
        ctx = self._ctx(on_finished=finished.append)
        window = ctx.window
        self.assertIn("石头赢剪刀", window.rules_label.text())
        self.assertTrue(hasattr(window, "camera_host"))

        window.set_camera_preview_provider(
            lambda: {"jpeg": None, "roi": [], "available": False,
                     "reason": "runtime_off"})
        self.app.processEvents()
        self.assertTrue(window.camera_host.preview.isVisible())
        self.assertFalse(window.camera_host.preview.has_frame)

        # 结束时出现「回到星球」，触发后立即回调 planet，不等结束停留。
        window.show_end()
        self.app.processEvents()
        self.assertTrue(window.planet_btn.isVisible())
        ctx.controller.on_action("planet")
        self.app.processEvents()
        self.assertEqual(finished[-1], "planet")


if __name__ == "__main__":
    unittest.main()

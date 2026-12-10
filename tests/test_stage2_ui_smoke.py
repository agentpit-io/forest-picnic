from __future__ import annotations

import copy
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from helpers import ROOT  # noqa: E402
from app_stage2 import build_stage2  # noqa: E402
from core.config import DEFAULTS  # noqa: E402
from core.prompts import FORBIDDEN_DISPLAY_WORDS  # noqa: E402
from core.prompts_stage2 import (  # noqa: E402
    HIGH_PRIORITY_STAGE2,
    VOCABULARY_STAGE2,
)
from core.state_machine_stage2 import Stage2State  # noqa: E402
from fakes import FakeASR  # noqa: E402
from services.asr import ASRResult  # noqa: E402
from services.vision_stage2 import VisionResult  # noqa: E402


class Stage2UiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ctxs = []
        self.tmps = []

    def tearDown(self):
        for ctx in self.ctxs:
            try:
                ctx.window.close()
                ctx.shutdown()
            except Exception:
                pass
        for tmp in self.tmps:
            tmp.cleanup()

    # ------------------------------------------------------------ 工具
    def _ctx(self, hand_enabled: bool = True, asr_available: bool = False,
             asr_result=None):
        tmp = tempfile.TemporaryDirectory()
        self.tmps.append(tmp)
        cfg = copy.deepcopy(DEFAULTS)
        cfg["stage2"].update({
            "transition_ms": 250,
            "asr_retry_ms": 250,
            "hand_cue_ms": 20,
        })
        cfg["stage2"]["vision"]["enabled"] = False
        cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
        cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
        cfg["voice"].update({"enabled": True, "mode": "silent"})
        cfg["hand"]["enabled"] = bool(hand_enabled)
        cfg["ui"]["reduce_motion"] = True
        asr = FakeASR(available=asr_available,
                      vocabulary=VOCABULARY_STAGE2,
                      high_priority=HIGH_PRIORITY_STAGE2)
        asr.result = asr_result
        ctx = build_stage2(config=cfg, mock_hand=hand_enabled,
                           hand_enabled=hand_enabled, asr_override=asr)
        ctx.window.show()
        self.app.processEvents()
        ctx.controller.start()
        self.ctxs.append(ctx)
        return ctx

    def _wait(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            QTest.qWait(20)
        return predicate()

    def _to_basket(self, ctx):
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_BASKET, 3.0))
        return ctx

    def _add_via_vision(self, ctx, label: str = "小汽车"):
        """模拟孩子把实物放进篮子后被识别，走确认卡再进篮子。"""
        ctx.controller.on_vision_result(VisionResult(label, 0.92, "high"))
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_CONFIRM, 1.0))
        self._card(ctx.window, "yes").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_AFTER_ADD, 1.0))

    @staticmethod
    def _card(window, choice_id):
        return window.choice_panel._cards[choice_id]

    def _screenshot(self, ctx, name: str):
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        target = logs / f"stage2_{name}.png"
        QTest.qWait(150)
        ctx.window.repaint()
        self.assertTrue(ctx.window.screenshot(str(target)))
        self.assertGreater(target.stat().st_size, 1000)
        return target

    def _texts(self, window):
        texts = [label.text() for label in window.findChildren(QLabel)]
        texts += [button.text() for button in window.findChildren(QPushButton)]
        return [text for text in texts if text]

    def _visible_cards(self, window):
        return [choice_id for choice_id, card in window.choice_panel._cards.items()
                if not card.isHidden()]

    # ------------------------------------------------------------ 用例
    def test_startup_three_cards_and_comm_bar(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        self.assertEqual(window.title_label.text(), "野餐篮放什么？")
        self.assertEqual(window.subtitle_label.text(), "把玩具放进篮子")
        self.assertEqual(self._visible_cards(window), ["ready", "none"])
        for choice_id in ("ready", "none"):
            card = self._card(window, choice_id)
            self.assertGreaterEqual(card.minimumWidth(), 220, choice_id)
            self.assertGreaterEqual(card.minimumHeight(), 130, choice_id)
            self.assertIn("font-size:32px", card.styleSheet(), choice_id)
        for button in (window.help_btn, window.no_btn,
                       window.rest_btn, window.stop_btn):
            self.assertFalse(button.isHidden())
        self.assertEqual(window.help_btn.text(), "帮助")
        self.assertEqual(window.no_btn.text(), "不要")
        self.assertEqual(window.rest_btn.text(), "休息")
        self.assertEqual(window.stop_btn.text(), "停止")
        self.assertIn("S2_BASKET", window.status_label.text())
        self._screenshot(ctx, "basket")

    def test_toy_added_then_enough_transitions(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        self._add_via_vision(ctx, "小汽车")
        self.assertEqual(ctx.controller.machine.items, ["小汽车"])
        self.assertEqual(tuple(window.scene.items), ("小汽车",))
        self.assertEqual(window.subtitle_label.text(), "小汽车放进篮子啦")
        self.assertEqual(self._visible_cards(window), ["continue", "enough", "change"])
        self._screenshot(ctx, "added")
        self._card(window, "enough").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_TRANSITION, 1.0))
        self.assertEqual(window.subtitle_label.text(), "去找找还需要什么")
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_NEXT, 2.0))
        self.assertEqual(window.subtitle_label.text(), "下一站：一起探索")
        self.assertEqual(self._visible_cards(window), ["end"])
        self._card(window, "end").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_END, 1.0))
        self.assertFalse(window.restart_btn.isHidden())

    def test_none_keeps_basket_empty(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        self._card(window, "none").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_NONE, 1.0))
        self.assertEqual(ctx.controller.machine.items, [])
        self.assertEqual(tuple(window.scene.items), ())
        self.assertEqual(window.subtitle_label.text(), "先不放")
        self.assertEqual(self._visible_cards(window), ["continue", "enough", "skip"])
        self._card(window, "enough").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_TRANSITION, 1.0))

    def test_no_removes_candidate_without_questioning(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        self._add_via_vision(ctx, "小汽车")
        window.no_btn.click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_BASKET, 1.0))
        self.assertEqual(ctx.controller.machine.items, [])
        self.assertEqual(tuple(window.scene.items), ())
        self.assertEqual(window.subtitle_label.text(), "不要也可以")

    def test_help_opens_simplified_cards_and_h05(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        window.help_btn.click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_HELP, 1.0))
        self.assertEqual(window.subtitle_label.text(), "一起看看")
        self.assertEqual(self._visible_cards(window), ["ready", "none", "continue"])
        self.assertTrue(self._card(window, "ready").emphasized)
        self.assertGreaterEqual(self._card(window, "ready").minimumWidth(), 300)
        self.assertTrue(self._wait(
            lambda: "open_palm" in ctx.controller.hand._hand.actions, 1.5))
        self._screenshot(ctx, "help")
        self._add_via_vision(ctx, "积木")
        self.assertEqual(ctx.controller.machine.items, ["积木"])

    def test_rest_and_continue_keeps_basket_then_stop(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        self._add_via_vision(ctx, "小汽车")
        window.rest_btn.click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_PAUSE, 1.0))
        self.assertEqual(window.subtitle_label.text(), "休息中")
        self.assertTrue(window.help_btn.isHidden())
        self.assertEqual(self._visible_cards(window), ["continue", "end"])
        self._screenshot(ctx, "rest")
        self._card(window, "continue").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_BASKET, 1.0))
        self.assertEqual(ctx.controller.machine.items, ["小汽车"])
        window.stop_btn.click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_END, 1.0))
        self.assertEqual(window.subtitle_label.text(), "今天先结束")
        self.assertTrue(any(row.get("event_type") == "progress_saved"
                            and row.get("ended") is True
                            for row in ctx.events.tail(2000)))

    def test_push_to_talk_confirmation_cards(self):
        asr_result = ASRResult("苹果", 0.95)
        ctx = self._to_basket(self._ctx(asr_available=True, asr_result=asr_result))
        window = ctx.window
        self.assertTrue(window.mic_btn.isEnabled())
        window.mic_btn.pressed.emit()
        self.assertIn("我在听", window.listening_label.text())
        window.mic_btn.released.emit()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_CONFIRM, 2.0))
        self.assertEqual(window.subtitle_label.text(), "你放了苹果。对吗？")
        self.assertEqual(self._visible_cards(window), ["yes", "change"])
        self.assertEqual(ctx.controller.machine.items, [])
        self._card(window, "yes").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_AFTER_ADD, 1.0))
        self.assertEqual(ctx.controller.machine.items, ["apple"])

    def test_low_confidence_falls_back_to_cards(self):
        asr_result = ASRResult("苹果", 0.25)
        ctx = self._to_basket(self._ctx(asr_available=True, asr_result=asr_result))
        window = ctx.window
        window.mic_btn.pressed.emit()
        window.mic_btn.released.emit()
        self.assertTrue(self._wait(
            lambda: window.subtitle_label.text() == "没听清，可以点图片", 2.0))
        self.assertIs(ctx.controller.machine.state, Stage2State.S2_BASKET)
        self.assertEqual(self._visible_cards(window), ["ready", "none"])

    def test_hand_disabled_still_playable(self):
        ctx = self._to_basket(self._ctx(hand_enabled=False))
        window = ctx.window
        window.help_btn.click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage2State.S2_HELP, 1.0))
        self._add_via_vision(ctx, "积木")
        self.assertEqual(ctx.controller.machine.items, ["积木"])

    def test_no_failure_words_in_ui(self):
        ctx = self._to_basket(self._ctx())
        window = ctx.window
        for text in self._texts(window):
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, text)
        window.rest_btn.click()
        for text in self._texts(window):
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()

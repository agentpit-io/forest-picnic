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
from app import build_stage1  # noqa: E402
from core.config import DEFAULTS  # noqa: E402
from core.prompts import FORBIDDEN_DISPLAY_WORDS  # noqa: E402
from core.state_machine import Stage1State  # noqa: E402
from fakes import FakeASR, FakeVoice  # noqa: E402
from services.asr import ASRResult  # noqa: E402


class Stage1UiTest(unittest.TestCase):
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
             voice_override=None):
        tmp = tempfile.TemporaryDirectory()
        self.tmps.append(tmp)
        cfg = copy.deepcopy(DEFAULTS)
        cfg["stage1"].update({
            "appear_ms": 100, "response_hold_ms": 2000,
            "highfive_hold_ms": 250, "highfive_retry_ms": 250,
            "hint_ms": 2000, "help_ms": 300, "transition_ms": 200,
            "asr_retry_ms": 1000, "hand_cue_ms": 20,
        })
        cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
        cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
        cfg["voice"].update({"enabled": True, "mode": "silent"})
        cfg["hand"]["enabled"] = bool(hand_enabled)
        cfg["ui"]["reduce_motion"] = True
        cfg["camera"]["enabled"] = False
        cfg["safety"]["enabled"] = False
        ctx = build_stage1(config=cfg, mock_hand=hand_enabled,
                           asr_override=FakeASR(available=asr_available),
                           voice_override=voice_override)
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

    def _to_invite(self, ctx):
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_INVITE, 3.0))
        return ctx

    @staticmethod
    def _card(window, choice_id):
        return window.choice_panel._cards[choice_id]

    def _screenshot(self, ctx, name: str):
        # 测试只写 logs/；交付截图由 tools/acceptance_stage1.py 生成，
        # 避免跑测试时覆盖 docs/screenshots/ 里的交付物。
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        target = logs / f"stage1_{name}.png"
        QTest.qWait(150)
        ctx.window.repaint()
        self.assertTrue(ctx.window.screenshot(str(target)))
        self.assertGreater(target.stat().st_size, 1000)
        return target

    def _texts(self, window):
        texts = [label.text() for label in window.findChildren(QLabel)]
        texts += [button.text() for button in window.findChildren(QPushButton)]
        return [text for text in texts if text]

    # ------------------------------------------------------------ 用例
    def test_startup_shows_four_cards_within_3s(self):
        started = time.monotonic()
        ctx = self._ctx()
        self._to_invite(ctx)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        window = ctx.window
        for choice_id in ("hello", "highfive", "skip", "rest"):
            self.assertFalse(self._card(window, choice_id).isHidden(), choice_id)
        for choice_id in ("continue", "end"):
            self.assertTrue(self._card(window, choice_id).isHidden(), choice_id)
        self.assertEqual(window.subtitle_label.text(), "加入野餐小队？")
        self.assertEqual(window.title_label.text(), "团团来啦")
        self.assertIn("S1_INVITE", window.status_label.text())
        self._screenshot(ctx, "invite")

    def test_click_hello_shows_response_and_h01(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        self._card(window, "hello").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_HELLO, 1.0))
        self.assertEqual(window.subtitle_label.text(), "你好！")
        self.assertTrue(self._wait(
            lambda: any(row.get("event_type") == "hand_action"
                        and row.get("hand_action_id") == "H01"
                        for row in ctx.events.tail(2000)), 1.5))
        self.assertIn("wave", ctx.controller.hand._hand.actions)

    def test_highfive_virtual_then_skip_and_end(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        self._card(window, "highfive").click()
        self.assertEqual(ctx.controller.machine.state, Stage1State.S1_HIGHFIVE)
        self.assertEqual(window.subtitle_label.text(), "来击掌吧")
        self.assertIn("S1_HIGHFIVE", window.status_label.text())
        # MockHand 没有触觉能力 → 屏幕虚拟击掌，自动进入掌声阶段
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_HIGHFIVE_OK, 1.5))
        self.assertEqual(window.subtitle_label.text(), "击掌成功！")
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_TRANSITION, 2.0))
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S2_STUB, 2.0))
        self.assertEqual(window.subtitle_label.text(), "野餐篮还空着")
        self.assertEqual(window.title_label.text(), "野餐篮")
        self._card(window, "end").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_END, 1.0))

    def test_rest_page_and_continue(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        self._card(window, "rest").click()
        self.assertEqual(ctx.controller.machine.state, Stage1State.S1_PAUSE)
        self.assertFalse(self._card(window, "continue").isHidden())
        self.assertFalse(self._card(window, "end").isHidden())
        self.assertTrue(window.rest_btn.isHidden())
        self.assertTrue(window.stop_btn.isHidden())
        self.assertTrue(window.title_label.isHidden())
        self.assertEqual(window.subtitle_label.text(), "休息中")
        self._screenshot(ctx, "rest")
        self._card(window, "continue").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_INVITE, 1.0))

    def test_stop_end_page_and_restart(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        old_session = ctx.events.session_id
        window.stop_btn.click()
        self.assertEqual(ctx.controller.machine.state, Stage1State.S1_END)
        self.assertFalse(window.restart_btn.isHidden())
        self.assertEqual(window.subtitle_label.text(), "今天到这里")
        window.restart_btn.click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_INVITE, 2.0))
        self.assertNotEqual(ctx.events.session_id, old_session)

    def test_mic_disabled_without_asr(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        self.assertFalse(window.mic_btn.isEnabled())
        self.assertEqual(window.mic_btn.text(), "麦克风")
        self.assertFalse(self._card(window, "hello").isHidden())

    def test_mute_toggle(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        window.mute_btn.click()
        self.assertTrue(ctx.controller.voice.muted)
        self.assertEqual(window.mute_btn.text(), "取消静音")
        window.mute_btn.click()
        self.assertFalse(ctx.controller.voice.muted)

    def test_no_failure_words_in_ui(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        for text in self._texts(window):
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, text)
        self._card(window, "rest").click()
        for text in self._texts(window):
            for word in FORBIDDEN_DISPLAY_WORDS:
                self.assertNotIn(word, text)

    def test_push_to_talk_high_confidence_executes(self):
        ctx = self._to_invite(self._ctx(asr_available=True))
        window = ctx.window
        self.assertTrue(window.mic_btn.isEnabled())
        ctx.controller.asr.result = ASRResult("你好", 0.95)
        window.mic_btn.pressed.emit()
        self.assertIn("我在听", window.listening_label.text())
        window.mic_btn.released.emit()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_HELLO, 2.0))

    def test_push_to_talk_low_confidence_falls_back(self):
        ctx = self._to_invite(self._ctx(asr_available=True))
        window = ctx.window
        ctx.controller.asr.result = ASRResult("你好", 0.30)
        window.mic_btn.pressed.emit()
        window.mic_btn.released.emit()
        self.assertTrue(self._wait(
            lambda: window.subtitle_label.text() == "没听清，可以点图片", 2.0))
        self.assertIs(ctx.controller.machine.state, Stage1State.S1_INVITE)
        self.assertFalse(self._card(window, "hello").isHidden())

    def test_mic_press_interrupts_speaking_voice(self):
        voice = FakeVoice()
        ctx = self._to_invite(self._ctx(asr_available=True, voice_override=voice))
        window = ctx.window
        voice.busy = True  # 模拟团团正在说话；按键说话应先停 TTS
        window.mic_btn.pressed.emit()
        self.assertIn("asr_interrupt", voice.stops)
        self.assertIn("我在听", window.listening_label.text())
        window.mic_btn.released.emit()

    def test_hand_disabled_still_playable(self):
        ctx = self._to_invite(self._ctx(hand_enabled=False))
        window = ctx.window
        self._card(window, "hello").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_HELLO, 1.0))
        self.assertEqual(window.subtitle_label.text(), "你好！")

    def test_four_screenshots(self):
        ctx = self._to_invite(self._ctx())
        window = ctx.window
        self._screenshot(ctx, "invite")
        self._card(window, "hello").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_HELLO, 1.0))
        self._screenshot(ctx, "hello")
        # HELLO 状态下四张主图卡隐藏，用常驻的「休息」按钮（最高优先级）。
        window.rest_btn.click()
        self.assertEqual(ctx.controller.machine.state, Stage1State.S1_PAUSE)
        self._screenshot(ctx, "rest")
        self._card(window, "continue").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_INVITE, 1.0))
        self._card(window, "highfive").click()
        self.assertTrue(self._wait(lambda: ctx.controller.machine.state
                                   is Stage1State.S1_HIGHFIVE, 1.0))
        self._screenshot(ctx, "highfive")


if __name__ == "__main__":
    unittest.main()

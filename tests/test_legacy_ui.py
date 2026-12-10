from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from websockets.sync.server import serve  # noqa: E402

from helpers import ROOT  # noqa: E402
from legacy_app import build_window  # noqa: E402
from game import State  # noqa: E402
from vision_grasp import GraspResult  # noqa: E402


class FakeCamera:
    def snapshot_png(self):
        return b"fake-png"

    def read(self):
        return None

    def close(self):
        pass


class FakeGrasp:
    def analyze(self, image):
        return GraspResult("holding", "兔子", 0.93)


class BoomGrasp:
    def analyze(self, image):
        raise RuntimeError("model crashed")


class SlowGrasp:
    def analyze(self, image):
        time.sleep(1.2)
        return GraspResult("holding", "兔子", 0.93)


class FakeBridge:
    """最小手部桥接：ack/done 所有动作，记录 stop 时间。"""

    def __init__(self):
        self.messages = []
        self.stop_at = None
        self.server = None
        self.thread = None
        self.port = None

    def _handler(self, ws):
        for raw in ws:
            data = json.loads(raw)
            self.messages.append((time.monotonic(), data))
            cmd = data.get("cmd")
            if cmd == "action":
                request_id = data.get("request_id")
                ws.send(json.dumps({"type": "ack", "request_id": request_id}))
                ws.send(json.dumps({"type": "done", "request_id": request_id,
                                    "ok": True, "duration_ms": 10}))
            elif cmd == "stop":
                self.stop_at = time.monotonic()
                ws.send(json.dumps({"type": "ack", "cmd": "stop"}))
            elif cmd == "ping":
                ws.send(json.dumps({"type": "health", "data_healthy": True}))

    def __enter__(self):
        self.server = serve(self._handler, "127.0.0.1", 0, compression=None)
        self.port = self.server.socket.getsockname()[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.thread.join(timeout=2)


class BusyOnceBridge(FakeBridge):
    """第一次 wave 返回 busy，验证客户端会短重试而不是静默丢掉动作。"""

    def __init__(self):
        super().__init__()
        self.busy_sent = False

    def _handler(self, ws):
        for raw in ws:
            data = json.loads(raw)
            self.messages.append((time.monotonic(), data))
            cmd = data.get("cmd")
            request_id = data.get("request_id")
            if cmd == "action":
                if data.get("name") == "wave" and not self.busy_sent:
                    self.busy_sent = True
                    ws.send(json.dumps({"type": "done", "request_id": request_id,
                                        "ok": False, "error": "busy"}))
                else:
                    ws.send(json.dumps({"type": "ack", "request_id": request_id}))
                    ws.send(json.dumps({"type": "done", "request_id": request_id,
                                        "ok": True, "duration_ms": 10}))
            elif cmd == "stop":
                self.stop_at = time.monotonic()
                ws.send(json.dumps({"type": "ack", "cmd": "stop"}))
            elif cmd == "ping":
                ws.send(json.dumps({"type": "health", "data_healthy": True}))


class UiSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _window(self, tmpdir, hand=False, grasp=None, invite_hold_ms=5000,
                hand_url=None, hand_timeout=0.5, grasp_timeout_ms=2000):
        cfg = Path(tmpdir) / "config.yaml"
        hand_cfg = f"hand:\n  enabled: {str(hand).lower()}\n"
        if hand_url:
            hand_cfg += f"  url: {hand_url}\n  timeout_s: {hand_timeout}\n"
        cfg.write_text(
            "model:\n  base_url: http://127.0.0.1:1/v1\n"
            + hand_cfg
            + "logging:\n  path: " + str(Path(tmpdir) / "events.jsonl") + "\n"
            "game:\n"
            f"  invite_hold_ms: {invite_hold_ms}\n  response_hold_ms: 5000\n"
            f"  soft_timeout_ms: 1500\n  grasp_timeout_ms: {grasp_timeout_ms}\n"
            "voice:\n  enabled: false\nvoice_input:\n  enabled: false\n",
            encoding="utf-8",
        )
        return build_window(str(cfg), mock_hand=False,
                            camera_override=FakeCamera(),
                            grasp_override=grasp or FakeGrasp())

    def _wait_for(self, predicate, seconds=3.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            QTest.qWait(20)
        return predicate()

    def test_start_without_hand(self):
        """手部不可用时游戏照常开始，不报错。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name, hand=False)
            window.show()
            window.begin()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.INVITE)
            self.assertTrue(window.line_label.text())
            self.assertEqual(window.hand.__class__.__name__, "NullHand")
            window.sm.invite_done()
            self.app.processEvents()
            window.hello_btn.click()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.HELLO)
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_soft_wait_hides_hello_keeps_look(self):
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name, hand=False)
            window.show()
            window.begin()
            window.sm.invite_done()
            window.sm.soft_timeout()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.SOFT_WAIT)
            self.assertTrue(window.hello_btn.isHidden())
            self.assertFalse(window.look_btn.isHidden())
            self.assertFalse(window.rest_btn.isHidden())
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_grasp_exception_returns_to_wait(self):
        """视觉线程抛任何异常都要降级回 WAIT，不能卡在抓取状态。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name, hand=False, grasp=BoomGrasp())
            window.show()
            window.begin()
            window.sm.invite_done()
            window.look_btn.click()
            QTest.qWait(500)
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.WAIT)
            self.assertEqual(window.line_label.text(), "没看清")
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_flow_and_screenshot(self):
        tmp = tempfile.TemporaryDirectory()
        cfg = Path(tmp.name) / "config.yaml"
        cfg.write_text(
            "model:\n  base_url: http://127.0.0.1:1/v1\n"
            "hand:\n  enabled: false\n"
            "logging:\n  path: " + str(Path(tmp.name) / "events.jsonl") + "\n"
            "game:\n  invite_hold_ms: 5000\n  response_hold_ms: 5000\n  soft_timeout_ms: 1500\n"
            "voice:\n  enabled: false\nvoice_input:\n  enabled: false\n",
            encoding="utf-8",
        )
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = build_window(str(cfg), mock_hand=True,
                                  camera_override=FakeCamera(),
                                  grasp_override=FakeGrasp())
            window.show()
            window.begin()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.INVITE)
            self.assertTrue(window.line_label.text())
            self.assertTrue(window.hello_btn.isHidden())

            window.sm.invite_done()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.WAIT)
            self.assertFalse(window.hello_btn.isHidden())

            window.hello_btn.click()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.HELLO)
            self.assertIn("wave", window.hand.actions)

            window.sm.response_done()
            window.look_btn.click()
            QTest.qWait(1000)  # 等视觉 worker 返回
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.LOOK)
            self.assertIn("wave", window.hand.actions)

            window.sm.rest("child")
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.REST)
            self.assertFalse(window.replay_btn.isHidden())
            self.assertIn("stop", window.hand.actions)

            shot = ROOT / "logs" / "ui_smoke.png"
            shot.parent.mkdir(exist_ok=True)
            self.assertTrue(window.screenshot(str(shot)))
            self.assertGreater(shot.stat().st_size, 1000)
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_startup_shows_buttons_within_3s(self):
        """验收第 1 条：启动 3 秒内出现宠物和两个按钮。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name, invite_hold_ms=1200)
            window.show()
            started = time.monotonic()
            window.begin()
            reached = self._wait_for(lambda: window.sm.state is State.WAIT, 3.2)
            elapsed = time.monotonic() - started
            self.assertTrue(reached, f"3 秒内没到 WAIT，当前 {window.sm.state}")
            self.assertLess(elapsed, 3.0)
            self.assertFalse(window.hello_btn.isHidden())
            self.assertFalse(window.look_btn.isHidden())
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_escape_rests_immediately(self):
        """操作者按 Esc 必须立刻进入休息页。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name)
            window.show()
            window.begin()
            window.sm.invite_done()
            self.app.processEvents()
            window.activateWindow()
            QTest.keyClick(window, Qt.Key.Key_Escape)
            self.app.processEvents()
            if window.sm.state is not State.REST:
                # offscreen 平台不一定派发快捷键，直接触发同一个 QShortcut 验证接线
                for shortcut in window.findChildren(QShortcut):
                    if shortcut.key().toString() == "Esc":
                        shortcut.activated.emit()
                        break
                self.app.processEvents()
            self.assertEqual(window.sm.state, State.REST)
            self.assertFalse(window.replay_btn.isHidden())
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_unreachable_bridge_keeps_game_usable(self):
        """验收第 5 条：桥接连不上时，屏幕流程照常走完。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name, hand=True,
                                  hand_url="ws://127.0.0.1:1/hand",
                                  hand_timeout=0.2, invite_hold_ms=300)
            window.show()
            window.begin()
            self._wait_for(lambda: window.sm.state is State.WAIT, 2.0)
            window.hello_btn.click()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.HELLO)
            window.sm.response_done()
            window.rest_btn.click()
            self.app.processEvents()
            self.assertEqual(window.sm.state, State.REST)
            window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_rest_stops_hand_within_one_second(self):
        """验收第 4 条：点休息后 1 秒内给桥接发 stop。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            with FakeBridge() as bridge:
                window = self._window(tmp.name, hand=True,
                                      hand_url=f"ws://127.0.0.1:{bridge.port}/hand",
                                      invite_hold_ms=300)
                window.show()
                window.begin()
                self.assertTrue(self._wait_for(lambda: window.hand.available, 3.0),
                                "手部后台线程没连上假桥接")
                self._wait_for(lambda: window.sm.state is State.WAIT, 2.0)
                started = time.monotonic()
                window.rest_btn.click()
                self.assertEqual(window.sm.state, State.REST)
                self.assertTrue(self._wait_for(lambda: bridge.stop_at is not None, 1.5),
                                "1.5 秒内桥接没收到 stop")
                self.assertLess(bridge.stop_at - started, 1.0)
                self._wait_for(
                    lambda: any(m.get("cmd") == "action" and m.get("name") == "rest"
                                for _, m in bridge.messages), 2.0)
                self.assertTrue(any(m.get("cmd") == "action" and m.get("name") == "rest"
                                    for _, m in bridge.messages), "休息后没有回到安全位")
                window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_wave_retries_when_bridge_busy(self):
        """启动的 greet 还没做完时，wave 被 busy 拒绝应短重试，而不是静默丢掉。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            with BusyOnceBridge() as bridge:
                window = self._window(tmp.name, hand=True,
                                      hand_url=f"ws://127.0.0.1:{bridge.port}/hand",
                                      invite_hold_ms=300)
                window.show()
                window.begin()
                self.assertTrue(self._wait_for(lambda: window.hand.available, 3.0))
                self._wait_for(lambda: window.sm.state is State.WAIT, 2.0)
                window.hello_btn.click()
                retried = self._wait_for(
                    lambda: sum(1 for _, m in bridge.messages
                                if m.get("cmd") == "action" and m.get("name") == "wave") >= 2,
                    3.0)
                self.assertTrue(retried, "busy 之后没有重试 wave")
                self.assertTrue(bridge.busy_sent)
                window.close()
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()

    def test_close_during_grasp_does_not_crash(self):
        """视觉还在跑时关窗，不能因为 QThread 未结束而崩溃。"""
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.pop("ONEAPI_API_KEY", None)
        try:
            window = self._window(tmp.name, grasp=SlowGrasp(), invite_hold_ms=300)
            window.show()
            window.begin()
            window.sm.invite_done()
            window.look_btn.click()
            QTest.qWait(150)
            self.assertEqual(window.sm.state, State.GRASP)
            window.close()
            QTest.qWait(1500)  # 给后台视觉线程收尾
        finally:
            if old is not None:
                os.environ["ONEAPI_API_KEY"] = old
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()

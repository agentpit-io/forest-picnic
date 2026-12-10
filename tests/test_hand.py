from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import ROOT  # noqa: E402,F401
from fakes import FakeEvents, FakeHandBridge  # noqa: E402
from hand_client import MockHand, NullHand  # noqa: E402
from hand_worker import HandProxy, HandWorker  # noqa: E402
from services.hand import Stage1Hand  # noqa: E402


class HandAdapterTest(unittest.TestCase):
    def setUp(self):
        self.events = FakeEvents()

    def test_h01_maps_to_wave_and_logs_action_id(self):
        mock = MockHand()
        hand = Stage1Hand(mock, events=self.events)
        self.assertTrue(hand.perform("H01", "S1_HELLO_01"))
        self.assertEqual(mock.actions, ["wave"])
        row = self.events.by_type("hand_action")[-1]
        self.assertEqual(row["hand_action_id"], "H01")
        self.assertEqual(row["bridge_action"], "wave")
        self.assertEqual(row["prompt_id"], "S1_HELLO_01")
        self.assertEqual(row["result"], "accepted")

    def test_h08_maps_to_stop_and_rest(self):
        mock = MockHand()
        hand = Stage1Hand(mock, events=self.events)
        self.assertTrue(hand.perform("H08", "S1_REST_01", reason="prompt"))
        self.assertEqual(mock.actions, ["stop"])
        row = self.events.by_type("hand_action")[-1]
        self.assertEqual(row["hand_action_id"], "H08")
        self.assertEqual(row["result"], "dispatched")

    def test_whitelist_includes_pointing_rewards_and_touch(self):
        mock = MockHand()
        hand = Stage1Hand(mock, events=self.events)
        for action_id in ("H01", "H02", "H03", "H04", "H05", "H06", "H07",
                          "H08", "H09", "H10", "H11", "T01", "T02"):
            self.assertTrue(hand.perform(action_id, "X"), action_id)
        bridge_actions = list(mock.actions)
        self.assertIn("point_left", bridge_actions)
        self.assertIn("celebrate", bridge_actions)
        self.assertIn("ok_sign", bridge_actions)
        self.assertIn("thumbs_up", bridge_actions)
        self.assertIn("comfort_touch", bridge_actions)

    def test_unknown_actions_are_rejected(self):
        mock = MockHand()
        hand = Stage1Hand(mock, events=self.events)
        for action_id in ("T03", "T04", "grab", "H12", "任意关节"):
            self.assertFalse(hand.perform(action_id, "X"))
        self.assertEqual(mock.actions, [])
        self.assertEqual(len(self.events.by_type("hand_rejected")), 5)

    def test_disabled_hand_is_silent(self):
        hand = Stage1Hand(NullHand(), events=self.events, enabled=False)
        self.assertFalse(hand.available)
        self.assertFalse(hand.perform("H01", "S1_HELLO_01"))
        self.assertFalse(hand.perform("H08", "S1_REST_01"))
        self.assertTrue(self.events.by_type("hand_unavailable"))

    def test_safe_rest_shortcut(self):
        mock = MockHand()
        hand = Stage1Hand(mock, events=self.events)
        self.assertTrue(hand.safe_rest("S1_END_01", reason="stop"))
        self.assertEqual(mock.actions, ["stop"])


class HandBridgeIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return predicate()

    def test_wave_accepted_and_rest_within_one_second(self):
        events = FakeEvents()
        with FakeHandBridge() as bridge:
            worker = HandWorker(bridge.url, timeout_s=0.5, logger=events)
            proxy = HandProxy(worker)
            hand = Stage1Hand(proxy, events=events)
            worker.start()
            try:
                self.assertTrue(hand.perform("H01", "S1_HELLO_01"))
                self.assertTrue(self._wait(lambda: len(bridge.actions("wave")) >= 1),
                                "假桥接没收到 wave")
                started = time.monotonic()
                self.assertTrue(hand.perform("H08", "S1_REST_01", reason="rest"))
                self.assertTrue(self._wait(lambda: bridge.saw_stop(), 1.5),
                                "假桥接没收到 stop")
                self.assertLess(bridge.stop_at - started, 1.0)
                self.assertTrue(self._wait(
                    lambda: len(bridge.actions("rest")) >= 1, 2.0))
                for data in bridge.actions():
                    self.assertIn(data.get("name"), ("wave", "rest"))
            finally:
                hand.close()
                worker.shutdown()
                worker.wait(1500)

    def test_busy_retry_once(self):
        events = FakeEvents()
        with FakeHandBridge(busy_once_wave=True) as bridge:
            worker = HandWorker(bridge.url, timeout_s=0.5, logger=events)
            proxy = HandProxy(worker)
            hand = Stage1Hand(proxy, events=events)
            worker.start()
            try:
                hand.perform("H01", "S1_HELLO_01")
                self.assertTrue(self._wait(
                    lambda: len(bridge.actions("wave")) >= 2, 3.0),
                    "busy 后没有重试 wave")
                self.assertTrue(bridge.busy_sent)
            finally:
                hand.close()
                worker.shutdown()
                worker.wait(1500)

    def test_action_timeout_is_silent_and_game_continues(self):
        events = FakeEvents()
        with FakeHandBridge(silent_actions=True) as bridge:
            worker = HandWorker(bridge.url, timeout_s=0.3, logger=events)
            proxy = HandProxy(worker)
            hand = Stage1Hand(proxy, events=events)
            worker.start()
            try:
                started = time.monotonic()
                self.assertTrue(hand.perform("H01", "S1_HELLO_01"))
                self.assertTrue(self._wait(
                    lambda: any(row.get("event_type") == "hand_action_timeout"
                                for row in events.rows), 3.2),
                    "wave 没有在 2 秒后超时")
                elapsed = time.monotonic() - started
                self.assertGreaterEqual(elapsed, 1.7)
                self.assertLess(elapsed, 3.5)
                # 超时静默后，安全归位仍然可用
                self.assertTrue(hand.perform("H08", "S1_REST_01"))
                self.assertTrue(self._wait(lambda: bridge.saw_stop(), 1.5))
            finally:
                hand.close()
                worker.shutdown()
                worker.wait(3000)

    def test_unreachable_bridge_does_not_raise(self):
        events = FakeEvents()
        worker = HandWorker("ws://127.0.0.1:1/hand", timeout_s=0.2, logger=events)
        proxy = HandProxy(worker)
        hand = Stage1Hand(proxy, events=events)
        worker.start()
        try:
            self.assertTrue(hand.perform("H01", "S1_HELLO_01"))
            self.assertTrue(hand.perform("H08", "S1_REST_01"))
            self._wait(lambda: False, 0.4)  # 给后台一点时间失败
        finally:
            hand.close()
            worker.shutdown()
            worker.wait(1500)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from hand_client import HandClient, MockHand


class HandTest(unittest.TestCase):
    def test_mock_hand_records_whitelist(self):
        hand = MockHand()
        self.assertTrue(hand.action("greet"))
        self.assertTrue(hand.action("wave"))
        self.assertFalse(hand.action("grab"))
        self.assertEqual(hand.actions, ["greet", "wave"])

    def test_unreachable_bridge_is_silent(self):
        hand = HandClient("ws://127.0.0.1:59999/hand", timeout_s=0.3)
        self.assertFalse(hand.action("greet"))
        self.assertFalse(hand.available)
        hand.stop_and_rest()  # 不应抛异常


if __name__ == "__main__":
    unittest.main()

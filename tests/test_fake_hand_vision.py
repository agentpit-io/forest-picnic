"""假手部服务：协议、逐帧推进、超时/错误、不依赖 mediapipe。"""
from __future__ import annotations

import sys
import unittest

from helpers import ROOT  # noqa: F401

sys.path.insert(0, str(ROOT / "tools"))

from fake_hand_vision import FakeHandVisionServer, load_script  # noqa: E402
from services.hand_vision import HandVisionClient  # noqa: E402

SCRIPT = {
    "name": "unit",
    "frames": [
        {"repeat": 2, "hands": []},
        {"repeat": 3, "hands": [{
            "handedness": "Right", "score": 0.96, "gesture": "open_palm",
            "gesture_confidence": 0.88, "open_palm": True, "fist": False,
            "palm_center": [0.44, 0.63], "palm_size": 0.088,
        }]},
    ],
}


class FakeHandVisionTest(unittest.TestCase):
    def test_hello_ping_and_binary_roundtrip(self):
        with FakeHandVisionServer(SCRIPT) as server:
            client = HandVisionClient(server.url, timeout_s=0.5)
            self.assertTrue(client.connect())
            self.assertEqual(client.ping()["type"], "pong")
            self.assertEqual(
                client.detect_png(b"\xff\xd8frame-1", timeout_s=0.5), [])
            self.assertEqual(
                client.detect_png(b"\xff\xd8frame-2", timeout_s=0.5), [])
            hands = client.detect_png(b"\xff\xd8frame-3", timeout_s=0.5)
            self.assertEqual(len(hands), 1)
            self.assertEqual(hands[0].gesture, "open_palm")
            self.assertEqual(server.frames_received, 3)
            client.close()

    def test_per_frame_repeat_progression(self):
        with FakeHandVisionServer(SCRIPT) as server:
            client = HandVisionClient(server.url, timeout_s=0.5)
            counts = [len(client.detect_png(b"x", timeout_s=0.5))
                      for _ in range(6)]
            self.assertEqual(counts, [0, 0, 1, 1, 1, 1])
            client.close()

    def test_json_detect_also_works(self):
        with FakeHandVisionServer(SCRIPT) as server:
            client = HandVisionClient(server.url, timeout_s=0.5)
            self.assertTrue(client.connect())
            payload = {"type": "detect", "image_base64": "ZmFrZQ==",
                       "format": "png"}
            import json
            client._socket.send(json.dumps(payload))
            message = client._recv_until({"hands"}, 0.5)
            self.assertEqual(message["hands_count"], 0)
            client.close()

    def test_no_response_times_out_as_none(self):
        with FakeHandVisionServer(SCRIPT, no_response=True) as server:
            client = HandVisionClient(server.url, timeout_s=0.2)
            self.assertIsNone(client.detect_png(b"x", timeout_s=0.2))
            self.assertEqual(server.frames_received, 1)
            client.close()

    def test_error_returns_none(self):
        with FakeHandVisionServer(SCRIPT, error=True) as server:
            client = HandVisionClient(server.url, timeout_s=0.5)
            self.assertIsNone(client.detect_png(b"x", timeout_s=0.5))
            client.close()

    def test_timeline_mode_advances_by_time(self):
        script = {"frames": [
            {"duration_ms": 10, "hands": []},
            {"duration_ms": 5000, "hands": SCRIPT["frames"][1]["hands"]},
        ]}
        with FakeHandVisionServer(script, mode="timeline") as server:
            client = HandVisionClient(server.url, timeout_s=0.5)
            self.assertEqual(len(client.detect_png(b"x", timeout_s=0.5)), 0)
            import time
            time.sleep(0.05)
            self.assertEqual(len(client.detect_png(b"x", timeout_s=0.5)), 1)
            client.close()

    def test_load_script_accepts_dict_and_json(self):
        self.assertEqual(load_script(SCRIPT)["name"], "unit")
        self.assertEqual(load_script('{"frames": []}')["frames"], [])

    def test_fake_server_does_not_import_mediapipe(self):
        self.assertNotIn("mediapipe", sys.modules)


if __name__ == "__main__":
    unittest.main()

"""采样运行时：一次取帧只调一次服务、缓存、退避、阶段切换不重建。"""
from __future__ import annotations

import copy
import time
import unittest

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from services.hand_gesture_rules import HandState
from services.hand_vision import HandObservation
from services.hand_vision_runtime import HandVisionRuntime


def sample_hand():
    return HandObservation("Right", 0.96, "open_palm", 0.9, True, False,
                           (0.5, 0.5), 0.09)


class FakeClient:
    def __init__(self, results=None, ping_ok=True):
        self.results = list(results or [])
        self.ping_ok = ping_ok
        self.ping_calls = 0
        self.detect_calls = 0
        self.closed = False
        self.last_error = None

    def ping(self):
        self.ping_calls += 1
        return {"type": "pong"} if self.ping_ok else None

    def detect_png(self, png, timeout_s=None):
        self.detect_calls += 1
        if not self.results:
            return None
        result = self.results.pop(0)
        return result

    def close(self):
        self.closed = True


class FakeCamera:
    def __init__(self, frame=b"\xff\xd8fakejpeg"):
        self.frame = frame
        self.opened = False
        self.closed = False
        self.reads = 0

    def open(self):
        self.opened = True
        return True

    def read_jpeg(self):
        self.reads += 1
        return self.frame

    def close(self):
        self.closed = True


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_config(url="ws://127.0.0.1:1/hand"):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["camera"]["enabled"] = True
    cfg["parent_mode"]["hand_hints_enabled"] = True
    cfg["hand_vision"].update({
        "enabled": True, "url": url, "timeout_s": 0.2, "sample_hz": 8,
        "stage_hz": {1: 8, 2: 5, 3: 8, 4: 8, 5: 5, 6: 5},
    })
    return cfg


class RuntimeTest(unittest.TestCase):
    def test_one_sample_calls_service_once_and_caches(self):
        client = FakeClient([[sample_hand()]])
        clock = FakeClock(10.0)
        runtime = HandVisionRuntime(make_config(), client=client,
                                    frame_provider=lambda: b"frame",
                                    clock=clock)
        state = runtime.sample_once()
        self.assertTrue(state.available)
        self.assertAlmostEqual(state.palm_size, 0.09)
        self.assertEqual(client.detect_calls, 1)
        self.assertEqual(runtime.take_frame(300), b"frame")
        first = runtime.poll()
        runtime.poll()
        runtime.poll()
        self.assertEqual(client.detect_calls, 1)
        self.assertIs(runtime.poll(), first)
        runtime.close()

    def test_frames_available_when_hand_service_down(self):
        """手部服务没开也要持续缓存摄像头帧，预览和物品识别不跟着停。"""
        client = FakeClient(ping_ok=False)
        clock = FakeClock(0.0)
        runtime = HandVisionRuntime(make_config(), client=client,
                                    frame_provider=lambda: b"frame",
                                    clock=clock)
        runtime.set_stage("S2", True)
        state = runtime.sample_once()
        self.assertFalse(state.available)
        self.assertEqual(client.detect_calls, 0)
        self.assertEqual(runtime.take_frame(300), b"frame")
        # 5 秒后重试一次 ping；仍失败，但帧继续更新。
        clock.advance(5.1)
        runtime.sample_once()
        self.assertGreaterEqual(client.ping_calls, 2)
        self.assertEqual(runtime.take_frame(300), b"frame")
        runtime.close()

    def test_service_failure_is_silent_and_backs_off(self):
        client = FakeClient([None, None, None, None, None, None])
        clock = FakeClock(0.0)
        runtime = HandVisionRuntime(make_config(), client=client,
                                    frame_provider=lambda: b"frame",
                                    clock=clock)
        for _ in range(6):
            clock.advance(0.125)
            state = runtime.sample_once()
        self.assertFalse(state.available)
        self.assertEqual(client.detect_calls, 6)
        status = runtime.status()
        self.assertFalse(status["available"])
        self.assertLessEqual(status["sample_hz"], 2.0)
        self.assertTrue(status["suspended"])
        # 30 秒后重试一次；此时服务恢复。
        client.results = [[sample_hand()]]
        clock.advance(30.5)
        state = runtime.sample_once()
        self.assertTrue(state.available)
        runtime.close()

    def test_stage_inactive_does_not_read_frames(self):
        client = FakeClient()
        camera = FakeCamera()
        runtime = HandVisionRuntime(make_config(), client=client, camera=camera)
        self.assertTrue(runtime.start())
        runtime.set_stage("S2", False)
        time.sleep(0.25)
        reads = camera.reads
        time.sleep(0.25)
        self.assertEqual(camera.reads, reads)
        runtime.set_stage("S2", True)
        time.sleep(0.35)
        self.assertGreater(camera.reads, reads)
        runtime.close()

    def test_take_frame_expires(self):
        clock = FakeClock(0.0)
        runtime = HandVisionRuntime(make_config(),
                                    client=FakeClient([[]]),
                                    frame_provider=lambda: b"frame",
                                    clock=clock)
        runtime.sample_once()
        self.assertEqual(runtime.take_frame(300), b"frame")
        clock.advance(0.4)
        self.assertIsNone(runtime.take_frame(300))

    def test_disabled_runtime_does_nothing(self):
        cfg = make_config()
        cfg["hand_vision"]["enabled"] = False
        client = FakeClient()
        runtime = HandVisionRuntime(cfg, client=client,
                                    frame_provider=lambda: b"frame")
        self.assertFalse(runtime.enabled)
        self.assertFalse(runtime.start())
        self.assertEqual(client.detect_calls, 0)
        runtime.set_stage("S2", True)
        state = runtime.poll()
        self.assertFalse(state.available)
        self.assertFalse(state.seen)

    def test_close_releases_camera_client_and_thread(self):
        client = FakeClient()
        camera = FakeCamera()
        runtime = HandVisionRuntime(make_config(), client=client, camera=camera)
        self.assertTrue(runtime.start())
        runtime.close()
        self.assertTrue(client.closed)
        self.assertTrue(camera.closed)
        self.assertFalse(runtime.started and runtime.available)
        self.assertIsInstance(runtime.poll(), HandState)

    def test_stage_hz_switches_without_rebuild(self):
        client = FakeClient()
        runtime = HandVisionRuntime(make_config(), client=client,
                                    frame_provider=lambda: b"frame")
        runtime.set_stage("S3", True)
        self.assertEqual(runtime.status()["sample_hz"], 8.0)
        runtime.set_stage("S2", True)
        self.assertEqual(runtime.status()["sample_hz"], 5.0)
        self.assertAlmostEqual(runtime._effective_hz, 5.0)
        runtime.close()


if __name__ == "__main__":
    unittest.main()

"""隐私红线：手部日志不含画面/关键点/人脸/情绪，服务只听回环地址。"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import FORBIDDEN_FIELDS, StageEventLog, has_forbidden_field
from core.session import Session
from core.state_machine_stage5 import Stage5Machine
from fakes import FakeASR, FakeHand, FakeHandRuntime, FakeScheduler, FakeUI, FakeVoice
from services.hand_gesture_rules import HandSignal, HandState
from stages.stage5 import Stage5Controller

sys.path.insert(0, str(ROOT / "tools"))
from fake_hand_vision import FakeHandVisionServer  # noqa: E402

ALLOWED_HAND_FIELDS = {
    "event_type", "event", "session_id", "stage_id", "signal", "gesture",
    "zone", "motion", "proximity", "confidence_bucket", "outcome", "source",
    "prompt_id", "candidate", "other", "channel", "reason", "ts",
}


class UnavailableVision:
    available = False

    def detect_once(self):
        return None

    def close(self):
        self.available = False


class HandPrivacyTest(unittest.TestCase):
    def test_controller_hand_events_only_use_allowed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = copy.deepcopy(DEFAULTS)
            cfg["logging"]["path"] = str(Path(tmp) / "events.jsonl")
            cfg["logging"]["progress_path"] = str(Path(tmp) / "progress.json")
            cfg["hand_vision"]["enabled"] = True
            cfg["parent_mode"]["hand_hints_enabled"] = True
            cfg["reward_gestures"] = {"enabled": False}
            events = StageEventLog(cfg["logging"]["path"], "privacy", "S5")
            controller = Stage5Controller(
                Stage5Machine(), FakeUI(), FakeVoice(), FakeHand(), events,
                FakeScheduler(), Session.new("privacy"), cfg, asr=FakeASR(),
                vision_actions=UnavailableVision(),
                hand_runtime=FakeHandRuntime(cfg))
            controller.start()
            state = HandState(
                available=True, seen=True, ambiguous=False, primary=None,
                zone="center", motion="steady", proximity="normal",
                gesture="ok", palm_size=0.10, baseline=0.09,
                signals=(HandSignal("ok", gesture="ok", zone="center",
                                    value=0.10),),
                ts=time.monotonic())
            controller.on_hand_state(state)
            controller.on_hand_state(state)
            rows = [row for row in events.tail(200)
                    if str(row.get("event_type", "")).startswith(
                        "hand_vision")]
            self.assertTrue(rows)
            for row in rows:
                self.assertNotIn(row.get("event_type"), FORBIDDEN_FIELDS)
                for key in row:
                    self.assertNotIn(key.lower(), FORBIDDEN_FIELDS)
                    if key.startswith("hand_"):
                        continue
                    self.assertIn(key, ALLOWED_HAND_FIELDS, key)
            self.assertIsNone(has_forbidden_field(events.tail(200)))
            self.assertEqual(events.privacy_blocked, 0)
            controller.shutdown()

    def test_event_log_blocks_forbidden_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = StageEventLog(Path(tmp) / "events.jsonl", "p2", "S2")
            events.log("hand_vision_signal", signal="basket_enter",
                       zone="center", frame=b"x", image="x", score=0.9,
                       landmarks=[], palm_center=[0.4, 0.5], face="x")
            self.assertGreater(events.privacy_blocked, 0)
            row = events.tail(1)[0]
            for key in ("frame", "image", "score", "landmarks",
                        "palm_center", "face"):
                self.assertNotIn(key, row)

    def test_fake_server_binds_loopback_only(self):
        with FakeHandVisionServer({"frames": [{"hands": []}]}) as server:
            host = server.server.socket.getsockname()[0]
            self.assertEqual(host, "127.0.0.1")
            self.assertTrue(server.url.startswith("ws://127.0.0.1:"))

    def test_config_defaults_are_off(self):
        self.assertFalse(DEFAULTS["hand_vision"]["enabled"])
        self.assertFalse(DEFAULTS["parent_mode"]["hand_hints_enabled"])
        self.assertFalse(DEFAULTS["hand_vision"]["stage_enabled"][6])
        self.assertTrue(DEFAULTS["camera"]["enabled"] is False)


if __name__ == "__main__":
    unittest.main()

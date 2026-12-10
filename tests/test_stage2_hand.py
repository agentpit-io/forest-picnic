"""阶段二：手进篮子只提示/触发看一眼，物品仍只认模型 + 确认卡。"""
from __future__ import annotations

import copy
import tempfile
import time
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import DEFAULTS
from core.events import StageEventLog
from core.session import Session
from core.state_machine_stage2 import Stage2Machine, Stage2State
from fakes import FakeASR, FakeHand, FakeScheduler, FakeUI, FakeVoice
from services.hand_gesture_rules import HandSignal, HandState
from services.vision_stage2 import VisionResult
from stages.stage2 import Stage2Controller


class FakeRuntime:
    enabled = True

    def __init__(self, config):
        self.config = config
        self.stages = []
        self.frames = []
        self.judge = self

    def set_stage(self, stage_id, active):
        self.stages.append((stage_id, active))

    def take_frame(self, max_age_ms=300):
        return self.frames.pop(0) if self.frames else None

    def reset(self, keep_baseline=True):
        pass


class FakeVision:
    available = True

    def __init__(self):
        self.calls = 0
        self.last_png = None

    def scan_once(self, png=None):
        self.calls += 1
        self.last_png = png
        return VisionResult("小汽车", 0.92, "high")

    def close(self):
        self.available = False


def state_with(signal=None, seen=True, palm_size=0.10, zone="center",
               motion="steady"):
    return HandState(
        available=True, seen=seen, ambiguous=False, primary=None,
        zone=zone, motion=motion, proximity="normal", gesture="open_palm",
        palm_size=palm_size, baseline=0.09,
        signals=(signal,) if signal else (), ts=time.monotonic())


class Stage2HandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["stage2"].update({
            "transition_ms": 50, "asr_retry_ms": 50, "hand_cue_ms": 5,
            "vision": {"enabled": True, "cooldown_ms": 8000},
        })
        self.cfg["hand_vision"]["enabled"] = True
        self.cfg["parent_mode"]["hand_hints_enabled"] = True
        self.cfg["logging"]["path"] = str(Path(self.tmp.name) / "events.jsonl")
        self.cfg["logging"]["progress_path"] = str(
            Path(self.tmp.name) / "progress.json")
        self.cfg["reward_gestures"] = {"enabled": False}
        self.events = StageEventLog(self.cfg["logging"]["path"], "sess-2h")
        self.session = Session.new("sess-2h")
        self.machine = Stage2Machine()
        self.ui = FakeUI()
        self.voice = FakeVoice()
        self.hand = FakeHand()
        self.scheduler = FakeScheduler()
        self.vision = FakeVision()
        self.runtime = FakeRuntime(self.cfg)
        self.controller = Stage2Controller(
            self.machine, self.ui, self.voice, self.hand, self.events,
            self.scheduler, self.session, self.cfg, vision=self.vision,
            asr=FakeASR(), hand_runtime=self.runtime)
        self.controller.start()

    def tearDown(self):
        self.controller.shutdown()
        self.tmp.cleanup()

    def rows(self, event_type=None):
        rows = self.events.tail(2000)
        if event_type:
            rows = [row for row in rows if row.get("event_type") == event_type]
        return rows

    def enter(self):
        self.controller.on_hand_state(state_with(
            HandSignal("basket_enter", gesture="fist", zone="center")))

    def exit(self):
        self.controller.on_hand_state(state_with(
            HandSignal("basket_exit", gesture="fist", zone="center")))

    def test_basket_enter_prompts_once_and_adds_nothing(self):
        self.enter()
        self.assertEqual(self.machine.items, [])
        self.assertEqual(len(self.rows("hand_vision_signal")), 1)
        self.assertEqual(self.ui.last_view.prompt_id, "S2_HAND_IN_01")
        self.assertEqual(self.machine.state, Stage2State.S2_BASKET)

    def test_exit_within_window_triggers_one_hand_scan(self):
        self.enter()
        self.exit()
        self.assertTrue(self.scheduler.has("hand_scan"))
        self.scheduler.fire("hand_scan")
        rows = self.rows("stage2_scan_requested")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["input_channel"], "hand")
        deadline = time.monotonic() + 1.0
        while self.vision.calls == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.vision.calls, 1)
        self.assertEqual(self.machine.items, [])

    def test_hand_scan_result_still_needs_confirmation(self):
        self.enter()
        self.exit()
        self.scheduler.fire("hand_scan")
        self.controller.on_vision_result(VisionResult("小汽车", 0.92, "high"))
        self.assertEqual(self.machine.state, Stage2State.S2_CONFIRM)
        self.assertEqual(self.machine.items, [])
        self.assertTrue(self.controller.choose("yes", channel="touch"))
        self.assertEqual(self.machine.items, ["小汽车"])

    def test_long_stay_does_not_scan(self):
        self.enter()
        self.controller._hand_basket_entered_at = time.monotonic() - 5.0
        self.controller._hand_scan_candidate("exit")
        self.assertFalse(self.scheduler.has("hand_scan"))
        self.assertEqual(self.vision.calls, 0)

    def test_scan_cooldown_blocks_second_trigger(self):
        self.enter()
        self.exit()
        self.scheduler.fire("hand_scan")
        self.assertEqual(len(self.rows("stage2_scan_requested")), 1)
        # 第二次进入/离开在 8 秒冷却内。
        self.enter()
        self.exit()
        self.assertFalse(self.scheduler.has("hand_scan"))
        self.assertEqual(len(self.rows("stage2_scan_requested")), 1)

    def test_busy_scan_skips_hand_trigger(self):
        self.enter()
        self.controller._vision_scanning = True
        self.exit()
        self.assertFalse(self.scheduler.has("hand_scan"))
        skipped = [row for row in self.rows("hand_vision_signal")
                   if row.get("outcome") == "scan_skipped"]
        self.assertTrue(skipped)
        self.controller._vision_scanning = False

    def test_open_palm_in_basket_queues_scan(self):
        self.enter()
        self.controller.on_hand_state(state_with(
            HandSignal("open_palm", gesture="open_palm", zone="center")))
        self.assertTrue(self.scheduler.has("hand_scan"))

    def test_hand_disabled_changes_nothing(self):
        self.cfg["parent_mode"]["hand_hints_enabled"] = False
        self.controller2 = Stage2Controller(
            Stage2Machine(), FakeUI(), FakeVoice(), FakeHand(), self.events,
            FakeScheduler(), self.session, self.cfg, vision=FakeVision(),
            asr=FakeASR(), hand_runtime=self.runtime)
        self.controller2.start()
        before = len(self.rows("hand_vision_signal"))
        self.controller2.on_hand_state(state_with(
            HandSignal("basket_enter", gesture="fist")))
        self.assertEqual(len(self.rows("hand_vision_signal")), before)
        self.assertEqual(self.rows("stage2_scan_requested"), [])
        self.controller2.shutdown()


if __name__ == "__main__":
    unittest.main()

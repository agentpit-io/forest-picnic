"""手部关键点无头验收：假 WebSocket 服务 + 手动 tick，不需要摄像头。

    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_handvision.py \
        --stage 2 --manual-tick \
        --script tools/fixtures/hand_sequences/stage2_place.json

每一帧都由测试驱动：虚拟时钟前进 125 ms → runtime.sample_once() →
controller.on_hand_state(poll())。这样 250/400/600 ms 的稳定门在无头环境
也能确定性复现；不依赖后台线程和墙钟。
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from acceptance_common import Checks, ROOT as _ROOT  # noqa: E402,F401
from core.config import DEFAULTS  # noqa: E402
from core.events import StageEventLog, has_forbidden_field  # noqa: E402
from core.session import Session  # noqa: E402
from services.hand_gesture_rules import HandSignal, HandState  # noqa: E402
from services.hand_vision import HandVisionClient  # noqa: E402
from services.hand_vision_runtime import HandVisionRuntime  # noqa: E402

TICK_S = 0.125


# ---------------------------------------------------------------------------
# 无头替身
# ---------------------------------------------------------------------------
class FakeClock:
    def __init__(self, now: float = 100.0):
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float = TICK_S) -> None:
        self.now += seconds


class FakeScheduler:
    def __init__(self):
        self.timers = {}

    def after(self, key, ms, callback):
        self.timers[key] = (int(ms), callback)

    def cancel(self, key):
        self.timers.pop(key, None)

    def cancel_all(self):
        self.timers.clear()

    def fire(self, key):
        item = self.timers.pop(key, None)
        if item is None:
            return False
        item[1]()
        return True

    def has(self, key):
        return key in self.timers


class FakeUI:
    def __init__(self):
        self.views = []
        self.hand_cues = []
        self.highlights = []

    def render(self, view):
        self.views.append(view)

    def set_listening(self, text):
        pass

    def show_hand_cue(self, text):
        self.hand_cues.append(text)

    def clear_hand_cue(self):
        self.hand_cues.append("")

    def flash_subtitle(self):
        pass

    def set_muted(self, muted):
        pass

    def highlight_choice(self, choice_id):
        self.highlights.append(choice_id)

    def clear_highlight(self):
        pass

    @property
    def last_view(self):
        return self.views[-1] if self.views else None

    def saw_prompt(self, prompt_id):
        return any(view.prompt_id == prompt_id for view in self.views)


class FakeVoice:
    provider = "fake"

    def __init__(self):
        self.spoken = []
        self.stops = []
        self.muted = False
        self.busy = False

    @property
    def is_busy(self):
        return False

    def speak_prompt(self, prompt, force=False):
        self.spoken.append(prompt.prompt_id)
        return True

    def stop(self, reason=""):
        self.stops.append(reason)

    def prefetch(self, prompts):
        pass

    def set_muted(self, muted):
        self.muted = bool(muted)

    def close(self):
        pass


class FakeHand:
    available = True
    enabled = True
    supports_touch = True
    supported_actions = {"H01", "H05", "H07", "H08", "H09", "H10", "H11"}

    def __init__(self):
        self.calls = []
        self.closed = False

    def perform(self, action_id, prompt_id=None, reason=None):
        self.calls.append((action_id, prompt_id, reason))
        return True

    def safe_rest(self, prompt_id=None, reason=None):
        self.calls.append(("H08", prompt_id, reason))
        return True

    def close(self):
        self.closed = True


class StubVision:
    """物品/动作识别替身：返回固定结果，并记录是否复用了 runtime 的帧。"""

    available = True

    def __init__(self, result=None):
        self.result = result
        self.calls = 0
        self.used_external_frame = False

    def scan_once(self, png=None):
        self.calls += 1
        self.used_external_frame = bool(png)
        return self.result

    def detect_once(self, png=None):
        return self.scan_once(png=png)

    def close(self):
        self.available = False


class FakeASR:
    available = False
    high = 0.8
    medium = 0.5

    def decide(self, result):
        return None


def base_config(tmp: Path) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    cfg["voice"].update({"enabled": False, "mode": "silent"})
    cfg["voice_input"]["enabled"] = False
    cfg["hand"]["enabled"] = False
    cfg["camera"]["enabled"] = True
    cfg["parent_mode"]["hand_hints_enabled"] = True
    cfg["hand_vision"].update({"enabled": True, "timeout_s": 0.5})
    cfg["ui"]["reduce_motion"] = True
    cfg["reward_gestures"] = {"enabled": False}
    cfg["logging"]["path"] = str(tmp / "events.jsonl")
    cfg["logging"]["progress_path"] = str(tmp / "progress.json")
    return cfg


def make_runtime(cfg: dict, url: str, events, clock: FakeClock) -> HandVisionRuntime:
    runtime = HandVisionRuntime(
        cfg, events=events,
        client=HandVisionClient(url, timeout_s=0.5),
        frame_provider=lambda: b"\xff\xd8fake-frame",
        clock=clock)
    runtime.start()
    return runtime


def drain_ticks(runtime, controller, clock: FakeClock, ticks: int):
    states = []
    for _ in range(max(1, ticks)):
        clock.advance(TICK_S)
        state = runtime.sample_once()
        if state is not None:
            controller.on_hand_state(state)
            states.append(state)
    return states


def wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


# ---------------------------------------------------------------------------
# 阶段一：挥手回应
# ---------------------------------------------------------------------------
def run_stage1(script: dict, tmp: Path) -> Checks:
    from core.state_machine import Stage1Machine, Stage1State
    from stages.stage1 import Stage1Controller
    from fake_hand_vision import FakeHandVisionServer

    checks = Checks()
    cfg = base_config(tmp)
    cfg["stage1"].update({"appear_ms": 50, "response_hold_ms": 50,
                          "hint_ms": 5000, "hand_cue_ms": 5})
    events = StageEventLog(cfg["logging"]["path"], "accept-hv-s1", "S1")
    session = Session.new("accept-hv-s1")
    machine = Stage1Machine()
    ui, voice, hand = FakeUI(), FakeVoice(), FakeHand()
    scheduler = FakeScheduler()
    with FakeHandVisionServer(script) as server:
        clock = FakeClock()
        runtime = make_runtime(cfg, server.url, events, clock)
        controller = Stage1Controller(
            machine, ui, voice, hand, events, scheduler, session, cfg,
            asr=FakeASR(), safety=None, hand_runtime=runtime)
        controller.start()
        scheduler.fire("appear")
        runtime.set_stage("S1", True)
        checks.add("四张图卡已出现，等待孩子选择",
                   machine.state is Stage1State.S1_INVITE
                   and ui.last_view.prompt_id == "S1_INVITE_01")
        drain_ticks(runtime, controller, clock, len(server.steps) + 2)
        greetings = [row for row in events.tail(800)
                     if row.get("event_type") == "hand_wave_greeting"]
        checks.add("挥手只回应一次",
                   len(greetings) == 1
                   and machine.state is Stage1State.S1_HELLO)
        checks.add("复用「你好」同一 prompt/语音路径",
                   ui.saw_prompt("S1_HELLO_01")
                   and "S1_HELLO_01" in voice.spoken)
        checks.add("挥手事件只写 gesture/zone",
                   bool(greetings)
                   and greetings[0].get("gesture") == "open_palm"
                   and "palm_center" not in greetings[0]
                   and "frame" not in greetings[0])
        controller.shutdown()
        runtime.close()

    # 服务关闭：邀请页路径与现在完全一致。
    machine2 = Stage1Machine()
    ui2 = FakeUI()
    greetings_before = len([row for row in events.tail(1000)
                            if row.get("event_type") == "hand_wave_greeting"])
    controller2 = Stage1Controller(
        machine2, ui2, FakeVoice(), FakeHand(), events, FakeScheduler(),
        Session.new("accept-hv-s1b"), cfg, asr=FakeASR(), safety=None,
        hand_runtime=None)
    controller2.start()
    controller2.scheduler.fire("appear")
    controller2.on_hand_state(None)
    checks.add("服务关闭时邀请页与图卡完全不变",
               machine2.state is Stage1State.S1_INVITE
               and ui2.last_view.prompt_id == "S1_INVITE_01"
               and len([row for row in events.tail(1000)
                        if row.get("event_type") == "hand_wave_greeting"])
               == greetings_before)
    controller2.shutdown()
    checks.add("日志无画面/关键点/人脸/情绪字段",
               has_forbidden_field(events.tail(2000)) is None)
    return checks


# ---------------------------------------------------------------------------
# 阶段二
# ---------------------------------------------------------------------------
def run_stage2(script: dict, tmp: Path) -> Checks:
    from core.prompts_stage2 import S2_HAND_IN_01, S2_START_01
    from core.state_machine_stage2 import Stage2Machine, Stage2State
    from services.vision_stage2 import VisionResult
    from stages.stage2 import Stage2Controller
    from fake_hand_vision import FakeHandVisionServer

    checks = Checks()
    cfg = base_config(tmp)
    cfg["stage2"].update({"transition_ms": 50, "asr_retry_ms": 50,
                          "hand_cue_ms": 5,
                          "vision": {"enabled": True, "cooldown_ms": 8000}})
    events = StageEventLog(cfg["logging"]["path"], "accept-hv-s2", "S2")
    session = Session.new("accept-hv-s2")
    machine = Stage2Machine()
    ui, voice, hand = FakeUI(), FakeVoice(), FakeHand()
    scheduler = FakeScheduler()
    runtime = None
    with FakeHandVisionServer(script) as server:
        clock = FakeClock()
        runtime = make_runtime(cfg, server.url, events, clock)
        vision = StubVision(VisionResult("小汽车", 0.92, "high"))
        controller = Stage2Controller(
            machine, ui, voice, hand, events, scheduler, session, cfg,
            asr=FakeASR(), vision=vision, hand_runtime=runtime)
        controller.start()
        runtime.set_stage("S2", True)

        checks.add("启动后仍在 S2_BASKET，图卡路径不依赖手部",
                   machine.state is Stage2State.S2_BASKET
                   and ui.last_view.prompt_id == S2_START_01)
        states = drain_ticks(runtime, controller, clock,
                             len(server.steps) + 2)

        signals = [signal.kind for state in states
                   for signal in state.signals]
        checks.add("手进篮子只发一次 basket_enter",
                   signals.count("basket_enter") == 1, str(signals))
        enter_rows = [row for row in events.tail(500)
                      if row.get("event_type") == "hand_vision_signal"
                      and row.get("signal") == "basket_enter"]
        checks.add("事件日志恰好一条 basket_enter",
                   len(enter_rows) == 1, str(len(enter_rows)))
        checks.add("轻提示 S2_HAND_IN_01 出现一次",
                   sum(1 for view in ui.views
                       if view.prompt_id == S2_HAND_IN_01) == 1)
        checks.add("手部没有添加任何物品", machine.items == [])

        checks.add("松手/离开后排队 hand_scan",
                   scheduler.has("hand_scan"))
        scheduler.fire("hand_scan")
        checks.add("自动 scan 标记 input_channel=hand",
                   wait_until(lambda: any(
                       row.get("event_type") == "stage2_scan_requested"
                       and row.get("input_channel") == "hand"
                       for row in events.tail(500))))
        checks.add("scan 复用了手部 runtime 的同一帧",
                   wait_until(lambda: vision.calls == 1)
                   and vision.used_external_frame)
        controller.on_vision_result(vision.result)
        checks.add("模型高置信度仍出确认卡",
                   machine.state is Stage2State.S2_CONFIRM)
        checks.add("确认前不加入物品", machine.items == [])
        controller.choose("yes", channel="touch")
        checks.add("确认后才加入物品", machine.items == ["小汽车"])

        controller.shutdown()
        runtime.close()

    # 手部服务关闭：阶段二原有路径完全不变。
    cfg2 = base_config(tmp)
    machine2 = Stage2Machine()
    ui2 = FakeUI()
    controller2 = Stage2Controller(
        machine2, ui2, FakeVoice(), FakeHand(), events, FakeScheduler(),
        Session.new("accept-hv-s2b"), cfg2, asr=FakeASR(),
        vision=StubVision(), hand_runtime=None)
    controller2.start()
    before = len([row for row in events.tail(500)
                  if row.get("event_type") == "hand_vision_signal"])
    controller2.on_hand_state(None)
    after = len([row for row in events.tail(500)
                 if row.get("event_type") == "hand_vision_signal"])
    checks.add("服务关闭时启动/图卡路径不变（无 hand_vision 事件）",
               after == before and ui2.last_view.prompt_id == S2_START_01)
    controller2.shutdown()
    checks.add("日志无画面/关键点/人脸/情绪字段",
               has_forbidden_field(events.tail(2000)) is None)
    return checks


# ---------------------------------------------------------------------------
# 阶段三
# ---------------------------------------------------------------------------
def run_stage3(script: dict, tmp: Path) -> Checks:
    from core.prompts_stage3 import S3_START_01
    from core.state_machine_stage3 import Stage3Machine, Stage3State
    from services.reward_gestures import RewardGesturePicker
    from stages.stage3 import Stage3Controller
    from fake_hand_vision import FakeHandVisionServer

    checks = Checks()
    cfg = base_config(tmp)
    cfg["stage3"].update({"transition_ms": 50, "asr_retry_ms": 50,
                          "hand_cue_ms": 5, "explore_ms": 900000,
                          "vision_actions": {"conflict_window_s": 6.0}})
    events = StageEventLog(cfg["logging"]["path"], "accept-hv-s3", "S3")
    session = Session.new("accept-hv-s3")
    machine = Stage3Machine()
    ui, voice, hand = FakeUI(), FakeVoice(), FakeHand()
    scheduler = FakeScheduler()
    with FakeHandVisionServer(script) as server:
        clock = FakeClock()
        runtime = make_runtime(cfg, server.url, events, clock)
        controller = Stage3Controller(
            machine, ui, voice, hand, events, scheduler, session, cfg,
            rewards=RewardGesturePicker({"enabled": False}, events=events),
            asr=FakeASR(), vision_actions=StubVision(), hand_runtime=runtime)
        controller.start()
        runtime.set_stage("S3", True)
        checks.add("启动后进入探索状态且图卡路径不变",
                   machine.state is Stage3State.S3_EXPLORE
                   and ui.last_view.prompt_id == S3_START_01)
        drain_ticks(runtime, controller, clock, len(server.steps) + 2)
        checks.add("指向左区只出确认卡，不直接找到",
                   machine.state is Stage3State.S3_CONFIRM
                   and machine.confirm_item == "leaf"
                   and machine.found_items == [])
        row = [item for item in events.tail(500)
               if item.get("event_type") == "hand_vision_signal"
               and item.get("signal") == "point"]
        checks.add("指向事件 source=hand_vision 且无坐标",
                   bool(row) and row[-1].get("source") == "hand_vision"
                   and "palm_center" not in row[-1])
        checks.add("确认卡文案为“是这个吗？”",
                   ui.last_view.prompt_id == "S3_CONFIRM_01")
        controller.choose("yes", channel="touch")
        checks.add("点“是”后才找到树叶",
                   "leaf" in machine.found_items
                   and machine.state is Stage3State.S3_FOUND)
        controller.shutdown()
        runtime.close()
    checks.add("日志无画面/关键点/人脸/情绪字段",
               has_forbidden_field(events.tail(2000)) is None)
    return checks


# ---------------------------------------------------------------------------
# 阶段四
# ---------------------------------------------------------------------------
def run_stage4(script: dict, tmp: Path) -> Checks:
    from core.state_machine_stage4 import Stage4Machine, Stage4State
    from services.reward_gestures import RewardGesturePicker
    from stages.stage4 import Stage4Controller
    from fake_hand_vision import FakeHandVisionServer

    checks = Checks()
    cfg = base_config(tmp)
    cfg["stage4"].update({"intro_ms": 50, "tt_turn_ms": 50, "placed_ms": 50,
                          "transition_ms": 50, "asr_retry_ms": 50,
                          "hand_cue_ms": 5,
                          "vision_actions": {"conflict_window_s": 6.0}})
    events = StageEventLog(cfg["logging"]["path"], "accept-hv-s4", "S4")
    session = Session.new("accept-hv-s4")
    machine = Stage4Machine()
    ui, voice, hand = FakeUI(), FakeVoice(), FakeHand()
    scheduler = FakeScheduler()
    with FakeHandVisionServer(script) as server:
        clock = FakeClock()
        runtime = make_runtime(cfg, server.url, events, clock)
        controller = Stage4Controller(
            machine, ui, voice, hand, events, scheduler, session, cfg,
            rewards=RewardGesturePicker({"enabled": False}, events=events),
            asr=FakeASR(), vision_actions=StubVision(), hand_runtime=runtime)
        controller.start()
        controller.choose("me", channel="touch")
        runtime.set_stage("S4", True)
        checks.add("进入儿童回合", machine.state is Stage4State.S4_TURN_CHILD)
        round_index = machine.round_index
        placed = list(machine.placed)
        drain_ticks(runtime, controller, clock, 10)
        checks.add("张开手掌只高亮/轻提示，不推进回合",
                   ui.saw_prompt("S4_HAND_READY_01")
                   and machine.round_index == round_index
                   and machine.placed == placed
                   and machine.state is Stage4State.S4_TURN_CHILD)
        checks.add("“准备好了”高亮出现", "ready" in ui.highlights)

        # 模拟 H09 已下发、正在等待触觉；视觉靠近只能提示，不能成功。
        controller._touch_hand_action = "high_five"
        drain_ticks(runtime, controller, clock, len(server.steps))
        approach = [row for row in events.tail(800)
                    if row.get("event_type") == "highfive_visual_approach"]
        checks.add("视觉靠近只记录 highfive_visual_approach", bool(approach))
        checks.add("视觉靠近不播放掌声/不标记成功",
                   not any(row.get("event_type") == "stage4_highfive_success"
                           for row in events.tail(800))
                   and not any(call[0] == "H09" for call in hand.calls))
        checks.add("视觉靠近只给轻提示",
                   "团团在等你" in ui.hand_cues)
        controller.on_touch_detected({"action": "high_five", "fingers": 3})
        checks.add("触觉事件才产生击掌成功",
                   any(row.get("event_type") == "stage4_highfive_success"
                       for row in events.tail(800)))
        controller.shutdown()
        runtime.close()
    checks.add("日志无画面/关键点/人脸/情绪字段",
               has_forbidden_field(events.tail(2000)) is None)
    return checks


def make_state(kind, gesture="open_palm", zone="center",
               proximity="normal", palm_size=0.10):
    return HandState(
        available=True, seen=True, ambiguous=False, primary=None,
        zone=zone, motion="steady", proximity=proximity, gesture=gesture,
        palm_size=palm_size, baseline=0.09,
        signals=(HandSignal(kind, gesture=gesture, zone=zone),),
        ts=time.monotonic())


# ---------------------------------------------------------------------------
# 阶段五
# ---------------------------------------------------------------------------
def run_stage5(script: dict, tmp: Path) -> Checks:
    from core.state_machine_stage5 import Stage5Machine, Stage5State
    from services.reward_gestures import RewardGesturePicker
    from stages.stage5 import Stage5Controller
    from fake_hand_vision import FakeHandVisionServer

    checks = Checks()
    cfg = base_config(tmp)
    cfg["stage5"].update({"done_ms": 50, "transition_ms": 50,
                          "asr_retry_ms": 50, "hand_cue_ms": 5})
    events = StageEventLog(cfg["logging"]["path"], "accept-hv-s5", "S5")
    session = Session.new("accept-hv-s5")
    machine = Stage5Machine()
    ui, voice, hand = FakeUI(), FakeVoice(), FakeHand()
    scheduler = FakeScheduler()
    with FakeHandVisionServer(script) as server:
        clock = FakeClock()
        runtime = make_runtime(cfg, server.url, events, clock)
        controller = Stage5Controller(
            machine, ui, voice, hand, events, scheduler, session, cfg,
            asr=FakeASR(), vision_actions=StubVision(), hand_runtime=runtime,
            rewards=RewardGesturePicker({"enabled": False}, events=events))
        controller.start()
        runtime.set_stage("S5", True)
        drain_ticks(runtime, controller, clock, len(server.steps) + 2)
        checks.add("OK 手势只提示“你想选哪一张”，不设置心情",
                   ui.saw_prompt("S5_HAND_CHOOSE_01")
                   and machine.mood is None
                   and machine.state is Stage5State.S5_ASK)
        checks.add("六张状态卡全部高亮",
                   {"m_continue", "m_rest", "m_help", "m_change",
                    "m_no", "m_unknown"}.issubset(set(ui.highlights)))
        controller.choose("m_rest", channel="touch")
        checks.add("选择休息后立即停采样",
                   machine.state is Stage5State.S5_REST
                   and runtime.status()["active"] is False)
        controller.on_hand_state(make_state("ok", "ok"))
        checks.add("休息中 2 秒内 OK 只记确认加分",
                   any(row.get("event_type") == "hand_confirm_bonus"
                       for row in events.tail(500))
                   and machine.mood == "m_rest")
        checks.add("休息路径与 H08 不变",
                   any(call[0] == "H08" for call in hand.calls))
        controller.shutdown()
        runtime.close()
    rows = [row for row in events.tail(2000)
            if str(row.get("event_type", "")).startswith("hand_vision")]
    checks.add("手部日志无 emotion/gaze/face/坐标字段",
               all(not any(key in row for key in
                           ("emotion", "gaze", "face", "palm_center",
                            "landmarks", "frame", "image"))
                   for row in rows)
               and has_forbidden_field(events.tail(2000)) is None)
    return checks


# ---------------------------------------------------------------------------
# 阶段六
# ---------------------------------------------------------------------------
def run_stage6(script: dict, tmp: Path) -> Checks:
    from core.state_machine_stage6 import Stage6Machine, Stage6State
    from services.reward_gestures import RewardGesturePicker
    from stages.stage6 import Stage6Controller
    from fake_hand_vision import FakeHandVisionServer

    checks = Checks()
    cfg = base_config(tmp)
    cfg["parent_mode"]["touch_enabled"] = True
    cfg["stage6"].update({"summary_ms": 50, "summary_hold_ms": 50,
                          "scene_ms": 50, "asr_retry_ms": 50,
                          "hand_cue_ms": 5})
    events = StageEventLog(cfg["logging"]["path"], "accept-hv-s6", "S6")
    session = Session.new("accept-hv-s6")
    machine = Stage6Machine()
    ui, voice, hand = FakeUI(), FakeVoice(), FakeHand()
    scheduler = FakeScheduler()
    with FakeHandVisionServer(script) as server:
        clock = FakeClock()
        runtime = make_runtime(cfg, server.url, events, clock)
        # 默认 stage_enabled[6]=false：成人不打开就完全不采样。
        runtime.set_stage("S6", True)
        checks.add("阶段六默认不采样",
                   runtime.status()["active"] is False
                   and server.frames_received == 0)
        # 模拟成人在家长模式打开“现实延伸视觉提示”。
        runtime.stage_enabled[6] = True
        controller = Stage6Controller(
            machine, ui, voice, hand, events, scheduler, session, cfg,
            rewards=RewardGesturePicker({"enabled": False}, events=events),
            asr=FakeASR(), vision_actions=StubVision(), hand_runtime=runtime)
        controller.start()
        controller.choose("continue", channel="touch")
        runtime.set_stage("S6", True)
        checks.add("成人开启后进入选择页",
                   runtime.status()["active"] is True
                   and machine.state is Stage6State.S6_CHOOSE)
        drain_ticks(runtime, controller, clock, len(server.steps) + 2)
        checks.add("挥手只提示一次，不选择现实场景",
                   sum(1 for view in ui.views
                       if view.prompt_id == "S6_HAND_WAVE_01") == 1
                   and machine.extension is None
                   and machine.state is Stage6State.S6_CHOOSE)
        controller.on_hand_state(make_state("approach", "open_palm",
                                            proximity="near",
                                            palm_size=0.13))
        checks.add("靠近只邀请 H09，不标记成功",
                   any(row.get("event_type") == "highfive_visual_approach"
                       for row in events.tail(800))
                   and ui.last_view.prompt_id == "S6_HAND_HIGHFIVE_01"
                   and not any(row.get("event_type") == "stage6_highfive_success"
                               for row in events.tail(800)))
        scheduler.fire("hand_H09")
        controller.on_touch_detected({"action": "high_five", "fingers": 3})
        checks.add("触觉事件才是击掌成功",
                   any(row.get("event_type") == "stage6_highfive_success"
                       for row in events.tail(800)))
        checks.add("成人可手动记录真实击掌",
                   controller.confirm_real_highfive("看到了")
                   and any(row.get("event_type")
                           == "adult_confirmed_real_highfive"
                           for row in events.tail(800)))
        controller.shutdown()
        runtime.close()
    checks.add("日志无画面/关键点/人脸/情绪字段",
               has_forbidden_field(events.tail(2000)) is None)
    return checks


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
STAGE_RUNNERS = {1: run_stage1, 2: run_stage2, 3: run_stage3,
                 4: run_stage4, 5: run_stage5, 6: run_stage6}


def load_stage_script(path: str, stage: int | None = None) -> dict:
    if not path and stage is not None:
        # 没传 --script 时按阶段自动找默认序列，避免空序列导致误报失败。
        matches = sorted((ROOT / "tools" / "fixtures" / "hand_sequences")
                         .glob(f"stage{int(stage)}_*.json"))
        if matches:
            path = str(matches[0])
    if not path:
        return {"frames": [{"hands": []}]}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="手部关键点无头验收")
    parser.add_argument("--stage", type=int, choices=(1, 2, 3, 4, 5, 6),
                        default=2)
    parser.add_argument("--script", default="")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--manual-tick", action="store_true", default=True)
    parser.add_argument("--real", action="store_true",
                        help="保留参数：连真实 8766 服务（当前仅支持假服务）")
    args = parser.parse_args(argv)
    if args.stage not in STAGE_RUNNERS:
        print(f"阶段 {args.stage} 的手部验收尚未接入")
        return 2
    script = load_stage_script(args.script, args.stage)
    passed = 0
    with tempfile.TemporaryDirectory() as tmpdir:
        for index in range(1, max(1, args.runs) + 1):
            checks = STAGE_RUNNERS[args.stage](script, Path(tmpdir))
            ok = checks.report(f"手部验收 · 阶段{args.stage} · 第{index}轮")
            passed += 1 if ok else 0
            if not ok:
                print("PASS" if False else "FAIL")
                return 1
    print(f"PASS 阶段 {args.stage}：{passed}/{max(1, args.runs)} 轮")
    return 0


if __name__ == "__main__":
    sys.exit(main())

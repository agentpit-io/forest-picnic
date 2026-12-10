"""阶段三~六入口：一起探索 / 轮流合作 / 我的心情 / 走进生活。

单阶段运行：
    QT_QPA_PLATFORM=offscreen .venv/bin/python app_stages.py --stage 3 --selftest
    .venv/bin/python app_stages.py --stage 3            # 有显示器时正常窗口
    .venv/bin/python app_stages.py --stage 3 --mock-hand

无显示器/无手部/无麦克风/无 TTS 凭据/无摄像头都能启动；图卡路径照常。
摄像头动作识别默认关闭，只有 config_full.yaml 打开且环境有凭据时才调用。
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional

if any(flag in sys.argv for flag in ("--selftest", "--screenshot")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app_stage2 import QtScheduler
from core.config import _deep_merge, get as cfg_get, load_config, load_env_file
from core.events import StageEventLog
from core.prompts_stage3 import (
    HIGH_PRIORITY_STAGE3, VOCABULARY_STAGE3, assert_stage3_prompts_valid,
)
from core.prompts_stage4 import (
    HIGH_PRIORITY_STAGE4, VOCABULARY_STAGE4, assert_stage4_prompts_valid,
)
from core.prompts_stage5 import (
    HIGH_PRIORITY_STAGE5, VOCABULARY_STAGE5, assert_stage5_prompts_valid,
)
from core.prompts_stage6 import (
    HIGH_PRIORITY_STAGE6, VOCABULARY_STAGE6, assert_stage6_prompts_valid,
)
from core.session import Session
from core.state_machine_stage3 import Stage3Machine
from core.state_machine_stage4 import Stage4Machine
from core.state_machine_stage5 import Stage5Machine
from core.state_machine_stage6 import Stage6Machine
from hand_client import MockHand, NullHand
from hand_worker import HandProxy, HandWorker
from listener import XfyunIAT
from services.asr import Stage1ASR
from services.hand import Stage1Hand
from services.hand_vision_runtime import build_hand_runtime
from services.reward_gestures import RewardGesturePicker
from services.tts import Stage1Voice
from services.vision_actions import VisionActionRecognizer
from stages.stage3 import Stage3Controller
from stages.stage4 import Stage4Controller
from stages.stage5 import Stage5Controller
from stages.stage6 import Stage6Controller
from ui.camera_host import make_runtime_preview_provider
from ui.stage_window import GameStageWindow

ROOT = Path(__file__).resolve().parent

STAGE_META = {
    3: {"stage_id": "S3", "cfg_key": "stage3", "title": "一起探索",
        "machine": Stage3Machine, "controller": Stage3Controller,
        "vocabulary": VOCABULARY_STAGE3, "high_priority": HIGH_PRIORITY_STAGE3,
        "validate": assert_stage3_prompts_valid},
    4: {"stage_id": "S4", "cfg_key": "stage4", "title": "轮流合作",
        "machine": Stage4Machine, "controller": Stage4Controller,
        "vocabulary": VOCABULARY_STAGE4, "high_priority": HIGH_PRIORITY_STAGE4,
        "validate": assert_stage4_prompts_valid},
    5: {"stage_id": "S5", "cfg_key": "stage5", "title": "我的心情",
        "machine": Stage5Machine, "controller": Stage5Controller,
        "vocabulary": VOCABULARY_STAGE5, "high_priority": HIGH_PRIORITY_STAGE5,
        "validate": assert_stage5_prompts_valid},
    6: {"stage_id": "S6", "cfg_key": "stage6", "title": "走进生活",
        "machine": Stage6Machine, "controller": Stage6Controller,
        "vocabulary": VOCABULARY_STAGE6, "high_priority": HIGH_PRIORITY_STAGE6,
        "validate": assert_stage6_prompts_valid},
}


@dataclass
class StageApp:
    window: Any
    controller: Any
    events: StageEventLog
    config: dict
    worker: Any = None
    vision_timer: Any = None
    hand_timer: Any = None
    hand_runtime: Any = None
    owns_hand_runtime: bool = True
    _closed: bool = False

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        for timer in (self.vision_timer, self.hand_timer):
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        if self.hand_runtime is not None and self.owns_hand_runtime:
            try:
                self.hand_runtime.close()
            except Exception:
                pass
        try:
            self.controller.shutdown()
        except Exception:
            pass
        if self.worker is not None:
            try:
                self.worker.shutdown()
                self.worker.wait(1500)
            except Exception:
                pass


def _make_hand(cfg: dict, events, mock_hand: bool, hand_override,
               hand_enabled: Optional[bool]):
    hand_cfg = cfg.get("hand", {}) or {}
    if hand_override is not None:
        return hand_override, None
    enabled = bool(hand_cfg.get("enabled", True)
                   if hand_enabled is None else hand_enabled)
    if not enabled:
        raw, worker = NullHand(), None
    elif mock_hand:
        raw, worker = MockHand(events), None
    else:
        worker = HandWorker(
            str(hand_cfg.get("url", "ws://127.0.0.1:8765/hand")),
            timeout_s=float(hand_cfg.get("timeout_s", 1.0)),
            logger=events,
        )
        raw = HandProxy(worker)
    return Stage1Hand(raw, events=events, enabled=enabled), worker


def _make_asr(cfg: dict, events, asr_override, meta: dict):
    if asr_override is not None:
        return asr_override
    vi = cfg.get("voice_input", {}) or {}
    iat = XfyunIAT(
        app_id=str(vi.get("app_id", "") or os.environ.get("XFYUN_APP_ID", "")),
        api_key=str(vi.get("api_key", "") or os.environ.get("XFYUN_API_KEY", "")),
        api_secret=str(vi.get("api_secret", "") or os.environ.get("XFYUN_API_SECRET", "")),
        timeout_s=float(vi.get("timeout_s", 8)),
        logger=events,
    )
    return Stage1ASR(vi, events=events, iat=iat,
                     vocabulary=meta["vocabulary"],
                     high_priority=meta["high_priority"])


def _start_hand_timer(window, controller, runtime) -> Optional[QTimer]:
    if runtime is None:
        return None
    timer = QTimer(window)
    timer.setInterval(100)
    timer.timeout.connect(
        lambda: controller.on_hand_state(runtime.poll()))
    timer.start()
    return timer


def _start_vision_timer(window, controller, recognizer, cfg, cfg_key) -> Optional[QTimer]:
    if recognizer is None or not getattr(recognizer, "available", False):
        return None
    interval = int(cfg_get(cfg, f"{cfg_key}.vision_actions.interval_ms", 2500))
    if interval <= 0:
        return None
    state = {"busy": False}

    def scan() -> None:
        if state["busy"] or controller._closed or not getattr(recognizer, "available", False):
            return
        if controller.machine.state not in controller.machine.ACTIVE_STATES:
            return
        state["busy"] = True

        def run() -> None:
            try:
                result = recognizer.detect_once()
            except Exception:
                result = None
            finally:
                state["busy"] = False
            if result is not None:
                try:
                    window.vision_ready.emit(result)
                except RuntimeError:
                    pass

        threading.Thread(target=run, name=f"{cfg_key}-vision", daemon=True).start()

    timer = QTimer(window)
    timer.setInterval(max(500, interval))
    timer.timeout.connect(scan)
    timer.start()
    return timer


def build_stage(stage_no: int,
                config_path: Optional[str] = None,
                config: Optional[dict] = None,
                config_override: Optional[dict] = None,
                mock_hand: bool = False,
                voice_override=None,
                hand_override=None,
                hand_enabled: Optional[bool] = None,
                asr_override=None,
                vision_override=None,
                reward_override=None,
                scheduler_override=None,
                window_override=None,
                session_override: Optional[Session] = None,
                session_factory=None,
                restart_handler: Optional[Callable[[], Any]] = None,
                hand_runtime_override=None) -> StageApp:
    meta = STAGE_META[stage_no]
    meta["validate"]()
    cfg = config if config is not None else load_config(
        config_path or (ROOT / "config_full.yaml"))
    if config_override:
        cfg = _deep_merge(cfg, config_override)
    cfg_key = meta["cfg_key"]

    session = session_override or Session.new()
    log_cfg = cfg.get("logging", {}) or {}
    events = StageEventLog(
        cfg_get(cfg, "logging.path", "logs/events_full.jsonl"),
        session_id=session.session_id,
        stage_id=meta["stage_id"],
        echo=bool(log_cfg.get("echo", False)),
    )

    hand, worker = _make_hand(cfg, events, mock_hand, hand_override, hand_enabled)
    voice = voice_override if voice_override is not None else Stage1Voice(
        cfg.get("voice", {}) or {}, events=events)
    asr = _make_asr(cfg, events, asr_override, meta)

    if vision_override is not None:
        recognizer = vision_override
    else:
        action_cfg = dict(cfg.get(cfg_key, {}).get("vision_actions", {}) or {})
        if not bool(cfg_get(cfg, "camera.enabled", False)):
            action_cfg["enabled"] = False
        recognizer = VisionActionRecognizer(action_cfg, events=events)

    reward_cfg = cfg.get("reward_gestures", {}) or {}
    rewards = reward_override or RewardGesturePicker(reward_cfg, events=events)

    ui_cfg = cfg.get("ui", {}) or {}
    window = window_override
    if window is None:
        window = GameStageWindow(
            cfg, events, stage_id=meta["stage_id"],
            title=f"{cfg_get(cfg, 'app.title', '森林小伙伴 · 彩虹野餐')} · {meta['title']}",
            reduce_motion=bool(ui_cfg.get("reduce_motion", False)))

    scheduler = scheduler_override or QtScheduler(window)
    machine = meta["machine"]()
    owns_hand_runtime = hand_runtime_override is None
    hand_runtime = (hand_runtime_override if hand_runtime_override is not None
                    else build_hand_runtime(cfg, events))
    controller = meta["controller"](
        machine, window, voice, hand, events, scheduler, session, cfg,
        rewards=rewards, asr=asr, vision=None, vision_actions=recognizer,
        session_factory=session_factory, hand_runtime=hand_runtime,
    )
    app_ctx = StageApp(window=window, controller=controller, events=events,
                       config=cfg, worker=worker, hand_runtime=hand_runtime,
                       owns_hand_runtime=owns_hand_runtime)
    app_ctx.vision_timer = _start_vision_timer(
        window, controller, recognizer, cfg, cfg_key)
    app_ctx.hand_timer = _start_hand_timer(window, controller, hand_runtime)

    if hasattr(window, "close_callback"):
        window.close_callback = app_ctx.shutdown
    if hasattr(window, "set_status_provider"):
        window.set_status_provider(controller.status)
    setter = getattr(window, "set_camera_preview_provider", None)
    if callable(setter):
        try:
            setter(make_runtime_preview_provider(hand_runtime))
        except Exception:
            pass

    window.choice_selected.connect(
        lambda choice: controller.choose(choice, channel="touch"))
    window.action_requested.connect(
        lambda action: _handle_action(controller, action, restart_handler))
    window.mute_requested.connect(controller.set_muted)
    window.clear_log_requested.connect(controller.clear_logs)
    window.mic_pressed.connect(controller.begin_listening)
    window.mic_released.connect(lambda: _on_mic_released(window, controller))
    window.asr_ready.connect(controller.handle_asr_result)
    window.vision_ready.connect(controller.on_vision_action)
    if worker is not None:
        worker.touch_detected.connect(controller.on_touch_detected)
        worker.highfive_result.connect(controller.on_hand_result)
        worker.start()
    return app_ctx


def _on_mic_released(window, controller) -> None:
    pcm = controller.end_listening()
    if not pcm:
        return
    bridge = getattr(window, "asr_ready", None)
    if bridge is None:
        controller.handle_asr_result(controller.recognize_pcm(pcm))
        return

    def run():
        result = controller.recognize_pcm(pcm)
        try:
            bridge.emit(result)
        except RuntimeError:
            pass

    threading.Thread(target=run, name="stage-asr-recognize", daemon=True).start()


def _handle_action(controller, action: str, restart_handler=None) -> None:
    if action == "repeat":
        controller.repeat()
    elif action == "help":
        controller.choose("help", channel="touch")
    elif action == "rest":
        controller.choose("rest", channel="touch")
    elif action == "stop":
        controller.choose("stop", channel="touch")
    elif action == "restart":
        if restart_handler is not None:
            restart_handler()
        else:
            controller.restart()


def _pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)


def run_selftest(stage_no: int, args, cfg: dict) -> int:
    cfg = copy.deepcopy(cfg)
    cfg.setdefault("voice", {})["mode"] = "silent"
    cfg.setdefault("camera", {})["enabled"] = False
    meta = STAGE_META[stage_no]
    cfg.setdefault(meta["cfg_key"], {}).setdefault("vision_actions", {})[
        "enabled"] = False
    if not args.mock_hand:
        cfg.setdefault("hand", {})["enabled"] = False

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName(f"森林小伙伴 · 彩虹野餐 · 第{stage_no}幕")
    ctx = build_stage(stage_no, config=cfg)
    ctx.window.show()
    ctx.controller.start()
    _pump(qapp, max(0.8, args.wait_s))
    _pump(qapp, 0.25)

    out = Path(args.screenshot or (ROOT / "logs" / f"stage{stage_no}_skeleton.png"))
    out.parent.mkdir(parents=True, exist_ok=True)
    ok = ctx.window.screenshot(str(out))
    state = ctx.controller.machine.state.value
    choices = ctx.controller.machine.choices_visible()
    print(f"SELFTEST stage={stage_no} state={state} "
          f"choices={','.join(choices) or '-'} screenshot={out} ok={bool(ok)}")
    ctx.window.close()
    ctx.shutdown()
    return 0 if ok else 2


def main(argv=None) -> int:
    load_env_file(ROOT / ".env")
    parser = argparse.ArgumentParser(description="森林小伙伴·彩虹野餐 阶段三~六")
    parser.add_argument("--stage", type=int, choices=(3, 4, 5, 6), default=3)
    parser.add_argument("--config", default=str(ROOT / "config_full.yaml"))
    parser.add_argument("--mock-hand", action="store_true",
                        help="不连接真实手部桥接（开发/测试）")
    parser.add_argument("--no-hand", action="store_true", help="关闭手部")
    parser.add_argument("--no-voice", action="store_true", help="关闭配音")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--screenshot", default="")
    parser.add_argument("--wait-s", type=float, default=1.1)
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if args.no_voice:
        cfg.setdefault("voice", {})["enabled"] = False
        cfg["voice"]["mode"] = "silent"
    if args.no_hand:
        cfg.setdefault("hand", {})["enabled"] = False
    if args.fullscreen:
        cfg.setdefault("app", {})["fullscreen"] = True

    if args.selftest:
        return run_selftest(args.stage, args, cfg)

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐")
    ctx = build_stage(args.stage, config=cfg, mock_hand=args.mock_hand)
    if args.fullscreen or bool(cfg_get(cfg, "app.fullscreen", False)):
        try:
            ctx.window.setMaximumWidth(16777215)
        except Exception:
            pass
        ctx.window.showFullScreen()
    else:
        ctx.window.show()
    QTimer.singleShot(0, ctx.controller.start)
    code = qapp.exec()
    ctx.shutdown()
    return int(code)


if __name__ == "__main__":
    sys.exit(main())

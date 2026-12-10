"""《森林小伙伴的彩虹野餐》第二幕入口：野餐篮里放什么。

与阶段一（app.py）并存，不替换、不修改阶段一。

运行：
    QT_QPA_PLATFORM=offscreen .venv/bin/python app_stage2.py --selftest
    QT_QPA_PLATFORM=offscreen .venv/bin/python app_stage2.py --mock-hand
    .venv/bin/python app_stage2.py                 # 有显示器时正常窗口

无显示器/无手部/无麦克风/无 TTS 凭据/无摄像头都能启动；图卡路径照常。
摄像头识别默认关闭；只有 config_stage2.yaml 打开且环境有 ONEAPI_API_KEY
时才会调用视觉模型，失败/低置信度静默回退图卡。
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
from typing import Any, Callable, Optional

if any(flag in sys.argv for flag in ("--selftest", "--screenshot")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from core.config import _deep_merge, get as cfg_get, load_config, load_env_file
from core.events import StageEventLog
from core.prompts_stage2 import (
    HIGH_PRIORITY_STAGE2,
    VOCABULARY_STAGE2,
    assert_stage2_prompts_valid,
)
from core.session import Session
from core.state_machine_stage2 import Stage2Machine, Stage2State
from hand_client import MockHand, NullHand
from hand_worker import HandProxy, HandWorker
from listener import XfyunIAT
from services.asr import Stage1ASR
from services.hand_stage2 import Stage2Hand
from services.hand_vision_runtime import build_hand_runtime
from services.tts import Stage1Voice
from services.vision_stage2 import Stage2Vision
from stages.stage2 import Stage2Controller
from ui.camera_host import make_runtime_preview_provider
from ui.stage2_window import Stage2Window

ROOT = Path(__file__).resolve().parent


class QtScheduler:
    """把控制器需要的 after/cancel 映射到可取消的 QTimer。"""

    def __init__(self, parent: QObject):
        self.parent = parent
        self._timers = {}

    def after(self, key: str, ms: int, callback) -> None:
        self.cancel(key)
        timer = QTimer(self.parent)
        timer.setSingleShot(True)

        def fire():
            self._timers.pop(key, None)
            timer.deleteLater()
            callback()

        timer.timeout.connect(fire)
        timer.start(max(0, int(ms)))
        self._timers[key] = timer

    def cancel(self, key: str) -> None:
        timer = self._timers.pop(key, None)
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass

    def cancel_all(self) -> None:
        for key in list(self._timers):
            self.cancel(key)


@dataclass
class Stage2App:
    window: Any
    controller: Stage2Controller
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
    return Stage2Hand(raw, events=events, enabled=enabled), worker


def _make_asr(cfg: dict, events, asr_override):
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
                     vocabulary=VOCABULARY_STAGE2,
                     high_priority=HIGH_PRIORITY_STAGE2)


def _start_hand_timer(window, controller, runtime) -> Optional[QTimer]:
    """UI 只读 runtime 缓存；每 100 ms 一次，不做 I/O。"""
    if runtime is None:
        return None
    timer = QTimer(window)
    timer.setInterval(100)
    timer.timeout.connect(
        lambda: controller.on_hand_state(runtime.poll()))
    timer.start()
    return timer


def _start_vision_timer(window, controller, vision, cfg) -> Optional[QTimer]:
    """摄像头识别可选用：后台线程取帧，主线程只收结构化结果。"""
    if vision is None or not getattr(vision, "available", False):
        return None
    interval = int(cfg_get(cfg, "stage2.vision.interval_ms", 3000))
    state = {"busy": False}

    def scan() -> None:
        if state["busy"] or controller._closed or not getattr(vision, "available", False):
            return
        if controller.machine.state not in (
                Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                Stage2State.S2_NONE, Stage2State.S2_HELP):
            return
        state["busy"] = True

        def run() -> None:
            try:
                scan_with_frame = getattr(controller, "scan_once_with_frame", None)
                if callable(scan_with_frame):
                    result = scan_with_frame()
                else:
                    result = vision.scan_once()
            except Exception:
                result = None
            finally:
                state["busy"] = False
            if result is not None:
                try:
                    window.vision_ready.emit(result)
                except RuntimeError:
                    pass

        threading.Thread(target=run, name="stage2-vision", daemon=True).start()

    timer = QTimer(window)
    timer.setInterval(max(500, interval))
    timer.timeout.connect(scan)
    timer.start()
    return timer


def build_stage2(config_path: Optional[str] = None,
                 config: Optional[dict] = None,
                 config_override: Optional[dict] = None,
                 mock_hand: bool = False,
                 voice_override=None,
                 hand_override=None,
                 hand_enabled: Optional[bool] = None,
                 asr_override=None,
                 vision_override=None,
                 scheduler_override=None,
                 window_override=None,
                 session_factory=None,
                 restart_handler: Optional[Callable[[], Any]] = None,
                 hand_runtime_override=None) -> Stage2App:
    assert_stage2_prompts_valid()
    cfg = config if config is not None else load_config(
        config_path or (ROOT / "config_stage2.yaml"))
    if config_override:
        cfg = _deep_merge(cfg, config_override)

    session = Session.new()
    log_cfg = cfg.get("logging", {}) or {}
    events = StageEventLog(
        cfg_get(cfg, "logging.path", "logs/events_stage2.jsonl"),
        session_id=session.session_id,
        stage_id="S2",
        echo=bool(log_cfg.get("echo", False)),
    )

    hand, worker = _make_hand(cfg, events, mock_hand, hand_override, hand_enabled)

    if voice_override is not None:
        voice = voice_override
    else:
        voice = Stage1Voice(cfg.get("voice", {}) or {}, events=events)

    asr = _make_asr(cfg, events, asr_override)
    if vision_override is not None:
        vision = vision_override
    else:
        vision_cfg = dict(cfg.get("stage2", {}).get("vision", {}) or {})
        # 两道开关：摄像头总开关 + 第二幕视觉识别开关都必须打开。
        if not bool(cfg_get(cfg, "camera.enabled", False)):
            vision_cfg["enabled"] = False
        vision = Stage2Vision(vision_cfg, events=events)

    ui_cfg = cfg.get("ui", {}) or {}
    window = window_override
    if window is None:
        window = Stage2Window(cfg, events,
                              reduce_motion=bool(ui_cfg.get("reduce_motion", False)))

    scheduler = scheduler_override or QtScheduler(window)
    machine = Stage2Machine()
    owns_hand_runtime = hand_runtime_override is None
    hand_runtime = (hand_runtime_override if hand_runtime_override is not None
                    else build_hand_runtime(cfg, events))
    controller = Stage2Controller(
        machine, window, voice, hand, events, scheduler, session, cfg,
        asr=asr, vision=vision, session_factory=session_factory,
        hand_runtime=hand_runtime,
    )
    app_ctx = Stage2App(window=window, controller=controller, events=events,
                        config=cfg, worker=worker, hand_runtime=hand_runtime,
                        owns_hand_runtime=owns_hand_runtime)
    app_ctx.vision_timer = _start_vision_timer(window, controller, vision, cfg)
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
    window.mic_released.connect(
        lambda: _on_mic_released(window, controller))
    window.asr_ready.connect(controller.handle_asr_result)
    if worker is not None:
        worker.touch_detected.connect(controller.on_touch_detected)
        worker.highfive_result.connect(controller.on_hand_result)
    window.vision_ready.connect(controller.on_vision_result)

    if worker is not None:
        worker.start()
    return app_ctx


def _on_mic_released(window, controller: Stage2Controller) -> None:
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

    threading.Thread(target=run, name="stage2-asr-recognize", daemon=True).start()


def _handle_action(controller: Stage2Controller, action: str,
                   restart_handler=None) -> None:
    if action == "help":
        controller.choose("help", channel="touch")
    elif action == "rest":
        controller.choose("rest", channel="touch")
    elif action == "stop":
        controller.choose("stop", channel="touch")
    elif action == "no":
        controller.choose("no", channel="touch")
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


def run_selftest(args, cfg: dict) -> int:
    cfg = copy.deepcopy(cfg)
    cfg.setdefault("voice", {})["mode"] = "silent"
    cfg.setdefault("camera", {})["enabled"] = False
    cfg.setdefault("stage2", {}).setdefault("vision", {})["enabled"] = False
    if not args.mock_hand:
        cfg.setdefault("hand", {})["enabled"] = False

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐 · 第二幕")
    ctx = build_stage2(config=cfg)
    ctx.window.show()
    ctx.controller.start()
    _pump(qapp, max(0.8, args.wait_s))
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        qapp.processEvents()
        if (ctx.controller.machine.state is Stage2State.S2_BASKET
                and ctx.window.choice_panel.height() > 0):
            break
        time.sleep(0.03)
    _pump(qapp, 0.25)

    out = Path(args.screenshot or (ROOT / "logs" / "stage2_skeleton.png"))
    out.parent.mkdir(parents=True, exist_ok=True)
    ok = ctx.window.screenshot(str(out))
    state = ctx.controller.machine.state.value
    choices = ctx.controller.machine.choices_visible()
    print(f"SELFTEST state={state} choices={','.join(choices) or '-'} "
          f"screenshot={out} ok={bool(ok)}")
    ctx.window.close()
    ctx.shutdown()
    return 0 if ok else 2


def main(argv=None) -> int:
    # 直接运行 app_stage2.py 时加载项目 .env（视觉模型/语音凭据）。
    # 放在 main 里而不是模块顶层，避免测试导入模块时污染环境变量。
    load_env_file(ROOT / ".env")
    parser = argparse.ArgumentParser(description="森林小伙伴·彩虹野餐 第二幕")
    parser.add_argument("--config", default=str(ROOT / "config_stage2.yaml"))
    parser.add_argument("--mock-hand", action="store_true",
                        help="不连接真实手部桥接（开发/测试）")
    parser.add_argument("--no-hand", action="store_true", help="关闭手部")
    parser.add_argument("--no-voice", action="store_true", help="关闭配音，只看字幕")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--selftest", action="store_true",
                        help="无头启动、截图、退出")
    parser.add_argument("--screenshot", default="",
                        help="配合 --selftest 指定截图路径")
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
        return run_selftest(args, cfg)

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐 · 第二幕")
    ctx = build_stage2(config=cfg, mock_hand=args.mock_hand)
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

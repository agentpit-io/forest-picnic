"""《森林小伙伴的彩虹野餐》阶段一入口。

运行：
    QT_QPA_PLATFORM=offscreen .venv/bin/python app.py --selftest
    QT_QPA_PLATFORM=offscreen .venv/bin/python app.py --mock-hand
    .venv/bin/python app.py                 # 有显示器时正常窗口

无显示器/无手部/无麦克风/无 TTS 凭据都能启动；图卡路径照常。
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

# --selftest / --screenshot 在无显示器服务器上使用 offscreen；
# 正常运行时保留调用者设置（有显示器就开窗）。
if any(flag in sys.argv for flag in ("--selftest", "--screenshot")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from core.config import _deep_merge, get as cfg_get, load_config, load_env_file
from core.events import StageEventLog
from core.prompts import assert_prompts_valid
from core.session import Session
from core.state_machine import Stage1Machine
from hand_client import MockHand, NullHand
from hand_worker import HandProxy, HandWorker
from listener import XfyunIAT
from services.asr import Stage1ASR
from services.hand import Stage1Hand
from services.hand_vision_runtime import build_hand_runtime
from services.safety import SafetyWatcher
from services.tts import Stage1Voice
from stages.stage1 import Stage1Controller
from ui.camera_host import make_runtime_preview_provider
from ui.main_window import Stage1Window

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
class Stage1App:
    window: Any
    controller: Stage1Controller
    events: StageEventLog
    config: dict
    worker: Any = None
    hand_timer: Any = None
    hand_runtime: Any = None
    owns_hand_runtime: bool = True
    _closed: bool = False

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.hand_timer is not None:
            try:
                self.hand_timer.stop()
            except Exception:
                pass
        try:
            self.controller.shutdown()
        except Exception:
            pass
        if self.hand_runtime is not None and self.owns_hand_runtime:
            try:
                self.hand_runtime.close()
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
        return hand_override, None, bool(hand_cfg.get("enabled", True)
                                        if hand_enabled is None else hand_enabled)
    if mock_hand:
        return MockHand(events), None, True
    if hand_cfg.get("enabled", True):
        worker = HandWorker(
            str(hand_cfg.get("url", "ws://127.0.0.1:8765/hand")),
            timeout_s=float(hand_cfg.get("timeout_s", 1.0)),
            logger=events,
        )
        return HandProxy(worker), worker, True
    return NullHand(), None, False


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
    return Stage1ASR(vi, events=events, iat=iat)


def _start_hand_timer(window, controller, runtime) -> Optional[QTimer]:
    if runtime is None:
        return None
    timer = QTimer(window)
    timer.setInterval(100)
    timer.timeout.connect(
        lambda: controller.on_hand_state(runtime.poll()))
    timer.start()
    return timer


def _probe_camera_async(cfg: dict, controller, events) -> None:
    """启动时探测摄像头可用性：只取一帧验证，画面立即丢弃、不落盘、不分析。"""
    cam_cfg = cfg.get("camera", {}) or {}
    if not bool(cam_cfg.get("enabled", False)):
        controller.camera_state = "关"
        return

    def run():
        state = "不可用"
        try:
            from camera_service import CameraService
            cam = CameraService(
                index=int(cam_cfg.get("index", 0)),
                width=int(cam_cfg.get("width", 1280)),
                height=int(cam_cfg.get("height", 720)),
            )
            cam.capture_png()  # 只验证能取到帧；字节直接丢弃
            state = "就绪"
        except Exception as exc:  # 无权限/被占用/无设备都静默降级
            events.log("camera_probe", stage_id="S1",
                       result="unavailable", error=type(exc).__name__)
        controller.camera_state = state
        if state == "就绪":
            events.log("camera_probe", stage_id="S1", result="ready")

    threading.Thread(target=run, name="camera-probe", daemon=True).start()


def build_stage1(config_path: Optional[str] = None,
                 config: Optional[dict] = None,
                 config_override: Optional[dict] = None,
                 mock_hand: bool = False,
                 voice_override=None,
                 hand_override=None,
                 hand_enabled: Optional[bool] = None,
                 asr_override=None,
                 safety_override=None,
                 scheduler_override=None,
                 window_override=None,
                 session_factory=None,
                 restart_handler: Optional[Callable[[], Any]] = None,
                 hand_runtime_override=None) -> Stage1App:
    assert_prompts_valid()
    cfg = config if config is not None else load_config(config_path)
    if config_override:
        cfg = _deep_merge(cfg, config_override)

    session = Session.new()
    log_cfg = cfg.get("logging", {}) or {}
    events = StageEventLog(
        cfg_get(cfg, "logging.path", "logs/events.jsonl"),
        session_id=session.session_id,
        stage_id="S1",
        echo=bool(log_cfg.get("echo", False)),
    )

    hand_obj, worker, hand_is_enabled = _make_hand(
        cfg, events, mock_hand, hand_override, hand_enabled)
    hand = Stage1Hand(hand_obj, events=events, enabled=hand_is_enabled)

    if voice_override is not None:
        voice = voice_override
    else:
        voice = Stage1Voice(cfg.get("voice", {}) or {}, events=events)

    asr = _make_asr(cfg, events, asr_override)
    safety = safety_override or SafetyWatcher(cfg.get("safety", {}) or {}, events=events)

    ui_cfg = cfg.get("ui", {}) or {}
    window = window_override
    if window is None:
        window = Stage1Window(cfg, events, reduce_motion=bool(ui_cfg.get("reduce_motion", False)))

    scheduler = scheduler_override or QtScheduler(window)
    machine = Stage1Machine()
    owns_hand_runtime = hand_runtime_override is None
    hand_runtime = (hand_runtime_override if hand_runtime_override is not None
                    else build_hand_runtime(cfg, events))
    controller = Stage1Controller(
        machine, window, voice, hand, events, scheduler, session, cfg,
        asr=asr, safety=safety, session_factory=session_factory,
        hand_runtime=hand_runtime,
    )
    app_ctx = Stage1App(window=window, controller=controller, events=events,
                        config=cfg, worker=worker, hand_runtime=hand_runtime,
                        owns_hand_runtime=owns_hand_runtime)
    app_ctx.hand_timer = _start_hand_timer(window, controller, hand_runtime)
    _probe_camera_async(cfg, controller, events)

    # 关窗时先收尾：停定时器、静音、H08、保存进度。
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

    if hasattr(window, "choice_selected"):
        window.choice_selected.connect(
            lambda choice: controller.choose(choice, channel="touch"))
    if hasattr(window, "action_requested"):
        window.action_requested.connect(
            lambda action: _handle_action(controller, action,
                                          restart_handler))
    if hasattr(window, "mute_requested"):
        window.mute_requested.connect(controller.set_muted)
    if hasattr(window, "clear_log_requested"):
        window.clear_log_requested.connect(controller.clear_logs)

    if hasattr(window, "mic_pressed"):
        window.mic_pressed.connect(controller.begin_listening)
    if hasattr(window, "mic_released"):
        def on_mic_released():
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

            threading.Thread(target=run, name="asr-recognize", daemon=True).start()

        window.mic_released.connect(on_mic_released)
        window.asr_ready.connect(controller.handle_asr_result)

    # 击掌触觉事件从桥接线程经窗口（主线程 QObject）转交给控制器，
    # 避免在子线程里直接碰 Qt 界面。
    if worker is not None and hasattr(window, "highfive_touch"):
        worker.touch_detected.connect(window.highfive_touch)
        window.highfive_touch.connect(controller.on_highfive_touch)
        worker.highfive_result.connect(window.highfive_result)
        window.highfive_result.connect(controller.on_highfive_result)

    if worker is not None:
        worker.start()
    return app_ctx


def _handle_action(controller: Stage1Controller, action: str,
                   restart_handler=None) -> None:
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


def run_selftest(args, cfg: dict) -> int:
    cfg = copy.deepcopy(cfg)
    cfg.setdefault("stage1", {})["appear_ms"] = int(args.appear_ms)
    # 自检不依赖网络/真实硬件；图卡和截图必须能出来。
    cfg.setdefault("voice", {})["mode"] = "silent"
    if not args.mock_hand:
        cfg.setdefault("hand", {})["enabled"] = False

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐")
    ctx = build_stage1(config=cfg)
    ctx.window.show()
    ctx.controller.start()
    _pump(qapp, max(0.8, args.wait_s))
    # 等邀请态真正完成布局（四张卡有高度），否则截图会拍到空背景
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        qapp.processEvents()
        if (ctx.controller.machine.state.value == "S1_INVITE"
                and ctx.window.choice_panel.height() > 0):
            break
        time.sleep(0.03)
    _pump(qapp, 0.25)

    out = Path(args.screenshot or (ROOT / "logs" / "stage1_skeleton.png"))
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
    # 直接运行 app.py 时加载项目 .env（语音凭据等）。
    load_env_file(ROOT / ".env")
    parser = argparse.ArgumentParser(description="森林小伙伴·彩虹野餐 阶段一")
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--mock-hand", action="store_true",
                        help="不连接真实手部桥接（开发/测试）")
    parser.add_argument("--no-hand", action="store_true", help="关闭手部")
    parser.add_argument("--no-voice", action="store_true", help="关闭配音，只看字幕")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--selftest", action="store_true",
                        help="无头启动、截图、退出（M0 验收）")
    parser.add_argument("--screenshot", default="",
                        help="配合 --selftest 指定截图路径")
    parser.add_argument("--appear-ms", type=int, default=350)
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
    qapp.setApplicationName("森林小伙伴 · 彩虹野餐")
    ctx = build_stage1(config=cfg, mock_hand=args.mock_hand)
    if args.fullscreen or bool(cfg_get(cfg, "app.fullscreen", False)):
        # 普通布局限制 1100 宽；全屏演示时放开限制，让窗口铺满屏幕。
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

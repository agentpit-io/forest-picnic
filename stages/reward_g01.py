"""G01「猜拳大挑战」Qt 控制器：把纯逻辑状态机接到窗口、语音、机械手和计时器。

- 摄像头手部关键点来自共享的 `HandVisionRuntime`（只读 `poll()`，不做 I/O）；
- 识别结果先过 `RpsStabilizer`：连续 N 帧 + dwell 才采信，单帧绝不让机械手动；
- 无摄像头/无识别服务时自动只用三张大按钮，界面温和说明“我们用按钮玩”；
- 机械手只调用白名单动作；剪刀不做“摆剪刀”的虚假声明；
- 休息：立即静音并暂停采集与所有阶段计时；继续后按原剩余时间恢复；
- 停止：立即静音 + H08 归位；结束/跳过/关闭都通过 on_finished 回到原流程。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QTimer

from core.config import get as cfg_get, load_config
from core.events import StageEventLog
from core.prompts import Prompt
from core.reward_game import (
    END_LINE,
    HELP_LINE,
    INTRO_LINE,
    PHASE_CAPTURE,
    PHASE_DEMO,
    PHASE_INTRO,
    PHASE_READY,
    PHASE_RESULT,
    READY_LINE,
    UNKNOWN_LINE,
    WATCHING_LINE,
    RewardGame,
    RoundOutcome,
)
from core.session import Session
from hand_client import MockHand, NullHand
from hand_worker import HandProxy, HandWorker
from services.hand import Stage1Hand
from services.hand_vision_runtime import build_hand_runtime
from services.rps_classifier import (
    PAPER,
    ROCK,
    SCISSORS,
    UNKNOWN,
    RpsStabilizer,
    classify_observation,
)
from services.tts import Stage1Voice
from ui.reward_window import RewardWindow

ROOT = Path(__file__).resolve().parents[1]
HELP_HOLD_MS = 3200
CAPTURE_POLL_MS = 100
DEMO_STEP_MS = 650


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _prompt(prompt_id: str, voice_text: str,
            subtitle: Optional[str] = None) -> Prompt:
    return Prompt(prompt_id=prompt_id, voice_text=voice_text,
                  subtitle=voice_text if subtitle is None else subtitle,
                  animation="")


def _make_hand(cfg: dict, events, mock_hand: bool,
               hand_enabled: Optional[bool]):
    hand_cfg = cfg.get("hand", {}) or {}
    enabled = bool(hand_cfg.get("enabled", True)
                   if hand_enabled is None else hand_enabled)
    if not enabled:
        return Stage1Hand(NullHand(), events=events, enabled=False), None
    if mock_hand:
        return Stage1Hand(MockHand(events), events=events, enabled=True), None
    worker = HandWorker(
        str(hand_cfg.get("url", "ws://127.0.0.1:8765/hand")),
        timeout_s=float(hand_cfg.get("timeout_s", 1.0)),
        logger=events,
    )
    return Stage1Hand(HandProxy(worker), events=events, enabled=True), worker


# ---------------------------------------------------------------------------
# 控制器
# ---------------------------------------------------------------------------
class RewardG01Controller:
    """G01 的 Qt 控制器；构造后调用 `start()`。"""

    def __init__(self, game: RewardGame, window: RewardWindow, voice,
                 hand, events, config: dict,
                 hand_runtime: Any = None,
                 on_finished: Optional[Callable[[str], None]] = None):
        self.game = game
        self.window = window
        self.voice = voice
        self.hand = hand
        self.events = events
        self.cfg = config or {}
        self.hand_runtime = hand_runtime
        self.on_finished = on_finished
        self.rps_config = game.config.rps
        self.stabilizer = RpsStabilizer(self.rps_config)
        self.started = False
        self.paused = False
        self.finished = False
        self.notified = False
        self.muted = False
        self.finish_reason = ""
        self._timers: Dict[str, QTimer] = {}
        self._callbacks: Dict[str, Callable[[], None]] = {}
        self._paused_timers: Dict[str, int] = {}
        self._countdown_left = 0
        self._demo_index = 0
        self._demo_gestures = (ROCK, SCISSORS, PAPER)
        self._last_outcome: Optional[RoundOutcome] = None
        self._help_restore: Optional[str] = None
        self._camera_mode = self._camera_available()
        self._last_watch_at = 0.0

        self.window.gesture_selected.connect(self.on_gesture)
        self.window.action_requested.connect(self.on_action)
        self.window.mute_requested.connect(self.set_muted)
        self.window.clear_log_requested.connect(self.clear_logs)
        self.window.close_callback = self.on_window_close
        if hasattr(self.window, "set_status_provider"):
            self.window.set_status_provider(self.status)
        if hasattr(self.window, "set_camera_preview_provider"):
            self.window.set_camera_preview_provider(self.preview_snapshot)

        self._hand_timer = QTimer(self.window)
        self._hand_timer.setInterval(CAPTURE_POLL_MS)
        self._hand_timer.timeout.connect(self._poll_hand)

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if self.started:
            return False
        self.started = True
        if self.hand_runtime is not None:
            try:
                self.hand_runtime.set_stage("G01", True)
            except Exception:
                pass
        self.game.start()
        self.window.show_intro()
        self.window.refresh_status()
        self._say("g01_intro", INTRO_LINE)
        self._schedule("intro", self.game.config.intro_ms, self._enter_demo)
        self._hand_timer.start()
        return True

    def shutdown(self) -> None:
        self._cancel_all()
        try:
            self._hand_timer.stop()
        except Exception:
            pass
        setter = getattr(self.window, "set_camera_preview_provider", None)
        if callable(setter):
            try:
                setter(None)
            except Exception:
                pass
        if self.hand_runtime is not None:
            try:
                self.hand_runtime.set_stage("G01", False)
            except Exception:
                pass
        try:
            self.voice.close()
        except Exception:
            pass
        try:
            self.hand.close()
        except Exception:
            pass

    # ------------------------------------------------------------ 公共动作
    def on_gesture(self, gesture: str) -> None:
        """触摸三张大按钮（永远可用的兜底输入）。"""
        if self.paused or self.finished:
            return
        if self.game.phase != PHASE_CAPTURE:
            return
        self.submit(gesture, source="touch", stable=True, confidence=1.0)

    def on_action(self, action: str) -> None:
        if action == "start":
            if self.finished:
                return
            if self.game.phase in (PHASE_INTRO, PHASE_DEMO):
                self._cancel("intro")
                self._cancel("demo_tick")
                self._cancel("demo_end")
                self._begin_round()
        elif action == "help":
            self.help()
        elif action == "no":
            self.finish("skip")
        elif action == "end":
            self.finish("child_end")
        elif action == "planet":
            self.finish("planet")
        elif action == "rest":
            self.rest()
        elif action == "resume":
            self.resume()
        elif action == "stop":
            self.finish("stop")
        elif action == "repeat":
            self._repeat()

    def submit(self, gesture: str, source: str = "touch",
               stable: bool = True, confidence: float = 1.0,
               reason: str = "") -> Optional[RoundOutcome]:
        if self.game.phase != PHASE_CAPTURE or self.finished:
            return None
        self._cancel("capture")
        outcome = self.game.child_choice(
            gesture, source=source, stable=stable,
            confidence=confidence, reason=reason)
        if outcome is None:
            self.window.show_unknown()
            self._say("g01_unknown", UNKNOWN_LINE)
            self.stabilizer.reset(keep_cooldown=False)
            if self._camera_mode:
                self._start_capture_window()
            return None
        self._last_outcome = outcome
        self._on_result(outcome)
        return outcome

    def rest(self) -> bool:
        if self.paused or self.finished or self.game.phase not in (
                PHASE_INTRO, PHASE_DEMO, PHASE_READY, PHASE_CAPTURE,
                PHASE_RESULT):
            return False
        self.paused = True
        self._paused_timers = {}
        for key, timer in list(self._timers.items()):
            if timer.isActive():
                self._paused_timers[key] = max(1, int(timer.remainingTime()))
                timer.stop()
        self._hand_timer.stop()
        try:
            self.voice.stop("rest")
        except Exception:
            pass
        self._muted_before_rest = self.muted
        self.set_muted(True)
        self.window.show_rest()
        self.events.log("g01_rest", round=self.game.round_no)
        return True

    def resume(self) -> bool:
        if not self.paused or self.finished:
            return False
        self.paused = False
        self.set_muted(getattr(self, "_muted_before_rest", False))
        self._render_current_phase()
        for key, remaining in self._paused_timers.items():
            callback = self._callbacks.get(key)
            if callback is not None:
                self._schedule(key, remaining, callback)
        self._paused_timers.clear()
        self._hand_timer.start()
        self.events.log("g01_resume", round=self.game.round_no)
        return True

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)
        try:
            self.voice.set_muted(self.muted)
        except Exception:
            pass
        self.window.set_muted(self.muted)

    def help(self) -> None:
        if self.finished:
            return
        self._help_restore = self.window.subtitle_label.text()
        self.window.show_help(HELP_LINE)
        self._say("g01_help", HELP_LINE)
        self._schedule("help", HELP_HOLD_MS, self._restore_help)

    def clear_logs(self) -> int:
        try:
            count = self.events.clear()
        except Exception:
            count = 0
        return count

    def finish(self, reason: str = "complete") -> bool:
        if self.finished:
            if not self.notified:
                self._notify_finished()
            return False
        self.finished = True
        self.finish_reason = str(reason or "complete")
        self.paused = False
        self._cancel_all()
        self._hand_timer.stop()
        if self.finish_reason == "stop":
            try:
                self.voice.stop("stop")
            except Exception:
                pass
            try:
                self.hand.safe_rest("g01_stop", reason="g01_stop")
            except Exception:
                pass
        elif self.finish_reason == "closed":
            try:
                self.voice.stop("close")
            except Exception:
                pass
        else:
            if self.finish_reason in ("complete", "child_end"):
                self._celebrate()
            self._say("g01_end", END_LINE)
        self.game.finish(self.finish_reason)
        self.window.show_end()
        self.window.refresh_status()
        if self.finish_reason == "planet":
            # 孩子主动回星球：立即回总目录，不再等结束停留。
            self._notify_finished()
            return True
        self._schedule("exit", self.game.config.end_hold_ms,
                       self._notify_finished)
        return True

    def on_window_close(self) -> None:
        if not self.finished:
            self.finish("closed")
        else:
            self._notify_finished()

    # ------------------------------------------------------------ 流程
    def _enter_demo(self) -> None:
        if self.finished or self.game.phase != PHASE_INTRO:
            return
        self.game.begin_demo()
        self._demo_index = 0
        self.window.show_demo(self._demo_gestures[0])
        self._schedule("demo_tick", DEMO_STEP_MS, self._demo_tick)
        self._schedule("demo_end", self.game.config.demo_ms,
                       self._begin_round)

    def _demo_tick(self) -> None:
        if self.finished or self.game.phase != PHASE_DEMO:
            return
        self._demo_index += 1
        self.window.show_demo(
            self._demo_gestures[self._demo_index % len(self._demo_gestures)])
        self._schedule("demo_tick", DEMO_STEP_MS, self._demo_tick)

    def _begin_round(self) -> None:
        if self.finished:
            return
        self._cancel("intro")
        self._cancel("demo_tick")
        self._cancel("demo_end")
        self._cancel("ready")
        self._cancel("countdown")
        if not self.game.begin_round():
            self.finish("complete")
            return
        self._last_outcome = None
        self.stabilizer.reset(keep_cooldown=False)
        self._say("g01_ready", READY_LINE)
        self._countdown_left = self.game.config.countdown_s
        self.window.show_ready(self._countdown_left)
        self.window.refresh_status()
        if self._countdown_left > 0:
            self._schedule("countdown", 1000, self._countdown_tick)
        else:
            self.window.show_ready(0, "准备好了吗？")
            self._schedule("ready", self.game.config.ready_ms,
                           self._begin_capture)

    def _countdown_tick(self) -> None:
        if self.finished or self.game.phase != PHASE_READY:
            return
        self._countdown_left -= 1
        if self._countdown_left > 0:
            self.window.show_ready(self._countdown_left)
            self._schedule("countdown", 1000, self._countdown_tick)
        else:
            self.window.show_ready(0)
            self._begin_capture()

    def _begin_capture(self) -> None:
        if self.finished or not self.game.begin_capture():
            return
        self._cancel("ready")
        self._cancel("countdown")
        self.stabilizer.reset(keep_cooldown=False)
        self._camera_mode = self._camera_available()
        self.window.show_capture(self._camera_mode)
        self.window.refresh_status()
        if self._camera_mode:
            self._say("g01_watching", WATCHING_LINE)
        else:
            self._say("g01_touch", "点一个按钮就好。",
                      subtitle="点一个按钮就好。")
        self._last_watch_at = time.monotonic()
        # 摄像头模式有采集窗口；纯触摸模式不催孩子，想好了再点。
        if self._camera_mode:
            self._start_capture_window()

    def _camera_available(self) -> bool:
        if self.hand_runtime is None:
            return False
        if not getattr(self.hand_runtime, "enabled", False):
            return False
        return bool(getattr(self.hand_runtime, "available", False))

    def preview_snapshot(self) -> dict:
        """给右上角预览用：同一帧 + 猜拳识别区域；不另开摄像头。"""
        roi = list((self.game.config.raw or {}).get("roi") or [])
        runtime = self.hand_runtime
        if runtime is None or not getattr(runtime, "enabled", False):
            return {"jpeg": None, "roi": roi, "available": False,
                    "reason": "runtime_off"}
        frame = None
        take = getattr(runtime, "take_frame", None)
        if callable(take):
            try:
                frame = take(800)
            except Exception:
                frame = None
        return {"jpeg": frame, "roi": roi, "available": bool(frame),
                "reason": "" if frame else "waiting"}

    def _start_capture_window(self) -> None:
        self._schedule("capture", int(self.game.config.capture_window_s * 1000),
                       self._on_capture_timeout)

    def _on_capture_timeout(self) -> None:
        if (self.finished or self.game.phase != PHASE_CAPTURE or self.paused
                or not self._camera_mode):
            return
        self.game.report_unknown(
            source="camera" if self._camera_mode else "touch",
            reason="timeout")
        self.window.show_unknown()
        self._say("g01_unknown", UNKNOWN_LINE)
        self.stabilizer.reset(keep_cooldown=False)
        self._start_capture_window()

    def _on_result(self, outcome: RoundOutcome) -> None:
        self._cancel("capture")
        self._say("g01_result",
                  f"我看到啦，你选了{outcome.child_name}！{outcome.line}",
                  subtitle=outcome.subtitle)
        self.window.show_result(outcome)
        self.window.refresh_status()
        self._dispatch_hand(outcome.robot)
        self._schedule("result", self.game.config.result_hold_ms,
                       self._after_result)

    def _after_result(self) -> None:
        if self.finished:
            return
        if self.game.can_continue:
            self._begin_round()
        else:
            self.finish("complete")

    def _repeat(self) -> None:
        if self._help_restore is not None:
            self.window.restore_subtitle(self._help_restore)

    def _restore_help(self) -> None:
        if self._help_restore is not None and not self.finished:
            self.window.restore_subtitle(self._help_restore)

    def _render_current_phase(self) -> None:
        phase = self.game.phase
        if phase == PHASE_INTRO:
            self.window.show_intro()
        elif phase == PHASE_DEMO:
            self.window.show_demo(
                self._demo_gestures[self._demo_index
                                    % len(self._demo_gestures)])
        elif phase == PHASE_READY:
            countdown = (self._countdown_left
                         if self.game.config.countdown_s > 0 else 0)
            self.window.show_ready(max(0, countdown))
        elif phase == PHASE_CAPTURE:
            self.window.show_capture(self._camera_mode)
        elif phase == PHASE_RESULT and self._last_outcome is not None:
            self.window.show_result(self._last_outcome)

    # ------------------------------------------------------------ 摄像头
    def _poll_hand(self) -> None:
        if (self.finished or self.paused or self.hand_runtime is None
                or self.game.phase != PHASE_CAPTURE):
            return
        try:
            state = self.hand_runtime.poll()
        except Exception:
            return
        if state is None or not getattr(state, "seen", False):
            return
        primary = getattr(state, "primary", None)
        if primary is None:
            return
        if not getattr(primary, "landmarks", ()):
            return
        result = classify_observation(primary, self.rps_config)
        decision = self.stabilizer.observe(result, time.monotonic())
        if decision.stable:
            self.submit(decision.gesture, source="camera", stable=True,
                        confidence=decision.confidence)
        elif (decision.candidate != UNKNOWN
              and time.monotonic() - self._last_watch_at > 2.0):
            self._last_watch_at = time.monotonic()
            self.window.show_watching()

    # ------------------------------------------------------------ 机械手
    def _dispatch_hand(self, gesture: str) -> None:
        action_id = self.game.hand_action_for(gesture)
        if not action_id:
            self.game.log_hand_unavailable(gesture, reason="no_mapping")
            return
        if not getattr(self.hand, "enabled", False):
            self.game.log_hand_unavailable(gesture, reason="disabled",
                                           action_id=action_id)
            return
        gesture = str(gesture or "").upper()
        if gesture == SCISSORS:
            # 机械手没有“剪刀”动作：只做共同亮牌动作，并如实记录不支持。
            try:
                self.hand.perform(action_id, "g01_reveal",
                                  reason="g01_reveal")
            except Exception:
                pass
            self.game.log_hand_unavailable(
                SCISSORS, reason="no_scissors_action", action_id=action_id)
            return
        try:
            ok = bool(self.hand.perform(action_id, "g01_reveal",
                                        reason="g01_reveal"))
        except Exception:
            ok = False
        if ok:
            self.game.log_hand_action(gesture, action_id, result="dispatched")
        else:
            reason = getattr(self.hand, "last_result", "") or "unavailable"
            self.game.log_hand_unavailable(gesture, reason=reason,
                                           action_id=action_id)

    def _celebrate(self) -> None:
        action_id = self.game.config.hand_actions.get("celebrate", "H07")
        if not getattr(self.hand, "enabled", False) or not action_id:
            return
        try:
            ok = bool(self.hand.perform(action_id, "g01_end",
                                        reason="g01_end"))
        except Exception:
            ok = False
        if ok:
            self.game.log_hand_action("celebrate", action_id,
                                      result="dispatched")
        else:
            self.game.log_hand_unavailable(
                "celebrate", reason=getattr(self.hand, "last_result", "")
                or "unavailable", action_id=action_id)

    # ------------------------------------------------------------ 语音/状态
    def _say(self, prompt_id: str, text: str,
             subtitle: Optional[str] = None) -> bool:
        if not self.game.config.voice_enabled:
            return False
        try:
            return bool(self.voice.speak_prompt(
                _prompt(prompt_id, text, subtitle)))
        except Exception:
            return False

    def status(self) -> Dict[str, str]:
        hand_state = "可用" if getattr(self.hand, "available", False) else "未连接"
        camera = "可用" if self._camera_mode else "不可用（触摸）"
        return {
            "hand": hand_state,
            "voice": getattr(self.voice, "provider", "—"),
            "camera": camera,
            "state": self.game.phase,
        }

    # ------------------------------------------------------------ 计时器
    def _schedule(self, key: str, ms: int, callback: Callable[[], None]) -> None:
        self._cancel(key)
        timer = QTimer(self.window)
        timer.setSingleShot(True)
        self._callbacks[key] = callback

        def fire():
            self._timers.pop(key, None)
            timer.deleteLater()
            try:
                callback()
            except Exception:
                pass

        timer.timeout.connect(fire)
        timer.start(max(0, int(ms)))
        self._timers[key] = timer

    def _cancel(self, key: str) -> None:
        timer = self._timers.pop(key, None)
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass

    def _cancel_all(self) -> None:
        for key in list(self._timers):
            self._cancel(key)

    def _notify_finished(self) -> None:
        if self.notified:
            return
        self.notified = True
        self._cancel_all()
        try:
            self._hand_timer.stop()
        except Exception:
            pass
        callback = self.on_finished
        if callback is not None:
            try:
                callback(self.finish_reason or "complete")
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 构建入口
# ---------------------------------------------------------------------------
@dataclass
class RewardG01App:
    window: RewardWindow
    controller: RewardG01Controller
    events: StageEventLog
    config: dict
    hand: Any = None
    worker: Any = None
    hand_runtime: Any = None
    owns_hand_runtime: bool = True
    _closed: bool = False

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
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


def g01_config(config: dict) -> dict:
    return ((config or {}).get("reward_games", {}) or {}).get("g01", {}) or {}


def build_reward_g01(config_path: Optional[str] = None,
                     config: Optional[dict] = None,
                     mock_hand: bool = False,
                     hand_enabled: Optional[bool] = None,
                     voice_override=None,
                     hand_override=None,
                     hand_runtime_override=None,
                     session_id: Optional[str] = None,
                     on_finished: Optional[Callable[[str], None]] = None,
                     window_override=None) -> RewardG01App:
    cfg = config if config is not None else load_config(
        config_path or (ROOT / "config_full.yaml"))
    raw = g01_config(cfg)
    session_id = session_id or Session.new().session_id
    log_cfg = cfg.get("logging", {}) or {}
    events = StageEventLog(
        cfg_get(cfg, "logging.path", "logs/events_full.jsonl"),
        session_id=session_id, stage_id="G01",
        echo=bool(log_cfg.get("echo", False)),
    )

    hand = hand_override
    worker = None
    if hand is None:
        hand, worker = _make_hand(cfg, events, mock_hand, hand_enabled)

    voice = voice_override
    if voice is None:
        voice = Stage1Voice(cfg.get("voice", {}) or {}, events=events)

    owns_runtime = hand_runtime_override is None
    hand_runtime = (hand_runtime_override if hand_runtime_override is not None
                    else build_hand_runtime(cfg, events))

    ui_cfg = cfg.get("ui", {}) or {}
    window = window_override
    if window is None:
        window = RewardWindow(
            cfg, events,
            reduce_motion=bool(ui_cfg.get("reduce_motion", False)))

    game = RewardGame(raw, events=events)
    controller = RewardG01Controller(
        game, window, voice, hand, events, cfg,
        hand_runtime=hand_runtime, on_finished=on_finished)
    app_ctx = RewardG01App(window=window, controller=controller,
                           events=events, config=cfg, hand=hand,
                           worker=worker, hand_runtime=hand_runtime,
                           owns_hand_runtime=owns_runtime)
    if worker is not None:
        try:
            worker.start()
        except Exception:
            pass
    return app_ctx

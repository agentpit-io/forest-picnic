"""阶段二控制器：把野餐篮状态机的 prompt 分发到屏幕/语音/机械手。

硬约束：
- 同一个 prompt_id 触发屏幕字幕/动画、团团语音、机械手动作（V2 SY-01）；
- 停止 > 休息 > 其他；休息/停止立即静音并 H08；
- 语音/摄像头结果必须先变成图卡确认，不确定就回退图卡；
- 只允许 H05（帮助张掌）/ H08（归位）；H02/H04 指向不支持，
  记录 hand_unavailable 后继续，不伪造动作；
- 语音、手部、摄像头任一不可用都静默降级，图卡路径照常。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Optional, Tuple

from core.config import get as cfg_get
from core.events import StageEventLog
from core.items_stage2 import normalize_item_label
from core.prompts_stage2 import (
    CONFIRMABLE,
    ITEM_PROMPTS,
    NEXT_STAGE_ID,
    PROMPTS,
    S2_ALREADY_01,
    S2_ASR_RETRY_01,
    S2_CONFIRM_ITEM_01,
    S2_HAND_IN_01,
    S2_ITEM_ADDED_01,
    S2_LOOK_01,
    S2_NONE_01,
    S2_REST_01,
    S2_TRANSITION_01,
    S2_VISION_FALLBACK_01,
    STAGE2_PROMPT_IDS,
    TRANSIENT_PROMPTS,
    get_prompt,
)
from core.session import Session
from core.state_machine_stage2 import Stage2Machine, Stage2State
from services.applause import ApplausePlayer
from services.reward_gestures import SCREEN_CUES, RewardGesturePicker

STAGE2_CHOICES = frozenset({
    "ready", "apple", "banana", "none", "enough", "change", "yes",
    "continue", "skip", "end", "help", "no", "rest", "stop",
})

VISION_ITEMS = ("apple", "banana", "cookie")


@dataclass(frozen=True)
class View:
    state: str
    prompt_id: str
    title: str
    subtitle: str
    animation: str
    choices: Tuple[str, ...] = ()
    items: Tuple[str, ...] = ()
    simplified: bool = False
    show_comm_bar: bool = True
    show_help: bool = False
    show_no: bool = False
    show_rest: bool = False
    show_stop: bool = False
    show_restart: bool = False
    asr_available: bool = False
    listening: str = ""
    hand_cue: str = ""
    muted: bool = False
    status: Dict[str, str] = field(default_factory=dict)
    highlight: Optional[str] = None


class Stage2Controller:
    def __init__(self, machine: Stage2Machine, ui, voice, hand,
                 events: StageEventLog, scheduler, session: Session,
                 config: dict, asr=None, vision=None,
                 session_factory: Optional[Callable[[], Session]] = None,
                 hand_runtime=None):
        self.machine = machine
        self.ui = ui
        self.voice = voice
        self.hand = hand
        self.events = events
        self.scheduler = scheduler
        self.session = session
        self.cfg = config
        self.asr = asr
        self.vision = vision
        self.session_factory = session_factory or Session.new

        self.stage_cfg = config.get("stage2", {}) or {}
        self.vision_cfg = self.stage_cfg.get("vision", {}) or {}
        self._started = False
        self._closed = False
        self._last_state = Stage2State.IDLE
        self._last_normal_prompt = None
        self._hand_cue = ""
        self._pending_hand_prompt_id: Optional[str] = None
        self._listening = ""
        self._asr_busy = False
        self._highlight: Optional[str] = None
        self._vision_confirm_at: Dict[str, float] = {}
        self._vision_scanning = False
        self.applause = ApplausePlayer(self.stage_cfg, events=events)
        # 阶段二成功节点沿用确定性的 H10；可在 config_full 里换成随机池。
        reward_cfg = dict(config.get("reward_gestures", {}) or {})
        reward_cfg["pool"] = reward_cfg.get("stage2_pool") or ["H10"]
        reward_cfg.setdefault("seed", 20261209)
        self.rewards = RewardGesturePicker(reward_cfg, events=events)
        self.pointing_enabled = bool(self.stage_cfg.get("pointing_enabled", True))
        # 当前等待触觉确认的手部长动作（high_five / fist_bump）。
        self._touch_hand_action: Optional[str] = None

        # 手部关键点：只触发“看一眼”，绝不添加物品。
        self.hand_runtime = hand_runtime
        self._hand_basket_entered_at = 0.0
        self._hand_basket_size = 0.0
        self._hand_basket_scanned = False
        self._hand_scan_at = 0.0
        self._hand_scan_attempt_at = 0.0
        self._hand_scan_count = 0
        self._hand_prompt_count = 0
        self._hand_prompt_times: list = []

        machine.on_state = self._on_state
        machine.on_prompt = self._on_prompt
        machine.on_log = self._on_machine_log

        self._install_camera_preview()

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if self._started:
            return False
        self._started = True
        self.events.log("session_start", stage_id="S2",
                        voice_profile_id="tuantuan_zh_cn_v1",
                        hand_enabled=bool(getattr(self.hand, "enabled", False)),
                        asr_available=bool(getattr(self.asr, "available", False)),
                        vision_available=bool(getattr(self.vision, "available", False)))
        self.events.log("stage2_start", stage_id="S2")
        self.events.log("stage_start", stage_id="S2")
        try:
            self.voice.prefetch([PROMPTS[pid] for pid in STAGE2_PROMPT_IDS])
        except Exception:
            pass
        ok = self.machine.start()
        self._set_hand_stage(True)
        return ok

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        setter = getattr(self.ui, "set_camera_preview_provider", None)
        if callable(setter):
            try:
                setter(None)
            except Exception:
                pass
        try:
            self.scheduler.cancel_all()
        except Exception:
            pass
        # 异常/关窗也要把机械手放回安全位（H08）。
        try:
            self.hand.safe_rest("app_close", reason="app_close")
        except Exception:
            pass
        if not self.machine.is_ended():
            self._save_progress("app_close", finish=False)
        self.events.log("app_close", stage_id=self.machine.stage_id)
        try:
            self.applause.stop()
            self.applause.close()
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
        try:
            if self.vision is not None:
                self.vision.close()
        except Exception:
            pass

    # ------------------------------------------------------------ 儿童输入
    def choose(self, choice: str, channel: str = "touch") -> bool:
        if choice not in STAGE2_CHOICES:
            return False
        if choice == "ready":
            return self.request_scan(channel=channel)
        current_prompt = self.machine.last_normal_prompt_id or ""
        if choice == "rest":
            ok = self.rest(reason="child" if channel == "touch" else channel,
                           channel=channel)
        elif choice == "stop":
            ok = self.stop(reason="child" if channel == "touch" else channel,
                           channel=channel)
        else:
            ok = self.machine.choose(choice)
        self.events.log("stage2_choice", choice_id=choice,
                        input_channel=channel, prompt_id=current_prompt,
                        result="accepted" if ok else "ignored",
                        items=list(self.machine.items))
        if ok:
            self.session.record_choice(choice, channel, current_prompt)
            self.machine.choice_count += 1
            self._clear_highlight()
        return ok

    def rest(self, reason: str = "child", channel: str = "touch") -> bool:
        if self.machine.state not in (
                Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                Stage2State.S2_NONE, Stage2State.S2_CONFIRM,
                Stage2State.S2_HELP, Stage2State.S2_TRANSITION,
                Stage2State.S2_NEXT):
            return False
        self.voice.stop("rest")
        return self.machine.rest(reason)

    def stop(self, reason: str = "child", channel: str = "touch") -> bool:
        if self.machine.is_ended():
            return False
        self.voice.stop("stop")
        return self.machine.stop(reason)

    def restart(self) -> bool:
        if self.machine.state not in (Stage2State.S2_END, Stage2State.S2_NEXT,
                                      Stage2State.S2_PAUSE):
            return False
        self.voice.stop("restart")
        self.hand.safe_rest("restart", reason="restart")
        if not self.machine.is_ended():
            self._save_progress("restart", finish=False)
        new_session = self.session_factory()
        self.session = new_session
        self.events.session_id = new_session.session_id
        self.events.stage_id = "S2"
        self.events.log("restart", stage_id="S2")
        self.events.log("session_start", stage_id="S2",
                        voice_profile_id="tuantuan_zh_cn_v1")
        self.events.log("stage2_start", stage_id="S2", restart=True)
        self.events.log("stage_start", stage_id="S2")
        self._last_normal_prompt = None
        self._vision_confirm_at.clear()
        self._hand_basket_entered_at = 0.0
        self._hand_basket_scanned = False
        self._hand_scan_at = 0.0
        self._hand_scan_attempt_at = 0.0
        self._hand_scan_count = 0
        self._hand_prompt_count = 0
        self._hand_prompt_times.clear()
        return self.machine.restart()

    def set_muted(self, muted: bool) -> None:
        self.voice.set_muted(bool(muted))
        try:
            self.ui.set_muted(bool(muted))
        except Exception:
            pass

    # ------------------------------------------------------------ 按键说话
    def begin_listening(self) -> bool:
        if self._asr_busy:
            return False
        if self.machine.state not in (
                Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                Stage2State.S2_NONE, Stage2State.S2_CONFIRM,
                Stage2State.S2_HELP):
            return False
        if self.asr is None or not getattr(self.asr, "available", False):
            self.events.log("asr_unavailable", reason="not_available")
            self._show_listening("麦克风没有打开", clear_ms=1800)
            return False
        if getattr(self.voice, "is_busy", False):
            self.voice.stop("asr_interrupt")
        if not self.asr.start_recording():
            self._show_listening("", clear_ms=0)
            return False
        self._asr_busy = True
        self._show_listening("我在听")
        return True

    def end_listening(self) -> Optional[bytes]:
        if not self._asr_busy or self.asr is None:
            return None
        pcm = self.asr.stop_recording()
        self._show_listening("我在想…")
        return pcm

    def recognize_pcm(self, pcm: bytes):
        if self.asr is None:
            return None
        return self.asr.recognize_pcm(pcm)

    def handle_asr_result(self, result) -> None:
        if self._closed:
            return
        self._asr_busy = False
        self._show_listening("")
        if self.asr is None:
            return
        decision = self.asr.decide(result)
        if result is None or decision.intent is None:
            self.machine.asr_retry()
            return

        # 低置信度：高优先级意图仍按安全方向执行；其余回退图卡。
        if decision.bucket == "low":
            if (decision.is_high_priority
                    and decision.confidence >= getattr(self.asr, "medium", 0.5)):
                self.choose(decision.intent, channel="asr")
            else:
                self.machine.asr_retry()
            return

        # 停止 / 休息 / 不要：任何置信度档位都立即响应。
        if decision.is_high_priority:
            self.choose(decision.intent, channel="asr")
            return

        if decision.bucket == "medium":
            self.events.log("asr_medium_confidence", intent=decision.intent,
                            confidence=round(decision.confidence, 2))
            if decision.intent in CONFIRMABLE:
                # 中置信度也走图卡确认，不直接改篮子。
                self.machine.propose_confirm(
                    decision.intent, source="asr_medium")
            else:
                self._highlight_choice(decision.intent)
                self.machine.asr_retry()
            return

        # 高置信度：需要确认的意图先变成「是 / 换一个」图卡。
        if decision.intent in CONFIRMABLE:
            self.machine.propose_confirm(decision.intent, source="asr_high")
        elif decision.intent == "help":
            self.choose("help", channel="asr")
        elif decision.intent in ("yes", "change", "continue"):
            self.choose(decision.intent, channel="asr")
        else:
            self.machine.asr_retry()

    # ------------------------------------------------------------ 摄像头识别
    def request_scan(self, channel: str = "touch") -> bool:
        """孩子点「放好啦」：立刻看一次篮子，识别成功走确认卡。"""
        if self._closed or self.machine.state not in (
                Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                Stage2State.S2_NONE, Stage2State.S2_HELP):
            return False
        self.events.log("stage2_scan_requested",
                        input_channel=channel,
                        items=list(self.machine.items),
                        vision_available=bool(
                            getattr(self.vision, "available", False)))
        self._on_prompt(S2_LOOK_01)
        # 识别失败/没结果时，几秒后温和地回到主提示；成功会先收到确认卡，
        # 确认卡一进来就会取消这里的兜底计时器。
        self.scheduler.after("scan_retry", 3200, self.machine.scan_retry)
        if self.vision is None or not getattr(self.vision, "available", False):
            return False
        if self._vision_scanning:
            return True
        self._vision_scanning = True

        def run() -> None:
            result = None
            try:
                result = self._scan_once_with_frame()
            except Exception as exc:
                self.events.log("stage2_vision_result", result="unavailable",
                                reason="scan", error=type(exc).__name__)
            finally:
                self._vision_scanning = False
            if result is not None:
                ready = getattr(self.ui, "vision_ready", None)
                if ready is not None:
                    try:
                        ready.emit(result)
                    except RuntimeError:
                        pass

        threading.Thread(target=run, name="stage2-vision-manual",
                         daemon=True).start()
        return True

    def scan_once_with_frame(self):
        """自动扫描入口：复用 runtime 的同一帧，避免另开一次摄像头。

        预览流会一直占用摄像头；如果这里再调 CameraService 重新打开，
        macOS 上会抢设备失败，连续 3 次后视觉会被误判为不可用。
        """
        return self._scan_once_with_frame()

    def _scan_once_with_frame(self):
        """优先复用 runtime 的同一帧，避免另开一次摄像头。"""
        frame = None
        if self.hand_runtime is not None:
            try:
                frame = self.hand_runtime.take_frame(300)
            except Exception:
                frame = None
        if frame:
            try:
                return self.vision.scan_once(png=frame)
            except TypeError:  # 旧测试替身只接受无参调用
                pass
        return self.vision.scan_once()

    def on_vision_result(self, result) -> None:
        """接收视觉服务的结构化结果；任何不确定都回退图卡。"""
        if self._closed or result is None:
            return
        if self.machine.state not in (
                Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                Stage2State.S2_NONE, Stage2State.S2_HELP):
            self.events.log("stage2_vision_result", result="ignored",
                            reason="state", item=getattr(result, "item", ""))
            return
        raw_item = str(getattr(result, "item", "") or "")
        item = normalize_item_label(raw_item)
        bucket = str(getattr(result, "bucket", "unknown"))
        confidence = float(getattr(result, "confidence", 0.0) or 0.0)
        if not item or bucket not in ("high", "medium"):
            self.events.log("stage2_vision_result", result="fallback",
                            item=raw_item, bucket=bucket,
                            confidence=round(confidence, 2))
            return
        if item in self.machine.items:
            self.events.log("stage2_vision_result", result="ignored",
                            reason="already_in_basket", item=item,
                            bucket=bucket)
            return
        cooldown_ms = int(self.vision_cfg.get("cooldown_ms", 8000))
        now = time.monotonic()
        last = self._vision_confirm_at.get(item)
        if last is not None and (now - last) * 1000 < cooldown_ms:
            self.events.log("stage2_vision_result", result="ignored",
                            reason="cooldown", item=item, bucket=bucket)
            return
        ok = self.machine.propose_confirm(item, source=f"vision_{bucket}")
        if ok:
            self._vision_confirm_at[item] = now
            self.events.log("stage2_vision_result", result="confirm",
                            item=item, bucket=bucket,
                            confidence=round(confidence, 2),
                            source="camera")

    # ------------------------------------------------------------ 手部关键点
    HAND_STATES = (Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                   Stage2State.S2_NONE, Stage2State.S2_HELP)

    def _install_camera_preview(self) -> None:
        setter = getattr(self.ui, "set_camera_preview_provider", None)
        if callable(setter):
            try:
                setter(self.preview_snapshot)
            except Exception:
                pass

    def preview_snapshot(self) -> dict:
        """给窗口右上角预览用：同一帧 + 本次识别区域；不另开摄像头。

        预览只依赖摄像头帧，不依赖手部服务是否在线：
        手部服务没开时仍然显示画面，方便把物品放进识别框。
        """
        roi = list(self.vision_cfg.get("roi")
                   or self.stage_cfg.get("basket_roi") or [])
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
                "reason": "" if frame else "no_frame"}

    def attach_hand_runtime(self, runtime) -> None:
        self.hand_runtime = runtime

    def hand_hints_on(self) -> bool:
        return bool(self.hand_runtime is not None
                    and getattr(self.hand_runtime, "enabled", False)
                    and cfg_get(self.cfg, "parent_mode.hand_hints_enabled",
                                False)
                    and cfg_get(self.cfg, "hand_vision.enabled", False))

    def _set_hand_stage(self, active: bool) -> None:
        if self.hand_runtime is None:
            return
        try:
            self.hand_runtime.set_stage("S2", active and self.hand_hints_on())
        except Exception:
            pass

    def on_hand_state(self, state) -> None:
        if self._closed or not self.hand_hints_on():
            return
        if state is None or not getattr(state, "available", False):
            return
        if not getattr(state, "seen", False):
            return
        if getattr(state, "ambiguous", False):
            self._hand_log(None, "ambiguous", zone=getattr(state, "zone", ""))
            return
        if self.machine.state not in self.HAND_STATES:
            return
        for signal in getattr(state, "signals", ()) or ():
            kind = getattr(signal, "kind", "")
            if kind in ("present", "absent", "zone"):
                continue
            self._handle_hand_signal(signal, state)
        # 手在篮子里收回（尺寸变小 ≥10%）也算“放稳了，可以看一眼”。
        now = time.monotonic()
        if (state.palm_size and self._hand_basket_size
                and self.machine.state in self.HAND_STATES
                and now - self._hand_scan_attempt_at >= 1.0):
            shrink = state.palm_size <= self._hand_basket_size * 0.90
            if shrink:
                self._hand_scan_attempt_at = now
                self._hand_scan_candidate("shrink")

    def _handle_hand_signal(self, signal, state) -> None:
        kind = getattr(signal, "kind", "")
        if kind == "basket_enter":
            now = time.monotonic()
            self._hand_basket_entered_at = now
            self._hand_basket_size = float(getattr(state, "palm_size", 0.0))
            self._hand_basket_scanned = False
            self._hand_log(signal, "noted", **self._hand_state_fields(state))
            # 轻提示只出现一次；随后等手离开/松手再自动看一眼。
            self._hand_emit_prompt(S2_HAND_IN_01)
            return
        if kind == "basket_exit":
            self._hand_log(signal, "noted", **self._hand_state_fields(state))
            self._hand_scan_candidate("exit")
            return
        if kind == "open_palm":
            self._hand_log(signal, "noted", **self._hand_state_fields(state))
            self._hand_scan_candidate("open_palm")
            return
        if kind in ("near", "very_near", "approach", "retreat"):
            self._hand_log(signal, "noted", **self._hand_state_fields(state))
            if self._hand_basket_size and getattr(state, "palm_size", 0):
                if state.palm_size <= self._hand_basket_size * 0.90:
                    self._hand_scan_candidate("retreat")
            return
        self._hand_log(signal, "ignored", **self._hand_state_fields(state))

    def _hand_scan_candidate(self, reason: str) -> None:
        """手进入后 1.5 秒内松手/离开 → 延迟 300 ms 看一眼（每 8 秒一次）。"""
        if self._hand_basket_scanned or not self._hand_basket_entered_at:
            return
        now = time.monotonic()
        if now - self._hand_basket_entered_at > 1.5:
            self._hand_log(None, "scan_skipped", reason="too_long")
            return
        if self._vision_scanning:
            self._hand_log(None, "scan_skipped", reason="busy")
            return
        if (now - self._hand_scan_at) < 8.0:
            self._hand_log(None, "scan_skipped", reason="cooldown")
            return
        if self._hand_scan_count >= 6:
            self._hand_log(None, "scan_skipped", reason="max_per_stage")
            return
        self._hand_basket_scanned = True
        self._hand_scan_at = now
        self._hand_scan_count += 1
        self._hand_log(None, "scan_queued", reason=reason)
        self.scheduler.after("hand_scan", 300, self._fire_hand_scan)

    def _fire_hand_scan(self) -> None:
        if self._closed or self.machine.state not in self.HAND_STATES:
            return
        if self._vision_scanning:
            self._hand_log(None, "scan_skipped", reason="busy")
            return
        self.events.log("hand_vision_scan_triggered", stage_id="S2",
                        input_channel="hand", source="hand_vision")
        self.request_scan(channel="hand")

    def _hand_prompt_allowed(self) -> bool:
        now = time.monotonic()
        self._hand_prompt_times = [item for item in self._hand_prompt_times
                                   if now - item < 60.0]
        return (len(self._hand_prompt_times) < 3
                and self._hand_prompt_count < 6)

    def _hand_emit_prompt(self, prompt_id: str, ttl_ms: int = 2600) -> bool:
        if not self._hand_prompt_allowed():
            self._hand_log(None, "throttled", prompt_id=prompt_id)
            return False
        try:
            self.machine._emit_prompt(prompt_id)
        except Exception:
            return False
        self._hand_prompt_count += 1
        self._hand_prompt_times.append(time.monotonic())
        self.scheduler.after("hand_restore", int(ttl_ms),
                             self._restore_subtitle)
        return True

    def _hand_state_fields(self, state) -> Dict[str, str]:
        return {"zone": str(getattr(state, "zone", "") or ""),
                "motion": str(getattr(state, "motion", "") or ""),
                "proximity": str(getattr(state, "proximity", "") or "")}

    def _hand_log(self, signal, outcome: str, **fields) -> None:
        payload = {
            "signal": getattr(signal, "kind", "") if signal else "",
            "gesture": getattr(signal, "gesture", "") if signal else "",
            "zone": getattr(signal, "zone", "") if signal else "",
            "motion": fields.get("motion", ""),
            "proximity": fields.get("proximity", ""),
            "outcome": outcome,
            "source": "hand_vision",
        }
        payload.update({key: value for key, value in fields.items()
                        if key not in ("motion", "proximity")})
        try:
            self.events.log("hand_vision_signal", stage_id="S2", **payload)
        except Exception:
            pass

    # ------------------------------------------------------------ 状态回调
    def _on_state(self, state: Stage2State, reason: str) -> None:
        if self._closed:
            return
        last = self._last_state
        self._last_state = state
        self._set_hand_stage(state in self.HAND_STATES)
        if (self._touch_hand_action
                and state not in (Stage2State.S2_AFTER_ADD, Stage2State.S2_NONE)):
            self._cancel_touch_action(f"state:{state.value}")
        if state is Stage2State.S2_PAUSE and last is not Stage2State.S2_PAUSE:
            # stage2_pause 由状态机的 on_log 写出（含 from/reason）。
            self._save_progress("pause", finish=False)
        elif state is Stage2State.S2_TRANSITION and last is not Stage2State.S2_TRANSITION:
            self.events.log("stage2_transition", stage_id="S2", reason=reason,
                            items=list(self.machine.items))
            self.events.log("stage_end", stage_id="S2", reason="transition")
            self.events.stage_id = NEXT_STAGE_ID
            self.events.log("stage_start", stage_id=NEXT_STAGE_ID)
        elif state is Stage2State.S2_END and last is not Stage2State.S2_END:
            ended_stage = NEXT_STAGE_ID if last is Stage2State.S2_NEXT else "S2"
            reason_final = self.machine.ended_reason or reason
            self.events.log("stage2_end", stage_id="S2", reason=reason_final,
                            items=list(self.machine.items))
            self.events.log("stage_end", stage_id=ended_stage, reason=reason_final)
            self.events.log("session_end", stage_id=ended_stage,
                            reason=reason_final,
                            choices=len(self.session.choices),
                            prompt_count=self.session.prompt_count)
            self._save_progress(reason_final, finish=True, stage_id=ended_stage)

    def _localize_prompt(self, prompt):
        """任意物品的通用 prompt 在这里填入识别到的中文标签。"""
        if prompt.prompt_id == S2_CONFIRM_ITEM_01:
            label = self.machine.confirm_action or ""
            if label:
                subtitle = f"你放了{label}。对吗？"
                if len(subtitle) > 12:
                    subtitle = f"这是{label}吗？"[:12]
                return replace(prompt, subtitle=subtitle,
                               voice_text=f"你放了{label}，对吗？")
        elif prompt.prompt_id == S2_ITEM_ADDED_01:
            label = self.machine.last_added or ""
            if label:
                subtitle = f"{label}放进篮子啦"
                if len(subtitle) > 12:
                    subtitle = "放进篮子啦"
                return replace(prompt, subtitle=subtitle,
                               voice_text=f"{label}放进篮子啦。")
        return prompt

    def _on_prompt(self, prompt_id: str) -> None:
        if self._closed:
            return
        prompt = self._localize_prompt(get_prompt(prompt_id))
        if prompt_id not in TRANSIENT_PROMPTS:
            self._last_normal_prompt = prompt
        self._clear_highlight()
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        self.scheduler.cancel_all()
        self.applause.stop()

        self.events.log("stage2_prompt", prompt_id=prompt_id,
                        subtitle=prompt.subtitle,
                        animation=prompt.animation,
                        hand_action_id=prompt.hand_action_id,
                        options=list(prompt.options),
                        items=list(self.machine.items),
                        state=self.machine.state.value)
        self.session.record_prompt()

        # 1) 屏幕字幕/动画先出
        self._render(prompt)
        # 2) 语音后到；休息/停止不发声
        if getattr(self.voice, "is_busy", False):
            self.voice.stop("prompt_change")
        self.voice.speak_prompt(prompt)
        # 3) 机械手由同一条 prompt 触发（H05 / H08 / H09 / H10 / H11）
        self._dispatch_hand(prompt)
        self._dispatch_success_hand(prompt_id)
        # 4) 该 prompt 自己的计时器
        self._schedule_prompt_timer(prompt_id)

    def _on_machine_log(self, event: str, fields: dict) -> None:
        if self._closed:
            return
        self.events.log(event, **fields)
        if event == "stage2_basket_added":
            item = fields.get("item")
            if item:
                # 选择后指向道具所在桌面区域；桥接不支持时静默记录，
                # 绝不伪造动作，屏幕提示和图卡照常。
                self._point_at_item(str(item))

    def _point_at_item(self, item: str) -> None:
        if not self.pointing_enabled:
            return
        try:
            index = VISION_ITEMS.index(item)
        except ValueError:
            index = abs(hash(item)) % 3
        action_id = ("H02", "H03", "H04")[index % 3]
        prompt_id = self.machine.last_prompt_id
        cue = "团团指一指"
        self._hand_cue = cue
        try:
            self.ui.show_hand_cue(cue)
        except Exception:
            pass
        self.events.log("hand_cue", hand_action_id=action_id,
                        prompt_id=prompt_id, cue=cue)
        if not self.hand.perform(action_id, prompt_id,
                                 reason=f"point:{item}"):
            self.events.log("hand_unavailable", hand_action_id=action_id,
                            prompt_id=prompt_id,
                            reason="pointing_not_supported", target=item)

    # ------------------------------------------------------------ 屏幕/语音/手部
    def _render(self, prompt) -> None:
        try:
            self.ui.render(self._view(prompt))
        except Exception:
            pass

    def _view(self, prompt) -> View:
        state = self.machine.state
        title = prompt.title
        if state in (Stage2State.S2_PAUSE, Stage2State.S2_END):
            title = ""
        elif not title:
            title = "野餐篮放什么？"
        return View(
            state=state.value,
            prompt_id=prompt.prompt_id,
            title=title,
            subtitle=prompt.subtitle,
            animation=prompt.animation,
            choices=self.machine.choices_visible(),
            items=tuple(self.machine.items),
            simplified=self.machine.simplified(),
            show_comm_bar=self.machine.show_comm_bar(),
            show_help=self.machine.show_help(),
            show_no=self.machine.show_no(),
            show_rest=self.machine.show_rest(),
            show_stop=self.machine.show_stop(),
            show_restart=self.machine.show_restart(),
            asr_available=bool(getattr(self.asr, "available", False)),
            listening=self._listening,
            hand_cue=self._hand_cue,
            muted=bool(getattr(self.voice, "muted", False)),
            status=self.status(),
            highlight=self._highlight,
        )

    def _dispatch_hand(self, prompt) -> None:
        action_id = prompt.hand_action_id
        if not action_id:
            return
        if action_id == "H08":
            reason = "rest" if prompt.prompt_id == S2_REST_01 else "stop"
            self.hand.perform("H08", prompt.prompt_id, reason=reason)
            return
        if action_id != "H05":
            self.events.log("hand_rejected", hand_action_id=action_id,
                            prompt_id=prompt.prompt_id,
                            reason="not_in_stage2_whitelist")
            return
        self._pending_hand_prompt_id = prompt.prompt_id
        self._hand_cue = "团团张开手掌"
        try:
            self.ui.show_hand_cue(self._hand_cue)
        except Exception:
            pass
        self.events.log("hand_cue", hand_action_id="H05",
                        prompt_id=prompt.prompt_id)
        self.scheduler.after("hand_cue",
                             int(self.stage_cfg.get("hand_cue_ms", 600)),
                             self._fire_open_palm)

    def _fire_open_palm(self) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        prompt_id = self._pending_hand_prompt_id
        self._pending_hand_prompt_id = None
        self.hand.perform("H05", prompt_id, reason="help")

    # ------------------------------------------------ 成功/未选择的手部互动
    def _dispatch_success_hand(self, prompt_id: str) -> None:
        """按篮子里的道具数量触发成功互动；先不放时触发碰拳。"""
        if prompt_id in ITEM_PROMPTS.values() or prompt_id == S2_ITEM_ADDED_01:
            count = len(self.machine.items)
            if count == 1:
                # 第一件道具：随机奖励手势（默认池只含 H10，保持兼容），
                # 再配 5 秒低音量掌声；硬件不支持时按降级链记录。
                self._dispatch_reward(prompt_id, reason="first_item")
                self.scheduler.after(
                    "success_applause", 800,
                    lambda: self.applause.play(
                        int(self.stage_cfg.get("success_applause_ms", 5000))))
            elif count >= 2:
                # 第二件道具：击掌邀请，触觉确认后再给掌声。
                self._cue_and_perform("和团团击个掌", "H09",
                                      prompt_id, reason="second_item",
                                      touch_action="high_five")
        elif prompt_id == S2_NONE_01:
            # 孩子选择「先不放」：团团主动邀请碰拳，不强求接触。
            self._cue_and_perform("和团团碰碰拳", "H11",
                                  prompt_id, reason="none",
                                  touch_action="fist_bump")

    def _dispatch_reward(self, prompt_id: str, reason: str,
                         fallback_action: str = "H10") -> None:
        supported = getattr(self.hand, "supported_actions", None)
        choice = self.rewards.choose(
            "S2", supported=supported, screen_actions=SCREEN_CUES, reason=reason)
        action_id = choice.action_id if choice is not None else fallback_action
        cue = choice.cue if choice is not None else "团团比个 OK"
        touch_action = choice.touch_action if choice is not None else None
        self._cue_and_perform(cue, action_id, prompt_id, reason=reason,
                              touch_action=touch_action)

    def _cue_and_perform(self, cue: str, action_id: str, prompt_id: str,
                         reason: str, touch_action: Optional[str] = None) -> None:
        self._hand_cue = cue
        try:
            self.ui.show_hand_cue(cue)
        except Exception:
            pass
        self.events.log("hand_cue", hand_action_id=action_id,
                        prompt_id=prompt_id)
        self.scheduler.after(
            f"hand_{action_id}",
            int(self.stage_cfg.get("hand_cue_ms", 600)),
            lambda: self._fire_success_hand(action_id, prompt_id, reason,
                                            touch_action))

    def _fire_success_hand(self, action_id: str, prompt_id: str, reason: str,
                           touch_action: Optional[str]) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        if touch_action:
            self._touch_hand_action = touch_action
        ok = self.hand.perform(action_id, prompt_id, reason=reason)
        if not ok and touch_action:
            self._touch_hand_action = None

    def _cancel_touch_action(self, reason: str) -> None:
        if not self._touch_hand_action:
            return
        action = self._touch_hand_action
        self._touch_hand_action = None
        self.applause.stop()
        self.events.log("stage2_touch_cancelled", bridge_action=action,
                        reason=reason)
        self.hand.safe_rest("touch_cancel", reason=reason)
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass

    def on_touch_detected(self, payload: Optional[dict] = None) -> None:
        """桥接触觉确认：击掌给掌声，碰拳只记录，不额外加奖励音效。"""
        if self._closed:
            return
        payload = payload or {}
        action = payload.get("action") or self._touch_hand_action
        if self._touch_hand_action is None or action != self._touch_hand_action:
            return
        self._touch_hand_action = None
        self.events.log("touch_detected",
                        hand_action_id="H09" if action == "high_five" else "H11",
                        bridge_action=action,
                        fingers=payload.get("fingers"),
                        peak=payload.get("peak"),
                        duration_ms=payload.get("duration_ms"),
                        virtual=False)
        if action == "high_five":
            self.events.log("stage2_highfive_success", stage_id="S2")
            self.applause.play(int(self.stage_cfg.get("highfive_hold_ms", 5000)))
            cue = "击掌成功！"
        else:
            self.events.log("stage2_fist_bump_success", stage_id="S2")
            cue = "碰拳成功！"
        self._hand_cue = cue
        try:
            self.ui.show_hand_cue(cue)
        except Exception:
            pass
        self.scheduler.after("touch_cue_clear", 1500, self._clear_touch_cue)

    def on_hand_result(self, result: str) -> None:
        """长触觉动作结束：超时/不可用都静默回退，不出现失败提示。"""
        if self._closed:
            return
        action = self._touch_hand_action
        if action is None:
            return
        self._touch_hand_action = None
        self.events.log("stage2_touch_result", bridge_action=action,
                        result=result)
        if result == "timeout":
            self.hand.safe_rest("touch_timeout", reason=f"{action}_timeout")
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass

    def _clear_touch_cue(self) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass

    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        if prompt_id == S2_TRANSITION_01:
            self.scheduler.after(
                "transition",
                int(self.stage_cfg.get("transition_ms", 2600)),
                self.machine.transition_done)
        elif prompt_id in (S2_ASR_RETRY_01, S2_VISION_FALLBACK_01, S2_ALREADY_01):
            self.scheduler.after(
                "transient_restore",
                int(self.stage_cfg.get("asr_retry_ms", 2600)),
                self._restore_subtitle)

    def _restore_subtitle(self) -> None:
        if self._last_normal_prompt is None:
            return
        if self.machine.state in (Stage2State.S2_PAUSE, Stage2State.S2_END):
            return
        self._render(self._last_normal_prompt)

    def _show_listening(self, text: str, clear_ms: int = 0) -> None:
        self._listening = text
        try:
            self.ui.set_listening(text)
        except Exception:
            pass
        self.scheduler.cancel("listen_clear")
        if clear_ms:
            self.scheduler.after("listen_clear", clear_ms,
                                 lambda: self._show_listening(""))

    def _highlight_choice(self, choice_id: str) -> None:
        self._highlight = choice_id
        try:
            self.ui.highlight_choice(choice_id)
        except Exception:
            pass
        self.scheduler.cancel("highlight")
        self.scheduler.after("highlight", 2500, self._clear_highlight_ui)

    def _clear_highlight_ui(self) -> None:
        self._highlight = None
        try:
            self.ui.clear_highlight()
        except Exception:
            pass

    def _clear_highlight(self) -> None:
        self.scheduler.cancel("highlight")
        if self._highlight is not None:
            self._highlight = None
            try:
                self.ui.clear_highlight()
            except Exception:
                pass

    # ------------------------------------------------------------ 状态/日志
    def status(self) -> Dict[str, str]:
        hand = "已连接" if getattr(self.hand, "available", False) else "未连接"
        voice = {
            "xfyun": "讯飞", "system": "系统语音", "silent": "静音",
            "off": "关", "injected": "配音",
        }.get(getattr(self.voice, "provider", "off"),
              str(getattr(self.voice, "provider", "")))
        if getattr(self.voice, "muted", False):
            voice = "静音"
        mic = "可用" if getattr(self.asr, "available", False) else "关"
        camera = "识别" if getattr(self.vision, "available", False) else "关"
        if not self.hand_hints_on():
            hand_hints = "关"
        elif getattr(self.hand_runtime, "available", False):
            hand_hints = "开"
        else:
            hand_hints = "不可用"
        return {
            "hand": hand,
            "voice": voice,
            "mic": mic,
            "camera": camera,
            "hand_hints": hand_hints,
            "state": self.machine.state.value,
        }

    def log_text(self, limit: Optional[int] = None) -> str:
        limit = int(limit or cfg_get(self.cfg, "logging.max_view_lines", 300))
        self.events.log("log_viewed", stage_id=self.machine.stage_id)
        return self.events.as_text(limit)

    def clear_logs(self) -> int:
        count = self.events.clear()
        self.events.log("log_cleared", stage_id=self.machine.stage_id, count=count)
        return count

    def _save_progress(self, reason: str, finish: bool,
                       stage_id: Optional[str] = None) -> None:
        path = cfg_get(self.cfg, "logging.progress_path", "logs/progress_stage2.json")
        stage_id = stage_id or self.machine.stage_id
        if finish:
            self.session.finish(reason, stage_id)
        else:
            self.session.last_stage = stage_id
        try:
            self.session.save(path)
            self.events.log("progress_saved", stage_id=stage_id,
                            reason=reason, ended=bool(finish), path=str(path),
                            items=list(self.machine.items))
        except Exception as exc:
            self.events.log("progress_saved", stage_id=stage_id,
                            reason=reason, ended=bool(finish),
                            error=type(exc).__name__)

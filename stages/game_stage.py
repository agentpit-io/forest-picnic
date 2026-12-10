"""阶段三~六共用多模态控制器。

一条 prompt_id 同时驱动：屏幕字幕/动画 → 团团语音 → 机械手动作 → 等待儿童输入
（V2 SY-01）。阶段子类只负责：
- `_localize_prompt`：把台词里的目标/物品/区域填成中文；
- `_resolve_hand_action`：按回合/区域决定 H02/H03/H04 等动作；
- `_schedule_prompt_timer`：本阶段的自动转场与提示恢复；
- `_vision_choice` / `propose_vision` / `apply_vision`：视觉动作如何进入状态机；
- `_on_choice_accepted` / `_after_start`：记录故事状态与奖励节点。

安全与降级：
- 停止 > 休息 > 不要 > 奖励；休息/停止立即静音、掐断掌声、H08；
- 触摸等待期间只接受停止/休息，其他输入先取消触摸并 H08；
- 视觉低置信度只记录降级，不改变状态；中置信度先出“是这个吗？”；
- 无摄像头/无凭据/无机械手时静默降级，图卡路径照常。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Optional, Tuple

from core.config import get as cfg_get
from core.events import StageEventLog
from core.prompts import Prompt
from core.session import Session
from services.applause import ApplausePlayer
from services.reward_gestures import (
    BRIDGE_ACTIONS,
    SCREEN_CUES,
    RewardGesturePicker,
    TOUCH_ACTIONS,
)
from services.vision_actions import (
    ActionDebouncer,
    VisionActionRecognizer,
    VisionActionResult,
    action_region_choice,
)


@dataclass(frozen=True)
class GameView:
    stage_id: str
    state: str
    prompt_id: str
    title: str
    subtitle: str
    animation: str
    scene: str
    choices: Tuple[str, ...] = ()
    items: Tuple[str, ...] = ()
    placed: Tuple[str, ...] = ()
    highlight: Optional[str] = None
    simplified: bool = False
    show_comm_bar: bool = True
    show_help: bool = False
    show_no: bool = False
    show_rest: bool = False
    show_stop: bool = False
    show_restart: bool = False
    show_replay: bool = True
    asr_available: bool = False
    listening: str = ""
    hand_cue: str = ""
    muted: bool = False
    calm: bool = False
    summary: Dict[str, Any] = field(default_factory=dict)
    extension: Optional[Dict[str, Any]] = None
    status: Dict[str, str] = field(default_factory=dict)


class GameStageController:
    stage_id = "SX"
    cfg_key = "stage"
    title_default = ""
    scene_default = "map"
    CLARIFY_PROMPT_ID: Optional[str] = None
    TRANSIENT_PROMPTS: Tuple[str, ...] = ()

    def __init__(self, machine, ui, voice, hand, events: StageEventLog,
                 scheduler, session: Session, config: dict,
                 rewards: Optional[RewardGesturePicker] = None,
                 asr=None, vision=None, vision_actions=None,
                 applause: Optional[ApplausePlayer] = None,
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
        self.vision_actions = vision_actions
        self.session_factory = session_factory or Session.new

        self.stage_cfg = config.get(self.cfg_key, {}) or {}
        self.vision_cfg = self.stage_cfg.get("vision_actions", {}) or {}
        reward_cfg = config.get("reward_gestures", {}) or {}
        self.rewards = rewards or RewardGesturePicker(reward_cfg, events=events)
        self.applause = applause or ApplausePlayer(self.stage_cfg, events=events)

        self._started = False
        self._closed = False
        self._last_state = machine.IDLE
        self._last_normal_prompt: Optional[Prompt] = None
        self._hand_cue = ""
        self._pending_hand_prompt_id: Optional[str] = None
        self._listening = ""
        self._asr_busy = False
        self._highlight: Optional[str] = None
        self._touch_hand_action: Optional[str] = None
        self._vision_scanning = False
        self._pending_vision: Optional[VisionActionResult] = None
        self._override_choices: Optional[Tuple[str, ...]] = None
        self._recent_choice: Optional[Tuple[str, str, float]] = None
        self._explore_started = 0.0
        # 手部关键点：只做提前量/加分，永不单独推进状态机。
        self.hand_runtime = hand_runtime
        self._hand_prompt_count = 0
        self._hand_prompt_times: list = []
        self._hand_rearm_at = 0.0
        self._last_hand_signal: Optional[str] = None
        debounce_hits = int(self.vision_cfg.get("debounce_hits", 2))
        self.debouncer = ActionDebouncer(debounce_hits)

        machine.on_state = self._on_state
        machine.on_prompt = self._on_prompt
        machine.on_log = self._on_machine_log

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if self._started:
            return False
        self._started = True
        self.events.log("session_start", stage_id=self.stage_id,
                        voice_profile_id="tuantuan_zh_cn_v1",
                        hand_enabled=bool(getattr(self.hand, "enabled", False)),
                        asr_available=bool(getattr(self.asr, "available", False)),
                        vision_available=bool(
                            getattr(self.vision_actions, "available", False)))
        self.events.log(f"{self.log_prefix}_start", stage_id=self.stage_id)
        self.events.log("stage_start", stage_id=self.stage_id)
        self._explore_started = time.monotonic()
        try:
            self.voice.prefetch(list(self.prompt_table().values()))
        except Exception:
            pass
        ok = self.machine.start()
        self._set_hand_runtime_active(True)
        self._after_start()
        return ok

    def prompt_table(self) -> Dict[str, Prompt]:
        return {}

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._set_hand_runtime_active(False)
        try:
            self.scheduler.cancel_all()
        except Exception:
            pass
        try:
            self.hand.safe_rest("app_close", reason="app_close")
        except Exception:
            pass
        if not self.machine.is_ended():
            self._save_progress("app_close", finish=False)
        self.events.log("app_close", stage_id=self.stage_id)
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
        for service in (self.vision, self.vision_actions):
            try:
                if service is not None:
                    service.close()
            except Exception:
                pass

    # ------------------------------------------------------------ 儿童输入
    def choose(self, choice: str, channel: str = "touch") -> bool:
        if self._closed or not choice:
            return False
        current_prompt = self.machine.last_normal_prompt_id or ""
        # 触摸等待期间只接受停止/休息；其他输入先取消触摸并安全归位。
        if self._touch_hand_action and choice not in ("stop", "rest"):
            self._cancel_touch_action(f"choice:{choice}")
        # 中置信度视觉确认卡：是/换一个由控制器先处理。
        if self._pending_vision is not None:
            if choice == "yes":
                result = self._pending_vision
                self._pending_vision = None
                ok = self._apply_vision(result, source="vision_confirmed")
                self._finish_choice(choice, channel, current_prompt, ok)
                return ok
            if choice == "change":
                self._pending_vision = None
                self.events.log(f"{self.log_prefix}_vision_result",
                                result="changed", source="confirm")
                return self.machine.choose("change")

        if choice == "rest":
            ok = self.rest(reason="child" if channel == "touch" else channel,
                           channel=channel)
        elif choice == "stop":
            ok = self.stop(reason="child" if channel == "touch" else channel,
                           channel=channel)
        else:
            ok = bool(self.machine.choose(choice))
            if ok and choice == "found":
                self.request_scan(channel=channel)
        self._finish_choice(choice, channel, current_prompt, ok)
        return ok

    def _finish_choice(self, choice: str, channel: str, prompt_id: str,
                       ok: bool) -> None:
        self.events.log(f"{self.log_prefix}_choice", choice_id=choice,
                        input_channel=channel, prompt_id=prompt_id,
                        result="accepted" if ok else "ignored",
                        state=self.machine.state.value)
        if ok:
            self.session.record_choice(choice, channel, prompt_id)
            self.machine.choice_count += 1
            if self._conflict_relevant(choice):
                self._recent_choice = (choice, channel, time.monotonic())
            self._clear_highlight()
            self._override_choices = None
            self._on_choice_accepted(choice, channel)

    def _conflict_relevant(self, choice: str) -> bool:
        """只有“物品/区域/轮次”这类语义选择才参与视觉冲突确认。"""
        return True

    def _on_choice_accepted(self, choice: str, channel: str) -> None:
        """子类记录故事状态 / 触发奖励。"""

    def _after_start(self) -> None:
        """子类在启动后触发一次奖励或自动转场。"""

    def rest(self, reason: str = "child", channel: str = "touch") -> bool:
        self.voice.stop("rest")
        self.applause.stop()
        self._cancel_touch_action("rest")
        return bool(self.machine.rest(reason))

    def stop(self, reason: str = "child", channel: str = "touch") -> bool:
        if self.machine.is_ended():
            return False
        self.voice.stop("stop")
        self.applause.stop()
        self._cancel_touch_action("stop")
        return bool(self.machine.stop(reason))

    def restart(self) -> bool:
        if not self.machine.show_restart():
            return False
        self.voice.stop("restart")
        self.applause.stop()
        self.hand.safe_rest("restart", reason="restart")
        if not self.machine.is_ended():
            self._save_progress("restart", finish=False)
        new_session = self.session_factory()
        self.session = new_session
        self.events.session_id = new_session.session_id
        self.events.stage_id = self.stage_id
        self.events.log("restart", stage_id=self.stage_id)
        self.events.log("session_start", stage_id=self.stage_id,
                        voice_profile_id="tuantuan_zh_cn_v1")
        self.events.log(f"{self.log_prefix}_start", stage_id=self.stage_id,
                        restart=True)
        self.events.log("stage_start", stage_id=self.stage_id)
        self._last_normal_prompt = None
        self._pending_vision = None
        self._override_choices = None
        self._hand_prompt_count = 0
        self._hand_prompt_times.clear()
        self._hand_rearm_at = 0.0
        self.debouncer.reset()
        self.rewards.reset_stage(self.stage_id)
        return bool(self.machine.restart())

    def set_muted(self, muted: bool) -> None:
        self.voice.set_muted(bool(muted))
        try:
            self.ui.set_muted(bool(muted))
        except Exception:
            pass

    def repeat(self) -> bool:
        prompt = self._last_normal_prompt
        if prompt is None:
            return False
        self.events.log("prompt_repeated", stage_id=self.stage_id,
                        prompt_id=prompt.prompt_id)
        self.voice.stop("repeat")
        self.voice.speak_prompt(prompt, force=True)
        try:
            self.ui.flash_subtitle()
        except Exception:
            pass
        return True

    # ------------------------------------------------------------ 按键说话
    def begin_listening(self) -> bool:
        if self._asr_busy or self.machine.state not in self.machine.ACTIVE_STATES:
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
        intent = self._map_intent(decision.intent)
        if decision.bucket == "low":
            if (decision.is_high_priority
                    and decision.confidence >= getattr(self.asr, "medium", 0.5)):
                self.choose(intent, channel="asr")
            else:
                self.machine.asr_retry()
            return
        if decision.is_high_priority:
            self.choose(intent, channel="asr")
            return
        if decision.bucket == "medium":
            self.events.log("asr_medium_confidence", intent=intent,
                            confidence=round(decision.confidence, 2))
            ok = self.choose(intent, channel="asr")
            if not ok:
                self.machine.asr_retry()
            return
        if not self.choose(intent, channel="asr"):
            self.machine.asr_retry()

    def _map_intent(self, intent: str) -> str:
        return intent

    # ------------------------------------------------------------ 视觉动作
    def request_scan(self, channel: str = "touch") -> bool:
        """显式请求一次动作/道具识别；同步返回是否已发起。"""
        recognizer = self.vision_actions
        if recognizer is None or not getattr(recognizer, "available", False):
            self.events.log(f"{self.log_prefix}_vision_result",
                            result="unavailable", reason="not_available",
                            input_channel=channel)
            return False
        if self._vision_scanning:
            return True
        self._vision_scanning = True
        self.events.log(f"{self.log_prefix}_scan_requested",
                        stage_id=self.stage_id, input_channel=channel,
                        vision_available=True)

        def run() -> None:
            result = None
            try:
                result = recognizer.detect_once()
            except Exception as exc:
                self.events.log(f"{self.log_prefix}_vision_result",
                                result="unavailable", reason="scan",
                                error=type(exc).__name__)
            finally:
                self._vision_scanning = False
            if result is not None:
                ready = getattr(self.ui, "vision_ready", None)
                if ready is not None:
                    try:
                        ready.emit(result)
                    except RuntimeError:
                        pass

        threading.Thread(target=run, name=f"{self.log_prefix}-vision",
                         daemon=True).start()
        return True

    def on_vision_action(self, result: Optional[VisionActionResult]) -> None:
        if self._closed or result is None:
            return
        if self.machine.state not in self.machine.ACTIVE_STATES:
            self._log_vision(result, "ignored", reason="state")
            return
        if result.bucket == "low" or result.action in ("none", "uncertain", ""):
            self._log_vision(result, "fallback",
                             reason="low_confidence" if result.bucket == "low"
                             else "no_action")
            return
        stable = self.debouncer.feed(result)
        if stable is None:
            self._log_vision(result, "debounced",
                             count=self.debouncer.count)
            return
        choice = self._vision_choice(stable)
        if not choice:
            self._log_vision(stable, "ignored", reason="not_mapped")
            return

        # 和最近的触摸/语音选择冲突时，不猜：温和确认并给出两张图卡。
        recent = self._recent_choice
        window = float(self.vision_cfg.get("conflict_window_s", 6.0))
        if (recent is not None and recent[0] != choice
                and recent[1] in ("touch", "asr")
                and (time.monotonic() - recent[2]) <= window
                and self._can_clarify(recent[0], choice)):
            self._log_vision(stable, "conflict", choice=choice,
                             other=recent[0], channel=recent[1])
            self._show_clarify(recent[0], choice)
            self.debouncer.reset()
            return

        if stable.high_confidence:
            self._log_vision(stable, "applied", choice=choice,
                             source="vision_high")
            self._apply_vision(stable, source="vision_high")
            self.debouncer.reset()
            return
        # 中置信度：先出“是这个吗？”，不直接改状态。
        self._pending_vision = stable
        self._log_vision(stable, "confirm", choice=choice,
                         confidence=round(stable.confidence, 2))
        self._propose_vision(stable, choice)
        self.debouncer.reset()

    def _vision_choice(self, result: VisionActionResult) -> Optional[str]:
        return None

    def _propose_vision(self, result: VisionActionResult, choice: str) -> bool:
        return False

    def _apply_vision(self, result: VisionActionResult, source: str) -> bool:
        return False

    # ------------------------------------------------------------ 手部关键点
    def attach_hand_runtime(self, runtime) -> None:
        """注入采样运行时；None/关闭时所有手部逻辑完全静默。"""
        self.hand_runtime = runtime

    def _set_hand_runtime_active(self, active: bool) -> None:
        if self.hand_runtime is None:
            return
        try:
            self.hand_runtime.set_stage(
                self.stage_id, bool(active and self.hand_hints_on()))
        except Exception:
            pass

    def hand_hints_on(self) -> bool:
        runtime = self.hand_runtime
        return bool(runtime is not None
                    and getattr(runtime, "enabled", False)
                    and self._hand_hints_consented())

    def _hand_hints_consented(self) -> bool:
        return bool(cfg_get(self.cfg, "parent_mode.hand_hints_enabled", False)
                    and cfg_get(self.cfg, "hand_vision.enabled", False))

    def on_hand_state(self, state) -> None:
        """UI 定时器从 runtime 缓存读到的稳定状态；只处理边沿信号。"""
        if self._closed or not self.hand_hints_on():
            return
        if state is None or not getattr(state, "available", False):
            return
        if not getattr(state, "seen", False):
            return
        if getattr(state, "ambiguous", False):
            self._hand_log(None, "ambiguous", zone=getattr(state, "zone", ""))
            return
        if self.machine.state not in self.machine.ACTIVE_STATES:
            return
        if time.monotonic() < self._hand_rearm_at:
            return
        for signal in getattr(state, "signals", ()) or ():
            kind = getattr(signal, "kind", "")
            if kind in ("present", "absent", "zone"):
                continue
            self._last_hand_signal = kind
            self._handle_hand_signal(signal, state)

    def _handle_hand_signal(self, signal, state) -> None:
        """子类覆写；默认什么也不做（手部永不单独推进）。"""

    def _hand_prompt_allowed(self) -> bool:
        """每阶段最多 6 次、每分钟最多 3 次语音/字幕提示。"""
        now = time.monotonic()
        self._hand_prompt_times = [item for item in self._hand_prompt_times
                                   if now - item < 60.0]
        if len(self._hand_prompt_times) >= 3:
            return False
        if self._hand_prompt_count >= 6:
            return False
        return True

    def _hand_emit_prompt(self, prompt_id: str, ttl_ms: int = 2600) -> bool:
        """发一条临时提示，不改状态机；超限只记录不发声。"""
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

    def _hand_show_cue(self, text: str, ttl_ms: int = 2600) -> None:
        """屏幕轻提示（不算语音提示，不占限额），到时自动撤回。"""
        self._hand_cue = text
        try:
            self.ui.show_hand_cue(text)
        except Exception:
            pass
        self.scheduler.cancel("hand_cue_clear")
        self.scheduler.after("hand_cue_clear", int(ttl_ms),
                             self._clear_hand_cue_safe)

    def _clear_hand_cue_safe(self) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass

    def _hand_log(self, signal, outcome: str, **fields) -> None:
        """日志只写手势/区域/动作/远近；绝不写坐标、关键点或画面。"""
        payload = {
            "signal": getattr(signal, "kind", "") if signal else "",
            "gesture": getattr(signal, "gesture", "") if signal else "",
            "zone": getattr(signal, "zone", "") if signal else "",
            "motion": "",
            "proximity": "",
            "confidence_bucket": "",
            "outcome": outcome,
            "source": "hand_vision",
        }
        try:
            primary = getattr(signal, "confidence", 0.0) if signal else 0.0
            if primary:
                payload["confidence_bucket"] = ("high" if primary >= 0.80
                                                else "medium")
        except Exception:
            pass
        payload.update(fields)
        try:
            self.events.log("hand_vision_signal", stage_id=self.stage_id,
                            **payload)
        except Exception:
            pass

    def _reset_hand_rules(self, reason: str = "") -> None:
        runtime = self.hand_runtime
        if runtime is None:
            return
        try:
            runtime.judge.reset(keep_baseline=True)
        except Exception:
            pass
        self._hand_rearm_at = time.monotonic() + 0.5

    def _hand_state_fields(self, state) -> Dict[str, str]:
        return {
            "zone": str(getattr(state, "zone", "") or ""),
            "motion": str(getattr(state, "motion", "") or ""),
            "proximity": str(getattr(state, "proximity", "") or ""),
        }

    def _can_clarify(self, a: str, b: str) -> bool:
        if not self.CLARIFY_PROMPT_ID or a == b:
            return False
        from ui.cards import LABELS
        return a in LABELS and b in LABELS

    def _show_clarify(self, option_a: str, option_b: str) -> None:
        if not self.CLARIFY_PROMPT_ID:
            return
        self._override_choices = (option_a, option_b)
        self.events.log(f"{self.log_prefix}_clarify",
                        stage_id=self.stage_id,
                        options=[option_a, option_b])
        # 状态机只负责发同一条 prompt；选项由控制器覆盖。
        self._emit_clarify_prompt()

    def _emit_clarify_prompt(self) -> None:
        """子类实现：发出本阶段的 CLARIFY prompt。"""
        if self.CLARIFY_PROMPT_ID:
            self.machine._emit_prompt(self.CLARIFY_PROMPT_ID)

    def _log_vision(self, result: VisionActionResult, outcome: str,
                    **fields) -> None:
        payload = {
            "result": outcome,
            "action": result.action,
            "region": result.region,
            "item": result.item or "",
            "confidence": round(float(result.confidence), 2),
            "bucket": result.bucket,
            "source": "vision_actions",
        }
        payload.update(fields)
        self.events.log(f"{self.log_prefix}_vision_result", **payload)

    # ------------------------------------------------------------ 安全
    def on_safety_event(self, active: bool, detail: str = "") -> None:
        """儿童手进入机械手安全区：立即暂停机械手（不推断身份）。"""
        if active:
            self.events.log("safety_pause", stage_id=self.stage_id,
                            reason=detail or "hand_near_safe_zone")
            self._cancel_touch_action("safety")
            try:
                self.hand.safe_rest("safety", reason="hand_safe_zone")
            except Exception:
                pass
        else:
            self.events.log("safety_resume", stage_id=self.stage_id)

    # ------------------------------------------------------------ 状态回调
    def _on_state(self, state, reason: str) -> None:
        if self._closed:
            return
        last = self._last_state
        self._last_state = state
        self._set_hand_runtime_active(state in self.machine.ACTIVE_STATES)
        if self._touch_hand_action and state is not last:
            self._cancel_touch_action(f"state:{state.value}")
        if state is self.machine.PAUSE and last is not self.machine.PAUSE:
            self._save_progress("pause", finish=False)
        elif state is self.machine.END and last is not self.machine.END:
            reason_final = self.machine.ended_reason or reason
            self.events.log(f"{self.log_prefix}_end", stage_id=self.stage_id,
                            reason=reason_final)
            self.events.log("stage_end", stage_id=self.stage_id,
                            reason=reason_final)
            self.events.log("session_end", stage_id=self.stage_id,
                            reason=reason_final,
                            choices=len(self.session.choices),
                            prompt_count=self.session.prompt_count)
            self._save_progress(reason_final, finish=True)

    def _on_prompt(self, prompt_id: str) -> None:
        if self._closed:
            return
        prompt = self._localize_prompt(self._get_prompt(prompt_id))
        if prompt_id not in self.TRANSIENT_PROMPTS:
            self._last_normal_prompt = prompt
        if prompt_id != self.CLARIFY_PROMPT_ID:
            self._override_choices = None
        self._clear_highlight()
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        self.scheduler.cancel_all()
        self.applause.stop()

        self.events.log(f"{self.log_prefix}_prompt", prompt_id=prompt_id,
                        subtitle=prompt.subtitle,
                        animation=prompt.animation,
                        hand_action_id=prompt.hand_action_id,
                        options=list(self._view_choices(prompt)),
                        state=self.machine.state.value)
        self.session.record_prompt()

        # 1) 屏幕先出；2) 语音；3) 同一 prompt 驱动机械手。
        self._render(prompt)
        if getattr(self.voice, "is_busy", False):
            self.voice.stop("prompt_change")
        self.voice.speak_prompt(prompt)
        self._dispatch_hand(prompt)
        self._schedule_prompt_timer(prompt_id)

    def _localize_prompt(self, prompt: Prompt) -> Prompt:
        return prompt

    def _get_prompt(self, prompt_id: str) -> Prompt:
        return self.prompt_table()[prompt_id]

    def _on_machine_log(self, event: str, fields: dict) -> None:
        if self._closed:
            return
        self.events.log(event, **fields)

    # ------------------------------------------------------------ 屏幕
    def _render(self, prompt: Prompt) -> None:
        try:
            self.ui.render(self._view(prompt))
        except Exception:
            pass

    def _view_choices(self, prompt: Prompt) -> Tuple[str, ...]:
        if self._override_choices is not None:
            return self._override_choices
        return tuple(self.machine.choices_visible())

    def _view_items(self) -> Tuple[str, ...]:
        return ()

    def _view_placed(self) -> Tuple[str, ...]:
        return ()

    def _view_extension(self) -> Optional[Dict[str, Any]]:
        return None

    def _view(self, prompt: Prompt) -> GameView:
        state = self.machine.state
        title = prompt.title
        if state in (self.machine.PAUSE, self.machine.END):
            title = ""
        elif not title:
            title = self.title_default
        return GameView(
            stage_id=self.stage_id,
            state=state.value,
            prompt_id=prompt.prompt_id,
            title=title,
            subtitle=prompt.subtitle,
            animation=prompt.animation,
            scene=self._scene_for(prompt),
            choices=self._view_choices(prompt),
            items=self._view_items(),
            placed=self._view_placed(),
            highlight=self._highlight,
            simplified=self.machine.simplified(),
            show_comm_bar=self.machine.show_comm_bar(),
            show_help=self.machine.show_help(),
            show_no=self.machine.show_no(),
            show_rest=self.machine.show_rest(),
            show_stop=self.machine.show_stop(),
            show_restart=self.machine.show_restart(),
            show_replay=state not in (self.machine.PAUSE, self.machine.END),
            asr_available=bool(getattr(self.asr, "available", False)),
            listening=self._listening,
            hand_cue=self._hand_cue,
            muted=bool(getattr(self.voice, "muted", False)),
            calm=state is self.machine.PAUSE,
            summary=self.session.game_summary(),
            extension=self._view_extension(),
            status=self.status(),
        )

    def _scene_for(self, prompt: Prompt) -> str:
        return prompt.animation or self.scene_default

    # ------------------------------------------------------------ 机械手
    def _resolve_hand_action(self, prompt: Prompt) -> Optional[str]:
        return prompt.hand_action_id

    def _dispatch_hand(self, prompt: Prompt) -> None:
        action_id = self._resolve_hand_action(prompt)
        if not action_id:
            return
        if action_id == "H08":
            reason = "rest" if self.machine.state is self.machine.PAUSE else "stop"
            self.hand.perform("H08", prompt.prompt_id, reason=reason)
            return
        if action_id not in BRIDGE_ACTIONS:
            self.events.log("hand_rejected", hand_action_id=action_id,
                            prompt_id=prompt.prompt_id,
                            reason="not_in_whitelist")
            return
        if action_id == "T02" and not bool(cfg_get(
                self.cfg, "parent_mode.touch_enabled", False)):
            # 实体触摸必须由成人显式开启且实机安全验证；否则只保留屏幕路径。
            self.events.log("hand_unavailable", hand_action_id="T02",
                            prompt_id=prompt.prompt_id,
                            reason="parent_touch_disabled")
            return
        touch_action = TOUCH_ACTIONS.get(action_id)
        cue = SCREEN_CUES.get(action_id, "")
        if action_id in ("H02", "H03", "H04"):
            cue = self._point_cue()
        self._cue_and_perform(cue, action_id, prompt.prompt_id,
                              reason="prompt", touch_action=touch_action)

    def _point_cue(self) -> str:
        return "团团指一指"

    def _cue_and_perform(self, cue: str, action_id: str, prompt_id: Optional[str],
                         reason: str,
                         touch_action: Optional[str] = None) -> None:
        self._hand_cue = cue
        try:
            self.ui.show_hand_cue(cue)
        except Exception:
            pass
        self.events.log("hand_cue", hand_action_id=action_id,
                        prompt_id=prompt_id, cue=cue, reason=reason)
        delay = int(self.stage_cfg.get("hand_cue_ms", 600))
        self.scheduler.after(
            f"hand_{action_id}", delay,
            lambda: self._fire_hand(action_id, prompt_id, reason,
                                    touch_action))

    def _fire_hand(self, action_id: str, prompt_id: Optional[str], reason: str,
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
            self.events.log("hand_unavailable", hand_action_id=action_id,
                            prompt_id=prompt_id, reason="touch_unavailable")

    # ------------------------------------------------------------ 奖励手势
    def _dispatch_reward(self, reason: str,
                         prompt_id: Optional[str] = None) -> None:
        supported = getattr(self.hand, "supported_actions", None)
        choice = self.rewards.choose(
            self.stage_id, supported=supported,
            screen_actions=SCREEN_CUES.keys(), reason=reason)
        if choice is None:
            return
        prompt_id = prompt_id or self.machine.last_prompt_id
        self._cue_and_perform(choice.cue, choice.action_id, prompt_id,
                              reason=f"reward:{reason}",
                              touch_action=choice.touch_action)
        self.events.log(f"{self.log_prefix}_reward_gesture",
                        stage_id=self.stage_id,
                        hand_action_id=choice.action_id,
                        fallback_from=choice.fallback_from,
                        reason=reason)

    # ------------------------------------------------------------ 触摸
    def on_touch_detected(self, payload: Optional[dict] = None) -> None:
        if self._closed:
            return
        payload = payload or {}
        action = payload.get("action") or self._touch_hand_action
        if self._touch_hand_action is None or action != self._touch_hand_action:
            return
        self._touch_hand_action = None
        self.events.log("touch_detected", stage_id=self.stage_id,
                        bridge_action=action,
                        fingers=payload.get("fingers"),
                        peak=payload.get("peak"),
                        duration_ms=payload.get("duration_ms"),
                        virtual=False)
        if action == "comfort_touch":
            self.events.log(f"{self.log_prefix}_comfort_success",
                            stage_id=self.stage_id)
            self.session.record_comfort(self.stage_id)
            cue = "谢谢你给团团加油"
        else:
            self.events.log(f"{self.log_prefix}_highfive_success",
                            stage_id=self.stage_id)
            self.session.record_highfive(self.stage_id)
            self.applause.play(int(self.stage_cfg.get(
                "highfive_hold_ms", 5000)))
            cue = "击掌成功！"
        self._hand_cue = cue
        try:
            self.ui.show_hand_cue(cue)
        except Exception:
            pass
        self.scheduler.after("touch_cue_clear", 1500, self._clear_touch_cue)

    def on_hand_result(self, result: str) -> None:
        if self._closed:
            return
        action = self._touch_hand_action
        if action is None:
            return
        self._touch_hand_action = None
        self.events.log(f"{self.log_prefix}_touch_result",
                        bridge_action=action, result=result)
        if result == "timeout":
            self.hand.safe_rest("touch_timeout", reason=f"{action}_timeout")
        self._clear_touch_cue()

    def _cancel_touch_action(self, reason: str) -> None:
        if not self._touch_hand_action:
            return
        action = self._touch_hand_action
        self._touch_hand_action = None
        self.applause.stop()
        self.events.log(f"{self.log_prefix}_touch_cancelled",
                        bridge_action=action, reason=reason)
        try:
            self.hand.safe_rest("touch_cancel", reason=reason)
        except Exception:
            pass
        self._clear_touch_cue()

    def _clear_touch_cue(self) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass

    # ------------------------------------------------------------ 提示/计时
    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        if prompt_id in self.TRANSIENT_PROMPTS:
            self.scheduler.after(
                "transient_restore",
                int(self.stage_cfg.get("asr_retry_ms", 2600)),
                self._restore_subtitle)

    def _restore_subtitle(self) -> None:
        if self._last_normal_prompt is None:
            return
        if self.machine.state in (self.machine.PAUSE, self.machine.END):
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
        camera = ("识别" if getattr(self.vision_actions, "available", False)
                  else "关")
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
        self.events.log("log_viewed", stage_id=self.stage_id)
        return self.events.as_text(limit)

    def clear_logs(self) -> int:
        count = self.events.clear()
        self.events.log("log_cleared", stage_id=self.stage_id, count=count)
        return count

    @property
    def log_prefix(self) -> str:
        return "stage" + str(self.stage_id)[1:]

    def _save_progress(self, reason: str, finish: bool) -> None:
        path = cfg_get(self.cfg, "logging.progress_path",
                       "logs/progress_full.json")
        if finish:
            self.session.finish(reason, self.stage_id)
        else:
            self.session.last_stage = self.stage_id
        try:
            self.session.save(path)
            self.events.log("progress_saved", stage_id=self.stage_id,
                            reason=reason, ended=bool(finish), path=str(path),
                            game=self.session.game_summary())
        except Exception as exc:
            self.events.log("progress_saved", stage_id=self.stage_id,
                            reason=reason, ended=bool(finish),
                            error=type(exc).__name__)

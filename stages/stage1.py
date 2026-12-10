"""阶段一控制器：把状态机的 prompt 事件分发到屏幕/语音/机械手。

硬约束：
- 同一个 prompt_id 触发屏幕字幕/动画、团团语音、机械手动作（V2 SY-01）；
- 休息/停止最高优先级：先静音、再 H08，普通动画不阻挡；
- 语音、手部、摄像头任一不可用都静默降级，图卡路径照常。

这个类不依赖 Qt：定时器通过注入的 scheduler 抽象，方便无头单测。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Tuple

from core.config import get as cfg_get
from core.events import StageEventLog
from core.prompts import (
    PROMPTS,
    STAGE1_PROMPT_IDS,
    S1_ASR_RETRY_01,
    S1_HELLO_01,
    S1_HELP_01,
    S1_HIGHFIVE_CUE_01,
    S1_HIGHFIVE_OK_01,
    S1_HIGHFIVE_WAIT_01,
    S1_HINT_01,
    S1_INTRO_01,
    S1_INVITE_01,
    S1_REPEAT_01,
    S1_SKIP_01,
    S1_TRANSITION_01,
    get_prompt,
)
from services.applause import ApplausePlayer
from core.session import Session
from core.state_machine import Stage1Machine, Stage1State

# 上面为了保持 import 清晰拆成两段；这里显式列出控制器会用到的全部 prompt_id。
_TRANSIENT_PROMPTS = (S1_HINT_01, S1_ASR_RETRY_01, S1_REPEAT_01)


@dataclass(frozen=True)
class View:
    state: str
    prompt_id: str
    title: str
    subtitle: str
    animation: str
    choices: Tuple[str, ...] = ()
    show_repeat_help: bool = False
    show_rest_stop: bool = False
    show_restart: bool = False
    asr_available: bool = False
    listening: str = ""
    hand_cue: str = ""
    muted: bool = False
    status: Dict[str, str] = field(default_factory=dict)
    highlight: Optional[str] = None


class Stage1Controller:
    def __init__(self, machine: Stage1Machine, ui, voice, hand,
                 events: StageEventLog, scheduler, session: Session,
                 config: dict, asr=None, safety=None,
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
        self.safety = safety
        self.camera_state = "关"
        self.session_factory = session_factory or Session.new

        self.stage_cfg = config.get("stage1", {}) or {}
        self._started = False
        self._closed = False
        self._last_state = Stage1State.IDLE
        self._last_normal_prompt = None
        self._hand_cue = ""
        self._pending_hand_prompt_id: Optional[str] = None
        self._listening = ""
        self._asr_busy = False
        self._highlight: Optional[str] = None
        self.applause = ApplausePlayer(self.stage_cfg, events=events)
        self._highfive_touched = False
        # 挥手回应：只在邀请等待状态生效，同一阶段只回应一次。
        self.hand_runtime = hand_runtime
        self._wave_responded = False
        self._wave_cooldown_until = 0.0
        self._child_responded = False

        machine.on_state = self._on_state
        machine.on_prompt = self._on_prompt
        machine.on_repeat = self._on_repeat
        machine.on_transient = self._on_transient
        machine.on_log = self._on_machine_log

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if self._started:
            return False
        self._started = True
        self.events.log("session_start", stage_id="S1",
                        voice_profile_id="tuantuan_zh_cn_v1",
                        hand_enabled=bool(getattr(self.hand, "enabled", False)),
                        asr_available=bool(getattr(self.asr, "available", False)),
                        camera_enabled=bool((self.cfg.get("camera") or {}).get("enabled", False)))
        self.events.log("stage_start", stage_id="S1")
        try:
            self.voice.prefetch([PROMPTS[pid] for pid in STAGE1_PROMPT_IDS])
        except Exception:
            pass
        ok = self.machine.start()
        self._set_hand_stage(False)
        return ok

    def shutdown(self) -> None:
        self._set_hand_stage(False)
        if self._closed:
            return
        self._closed = True
        try:
            self.scheduler.cancel_all()
        except Exception:
            pass
        if not self.machine.is_ended():
            self._save_progress("app_close", finish=False)
        self.events.log("app_close", stage_id=self.machine.stage_id)
        try:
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
            if self.safety is not None:
                self.safety.close()
        except Exception:
            pass

    # ------------------------------------------------------------ 儿童输入
    def choose(self, choice: str, channel: str = "touch") -> bool:
        if choice not in ("hello", "highfive", "skip", "rest", "help", "repeat",
                          "continue", "end", "stop"):
            return False
        current_prompt = self.machine.last_normal_prompt_id or ""
        if choice == "rest":
            ok = self.rest(reason="child" if channel == "touch" else channel,
                           channel=channel)
        elif choice == "stop":
            ok = self.stop(reason="child" if channel == "touch" else channel,
                           channel=channel)
        else:
            ok = self.machine.choose(choice)
        self.events.log("choice_selected", choice_id=choice,
                        input_channel=channel, prompt_id=current_prompt,
                        result="accepted" if ok else "ignored")
        if ok:
            self.session.record_choice(choice, channel, current_prompt)
            self.machine.choice_count += 1
            if choice in ("hello", "highfive", "skip"):
                # 孩子已经用触摸/语音做过主选择：挥手不再补一次回应。
                self._child_responded = True
            self._clear_highlight()
        return ok

    def rest(self, reason: str = "child", channel: str = "touch") -> bool:
        if self.machine.state in (Stage1State.IDLE, Stage1State.S1_END,
                                  Stage1State.S1_PAUSE):
            return False
        self.voice.stop("rest")
        return self.machine.rest(reason)

    def stop(self, reason: str = "child", channel: str = "touch") -> bool:
        if self.machine.state is Stage1State.S1_END:
            return False
        self.voice.stop("stop")
        return self.machine.stop(reason)

    def repeat(self) -> bool:
        return self.machine.repeat()

    def help(self) -> bool:
        return self.machine.help()

    def restart(self) -> bool:
        if self.machine.state not in (Stage1State.S1_END, Stage1State.S2_STUB,
                                      Stage1State.S1_PAUSE):
            return False
        self.voice.stop("restart")
        self.hand.safe_rest("restart", reason="restart")
        if not self.machine.is_ended():
            self._save_progress("restart", finish=False)
        new_session = self.session_factory()
        self.session = new_session
        self.events.session_id = new_session.session_id
        self.events.stage_id = "S1"
        self.events.log("restart", stage_id="S1")
        self.events.log("session_start", stage_id="S1",
                        voice_profile_id="tuantuan_zh_cn_v1")
        self.events.log("stage_start", stage_id="S1")
        self._last_normal_prompt = None
        self._wave_responded = False
        self._wave_cooldown_until = 0.0
        self._child_responded = False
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
        if self.asr is None or not getattr(self.asr, "available", False):
            self.events.log("asr_unavailable", reason="not_available")
            self._show_listening("麦克风没有打开", clear_ms=1800)
            return False
        # 半双工：孩子主动按键时先停掉团团的声音，避免录进回声。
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
            self.machine.asr_low_confidence()
            return
        if decision.bucket == "low":
            if decision.is_high_priority and decision.confidence >= getattr(self.asr, "medium", 0.5):
                self.choose(decision.intent, channel="asr")
            else:
                self.machine.asr_low_confidence()
            return
        if decision.bucket == "medium":
            if decision.is_high_priority:
                # 停止/休息/不要：即使是中置信度也按安全方向执行。
                self.choose(decision.intent, channel="asr")
            else:
                self.events.log("asr_medium_confidence", intent=decision.intent,
                                confidence=round(decision.confidence, 2))
                self._highlight = decision.intent
                try:
                    self.ui.highlight_choice(decision.intent)
                except Exception:
                    pass
                self.scheduler.cancel("highlight")
                self.scheduler.after("highlight", 2500, self._clear_highlight_ui)
            return
        self.choose(decision.intent, channel="asr")

    # ------------------------------------------------------------ 挥手回应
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
            self.hand_runtime.set_stage("S1", bool(active and self.hand_hints_on()))
        except Exception:
            pass

    def on_hand_state(self, state) -> None:
        """邀请页等待时，孩子挥手 = 点「你好」的同一条路径。"""
        if self._closed or not self.hand_hints_on():
            return
        if state is None or not getattr(state, "available", False):
            return
        if not getattr(state, "seen", False):
            return
        if getattr(state, "ambiguous", False):
            return
        if self.machine.state is not Stage1State.S1_INVITE:
            return
        if self._child_responded or self.machine.choice_count > 0:
            return
        if self._wave_responded:
            return
        if time.monotonic() < self._wave_cooldown_until:
            return
        for signal in getattr(state, "signals", ()) or ():
            if getattr(signal, "kind", "") != "wave":
                continue
            if str(getattr(signal, "gesture", "")) != "open_palm":
                continue
            self._wave_responded = True
            self._wave_cooldown_until = time.monotonic() + 8.0
            self.events.log("hand_wave_greeting", stage_id="S1",
                            gesture="open_palm",
                            zone=str(getattr(signal, "zone", "") or ""),
                            source="hand_vision")
            # 复用“孩子点了你好”的同一条路径：同一 prompt、语音、H01。
            self.choose("hello", channel="hand")
            return

    # ------------------------------------------------------------ 状态回调
    def _on_state(self, state: Stage1State, reason: str) -> None:
        if self._closed:
            return
        last = self._last_state
        self._last_state = state
        self._set_hand_stage(state is Stage1State.S1_INVITE)
        if state is Stage1State.S2_STUB and last is not Stage1State.S2_STUB:
            self.events.log("stage_end", stage_id="S1", reason="transition")
            self.events.stage_id = "S2_STUB"
            self.events.log("stage_start", stage_id="S2_STUB")
        elif state is Stage1State.S1_END and last is not Stage1State.S1_END:
            ended_stage = "S2_STUB" if last is Stage1State.S2_STUB else "S1"
            self.events.log("stage_end", stage_id=ended_stage,
                            reason=self.machine.ended_reason or reason)
            self.events.log("session_end", stage_id=ended_stage,
                            reason=self.machine.ended_reason or reason,
                            choices=len(self.session.choices),
                            prompt_count=self.session.prompt_count)
            self._save_progress(self.machine.ended_reason or "stop", finish=True,
                                stage_id=ended_stage)
        elif state is Stage1State.S1_PAUSE and last is not Stage1State.S1_PAUSE:
            self._save_progress("pause", finish=False)

    def _on_prompt(self, prompt_id: str) -> None:
        if self._closed:
            return
        prompt = get_prompt(prompt_id)
        if prompt_id not in _TRANSIENT_PROMPTS:
            self._last_normal_prompt = prompt
        self._clear_highlight()
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        self.scheduler.cancel_all()
        if prompt_id != S1_HIGHFIVE_OK_01:
            self.applause.stop()

        self.events.log("prompt_shown", prompt_id=prompt_id,
                        subtitle=prompt.subtitle,
                        animation=prompt.animation,
                        hand_action_id=prompt.hand_action_id,
                        options=list(prompt.options),
                        voice_profile_id=prompt.voice_profile_id)
        self.session.record_prompt()

        # 1) 屏幕字幕/动画先出
        self._render(prompt)
        # 2) 语音后到；高优先级 rest/stop 台词不发声
        if getattr(self.voice, "is_busy", False):
            self.voice.stop("prompt_change")
        self.voice.speak_prompt(prompt)
        # 3) 机械手动作由同一条 prompt 触发
        self._dispatch_hand(prompt)
        # 4) 击掌成功：掌声 5 秒（音量低，可被休息/停止立即打断）
        if prompt_id == S1_HIGHFIVE_OK_01:
            self.applause.play(int(self.stage_cfg.get("highfive_hold_ms", 5000)))
        # 5) 该 prompt 自己的计时器
        self._schedule_prompt_timer(prompt_id)

    def _on_repeat(self, prompt_id: str) -> None:
        if self._closed:
            return
        prompt = get_prompt(prompt_id)
        self._clear_highlight()
        self._render(prompt)
        try:
            self.ui.flash_subtitle()
        except Exception:
            pass
        if getattr(self.voice, "is_busy", False):
            self.voice.stop("repeat")
        self.voice.speak_prompt(prompt, force=True)

    def _on_transient(self, prompt_id: str) -> None:
        if self._closed:
            return
        prompt = get_prompt(prompt_id)
        self.events.log("prompt_shown", prompt_id=prompt_id,
                        subtitle=prompt.subtitle,
                        animation=prompt.animation,
                        hand_action_id=prompt.hand_action_id,
                        transient=True)
        self._render(prompt)
        if getattr(self.voice, "is_busy", False):
            self.voice.stop("transient")
        self.voice.speak_prompt(prompt)
        self.scheduler.cancel("asr_restore")
        self.scheduler.after("asr_restore",
                             int(self.stage_cfg.get("asr_retry_ms", 2600)),
                             self._restore_subtitle)

    def _on_machine_log(self, event: str, fields: dict) -> None:
        if self._closed:
            return
        if event == "hint_shown":
            self.session.record_hint()
        self.events.log(event, **fields)

    # ------------------------------------------------------------ 屏幕/语音/手部
    def _render(self, prompt) -> None:
        try:
            self.ui.render(self._view(prompt))
        except Exception:
            pass

    def _view(self, prompt) -> View:
        state = self.machine.state.value
        choices = self.machine.choices_visible()
        if state == "S1_INVITE" and cfg_get(self.cfg, "ui.reduced_cards", False):
            choices = ("hello", "rest")
        show_rest_stop = self.machine.show_rest_stop() and state not in (
            "S1_END", "S1_PAUSE", "S2_STUB")
        title = prompt.title
        if not title and state == "S2_STUB":
            title = "野餐篮"
        elif not title and state not in ("S1_END", "S1_PAUSE"):
            title = "团团来啦"
        return View(
            state=state,
            prompt_id=prompt.prompt_id,
            title=title,
            subtitle=prompt.subtitle,
            animation=prompt.animation,
            choices=choices,
            show_repeat_help=self.machine.show_repeat_help(),
            show_rest_stop=show_rest_stop,
            show_restart=state in ("S1_END", "S2_STUB"),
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
            self.hand.perform("H08", prompt.prompt_id, reason="prompt")
            return
        if action_id == "H09":
            self._dispatch_highfive(prompt)
            return
        if action_id != "H01":
            self.events.log("hand_rejected", hand_action_id=action_id,
                            prompt_id=prompt.prompt_id,
                            reason="not_in_stage1_whitelist")
            return
        if self.safety is not None and not self.safety.is_hand_safe():
            self.events.log("hand_unavailable", hand_action_id="H01",
                            prompt_id=prompt.prompt_id,
                            reason="safety_pause")
            return
        self._pending_hand_prompt_id = prompt.prompt_id
        self._hand_cue = "团团要挥挥手"
        try:
            self.ui.show_hand_cue(self._hand_cue)
        except Exception:
            pass
        self.events.log("hand_cue", hand_action_id="H01",
                        prompt_id=prompt.prompt_id)
        self.scheduler.after("hand_cue",
                             int(self.stage_cfg.get("hand_cue_ms", 600)),
                             self._fire_wave)

    def _fire_wave(self) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        prompt_id = self._pending_hand_prompt_id
        self._pending_hand_prompt_id = None
        self.hand.perform("H01", prompt_id)

    # ------------------------------------------------------------ 击掌
    def _dispatch_highfive(self, prompt) -> None:
        self._highfive_touched = False
        self._pending_hand_prompt_id = prompt.prompt_id
        self._hand_cue = "把手放到团团的手上"
        try:
            self.ui.show_hand_cue(self._hand_cue)
        except Exception:
            pass
        self.events.log("hand_cue", hand_action_id="H09",
                        prompt_id=prompt.prompt_id)
        self.scheduler.after("hand_cue",
                             int(self.stage_cfg.get("hand_cue_ms", 600)),
                             self._fire_highfive)

    def _fire_highfive(self) -> None:
        self._hand_cue = ""
        try:
            self.ui.clear_hand_cue()
        except Exception:
            pass
        prompt_id = self._pending_hand_prompt_id
        self._pending_hand_prompt_id = None
        if not self.hand.available or not getattr(self.hand, "supports_touch", False):
            self.events.log("hand_unavailable", hand_action_id="H09",
                            prompt_id=prompt_id, reason="virtual_highfive")
            self.on_highfive_touch({"virtual": True})
            return
        if not self.hand.perform("H09", prompt_id):
            self.events.log("hand_unavailable", hand_action_id="H09",
                            prompt_id=prompt_id, reason="dispatch_failed")
            self.on_highfive_touch({"virtual": True})

    def on_highfive_touch(self, payload: Optional[dict] = None) -> bool:
        """触觉确认（真实接触或屏幕虚拟击掌）→ 掌声阶段。"""
        if self._closed or self.machine.state is not Stage1State.S1_HIGHFIVE:
            return False
        if self._highfive_touched:
            return False
        self._highfive_touched = True
        payload = payload or {}
        self.events.log("touch_detected",
                        fingers=payload.get("fingers"),
                        peak=payload.get("peak"),
                        duration_ms=payload.get("duration_ms"),
                        virtual=bool(payload.get("virtual")))
        return self.machine.highfive_touched()

    def on_highfive_result(self, result: str) -> None:
        """后台桥接的最终结果：超时回退；不可用转屏幕虚拟击掌。"""
        if self._closed:
            return
        if result == "unavailable":
            if self.machine.state is Stage1State.S1_HIGHFIVE:
                self.events.log("hand_unavailable", hand_action_id="H09",
                                reason="bridge_unavailable")
                self.on_highfive_touch({"virtual": True})
            return
        if result == "timeout":
            if self.machine.state is Stage1State.S1_HIGHFIVE:
                self.events.log("highfive_timeout", stage_id="S1")
                self.machine.highfive_timeout()
            return
        # touched/cancelled：触觉事件已处理或休息/停止已接管，无需动作

    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        if prompt_id == S1_INTRO_01:
            self.scheduler.after("appear", int(self.stage_cfg.get("appear_ms", 2200)),
                                 self.machine.appear_done)
        elif prompt_id == S1_INVITE_01:
            self.scheduler.after("hint", int(self.stage_cfg.get("hint_ms", 8000)),
                                 self._hint_due)
        elif prompt_id == S1_HELLO_01:
            self.scheduler.after("response",
                                 int(self.stage_cfg.get("response_hold_ms", 2500)),
                                 self.machine.response_done)
        elif prompt_id == S1_HIGHFIVE_OK_01:
            self.scheduler.after("highfive_hold",
                                 int(self.stage_cfg.get("highfive_hold_ms", 5000)),
                                 self.machine.highfive_done)
        elif prompt_id == S1_HIGHFIVE_WAIT_01:
            self.scheduler.after("highfive_retry",
                                 int(self.stage_cfg.get("highfive_retry_ms", 2600)),
                                 self.machine.highfive_wait_done)
        elif prompt_id == S1_HELP_01:
            self.scheduler.after("help", int(self.stage_cfg.get("help_ms", 3400)),
                                 self.machine.help_done)
        elif prompt_id in (S1_SKIP_01, S1_TRANSITION_01):
            self.scheduler.after("transition",
                                 int(self.stage_cfg.get("transition_ms", 2600)),
                                 self.machine.transition_done)

    def _hint_due(self) -> None:
        self.machine.hint()

    def _restore_subtitle(self) -> None:
        if self._last_normal_prompt is None:
            return
        if self.machine.state in (Stage1State.S1_PAUSE, Stage1State.S1_END):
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
        }.get(getattr(self.voice, "provider", "off"), str(getattr(self.voice, "provider", "")))
        if getattr(self.voice, "muted", False):
            voice = "静音"
        mic = "可用" if getattr(self.asr, "available", False) else "关"
        camera = getattr(self, "camera_state", "关")
        if not camera and getattr(self.safety, "enabled", False):
            camera = "安全区"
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
        path = cfg_get(self.cfg, "logging.progress_path", "logs/progress.json")
        stage_id = stage_id or self.machine.stage_id
        if finish:
            self.session.finish(reason, stage_id)
        else:
            self.session.last_stage = stage_id
        try:
            self.session.save(path)
            self.events.log("progress_saved", stage_id=stage_id,
                            reason=reason, ended=bool(finish), path=str(path))
        except Exception as exc:
            # 进度写不进去也不能打断游戏；不弹错误。
            self.events.log("progress_saved", stage_id=stage_id,
                            reason=reason, ended=bool(finish),
                            error=type(exc).__name__)

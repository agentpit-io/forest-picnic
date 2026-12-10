"""阶段五控制器：我的心情·我们现在需要什么。

- 六张状态卡随时可选，每种选择都进入对应路径；
- 不做情绪识别；休息立即降低动画与声音，H08 安全归位；
- 帮助可选 T02 掌心安慰位；摸不摸都不影响继续；
- “还不知道”不追问，保留状态卡。
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Dict, Optional, Tuple

from core.prompts import Prompt
from core.prompts_stage5 import (
    MOOD_CHOICES,
    PROMPTS,
    S5_CLARIFY_01,
    S5_COMFORT_01,
    S5_COMFORT_OK_01,
    S5_CONTINUE_01,
    S5_HAND_CHOOSE_01,
    S5_LOOK_01,
    S5_NO_01,
    S5_START_01,
    S5_STORY_01,
    S5_TRANSITION_01,
    TRANSIENT_PROMPTS,
)
from core.state_machine_stage5 import Stage5Machine, Stage5State
from stages.game_stage import GameStageController


class Stage5Controller(GameStageController):
    stage_id = "S5"
    cfg_key = "stage5"
    title_default = "现在，你想怎样？"
    scene_default = "mood_in"
    CLARIFY_PROMPT_ID = S5_CLARIFY_01
    TRANSIENT_PROMPTS = TRANSIENT_PROMPTS

    def __init__(self, machine: Stage5Machine, ui, voice, hand, events,
                 scheduler, session, config: dict, **kwargs):
        super().__init__(machine, ui, voice, hand, events, scheduler,
                         session, config, **kwargs)
        self._last_choice_at = 0.0
        self._hand_choice_count = 0

    def prompt_table(self) -> Dict[str, Prompt]:
        return PROMPTS

    # ------------------------------------------------------------ 文案
    def _localize_prompt(self, prompt: Prompt) -> Prompt:
        if prompt.prompt_id == S5_COMFORT_OK_01:
            return replace(prompt,
                           voice_text="谢谢你给团团加油。我们可以一起再试一次。")
        return prompt

    # ------------------------------------------------------------ 计时
    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        super()._schedule_prompt_timer(prompt_id)
        if prompt_id in (S5_CONTINUE_01, S5_STORY_01, S5_LOOK_01, S5_NO_01):
            self.scheduler.after(
                "done", int(self.stage_cfg.get("done_ms", 2400)),
                lambda: self.machine.transition("done"))
        elif prompt_id == S5_TRANSITION_01:
            self.scheduler.after(
                "transition", int(self.stage_cfg.get("transition_ms", 2600)),
                self.machine.transition_done)

    # ------------------------------------------------------------ 记录
    def _on_choice_accepted(self, choice: str, channel: str) -> None:
        self._last_choice_at = time.monotonic()
        if choice in ("m_rest", "m_no", "stop", "rest"):
            # 休息/不要/停止优先：立即停采样，不再看手。
            self._set_hand_runtime_active(False)
        if self.machine.state is Stage5State.S5_REST:
            # 休息优先级最高：立即停语音/掌声，机械手 H08 由 REST prompt 下发。
            self.voice.stop("rest")
            self.applause.stop()
            self._cancel_touch_action("rest")
        mood = self.machine.mood
        if mood:
            self.session.record_mood(mood, self.machine.mood_detail)
        if choice in ("m_continue", "m_help", "m_change"):
            self._dispatch_reward(f"mood:{choice}",
                                  prompt_id=self.machine.last_prompt_id)

    def _after_start(self) -> None:
        self.rewards.reset_stage(self.stage_id)
        self._last_choice_at = 0.0
        self._hand_choice_count = 0

    # ------------------------------------------------------------ 手部提示
    def on_hand_state(self, state) -> None:
        """休息中已选卡时，2 秒内的 OK 只做确认加分，不改休息路径。"""
        if (self.machine.state is Stage5State.S5_REST
                and self.machine.mood is not None
                and state is not None and getattr(state, "available", False)
                and getattr(state, "seen", False)
                and self.hand_hints_on()):
            for signal in getattr(state, "signals", ()) or ():
                if getattr(signal, "kind", "") in ("ok", "thumbs_up"):
                    self._handle_hand_signal(signal, state)
            return
        super().on_hand_state(state)

    def _handle_hand_signal(self, signal, state) -> None:
        kind = getattr(signal, "kind", "")
        fields = self._hand_state_fields(state)
        if kind not in ("ok", "thumbs_up"):
            self._hand_log(signal, "ignored", **fields)
            return
        now = time.monotonic()
        if self.machine.mood is not None:
            # 已经用图卡/语音/AAC 选过：2 秒内只记确认加分，不改心情。
            if now - self._last_choice_at <= 2.0:
                self._hand_log(signal, "confirm_bonus", **fields)
                self.events.log("hand_confirm_bonus", stage_id="S5",
                                gesture=kind, source="hand_vision")
                self._hand_show_cue("我看到了", ttl_ms=1600)
            else:
                self._hand_log(signal, "ignored", reason="already_chosen",
                               **fields)
            return
        if self.machine.state is Stage5State.S5_REST:
            self._hand_log(signal, "ignored", reason="resting", **fields)
            return
        if self._hand_choice_count >= 2:
            self._hand_log(signal, "throttled", reason="max_per_stage",
                           **fields)
            return
        # 还没选卡：只提示“你想选哪一张”，绝不替孩子设置 mood。
        self._hand_choice_count += 1
        self._hand_log(signal, "choose_hint", **fields)
        if self._hand_emit_prompt(S5_HAND_CHOOSE_01):
            for mood in MOOD_CHOICES:
                self._highlight_choice(mood)

    def on_touch_detected(self, payload: Optional[dict] = None) -> None:
        payload = payload or {}
        action = payload.get("action") or self._touch_hand_action
        super().on_touch_detected(payload)
        if action == "comfort_touch" and self.machine.state is Stage5State.S5_COMFORT:
            self.machine.comfort_done()

    def _view_extension(self):
        return None

    def _view_items(self) -> Tuple[str, ...]:
        return ()

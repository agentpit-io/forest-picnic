"""阶段六控制器：走进生活。

- 完整野餐场景 + 前面阶段的选择汇总；
- 随机庆祝手势一次、可选击掌；今天结束 H08；
- 现实延伸只记录孩子/成人的选择，给成人一句低门槛建议，不要求执行；
- 摄像头默认关闭，不拍照、不识别儿童与同伴。
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Dict, Optional, Tuple

from core.config import get as cfg_get
from core.prompts import Prompt
from core.prompts_stage6 import (
    EXTENSIONS,
    PROMPTS,
    S6_ASK_01,
    S6_HAND_HIGHFIVE_01,
    S6_HAND_WAVE_01,
    S6_CLARIFY_01,
    S6_START_01,
    S6_SUMMARY_01,
    S6_THANKS_01,
    TRANSIENT_PROMPTS,
    extension_label,
    extension_suggestion,
)
from core.state_machine_stage6 import Stage6Machine, Stage6State
from stages.game_stage import GameStageController


class Stage6Controller(GameStageController):
    stage_id = "S6"
    cfg_key = "stage6"
    title_default = "下一次，我们在哪里一起玩？"
    scene_default = "picnic_in"
    CLARIFY_PROMPT_ID = S6_CLARIFY_01
    TRANSIENT_PROMPTS = TRANSIENT_PROMPTS

    def __init__(self, machine: Stage6Machine, ui, voice, hand, events,
                 scheduler, session, config: dict, **kwargs):
        super().__init__(machine, ui, voice, hand, events, scheduler,
                         session, config, **kwargs)
        self._highfive_done = False
        self._hand_wave_count = 0
        self._highfive_visual_prompted = False
        self._real_highfive_logged = False

    def prompt_table(self) -> Dict[str, Prompt]:
        return PROMPTS

    # ------------------------------------------------------------ 文案
    def _localize_prompt(self, prompt: Prompt) -> Prompt:
        if prompt.prompt_id == S6_SUMMARY_01:
            text = self._summary_text()
            return replace(prompt, voice_text=text, subtitle="看看我们的野餐")
        return prompt

    def _summary_text(self) -> str:
        game = self.session.game_summary()
        foods = [str(item) for item in game.get("foods") or []]
        found = [str(item) for item in game.get("found_items") or []]
        layout = int(game.get("layout_count") or 0)
        parts = []
        if foods:
            parts.append("篮子里有" + "、".join(foods[:3]))
        if found:
            parts.append("还找到了" + "、".join(found[:3]))
        if layout:
            parts.append(f"布置了{layout}样东西")
        if not parts:
            parts.append("我们一起准备了野餐")
        return "。".join(parts) + "。"

    def _on_prompt(self, prompt_id: str) -> None:
        super()._on_prompt(prompt_id)
        if prompt_id == S6_START_01:
            self._dispatch_reward("stage6_start", prompt_id=prompt_id)
        if prompt_id in {info["prompt_id"] for info in EXTENSIONS.values()}:
            if not self._highfive_done:
                self._highfive_done = True
                self._cue_and_perform("和团团击个掌", "H09", prompt_id,
                                      reason="extension",
                                      touch_action="high_five")
        if prompt_id == S6_THANKS_01:
            self._dispatch_reward("thanks", prompt_id=prompt_id)

    # ------------------------------------------------------------ 计时
    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        super()._schedule_prompt_timer(prompt_id)
        if prompt_id == S6_START_01:
            self.scheduler.after(
                "summary", int(self.stage_cfg.get("summary_ms", 1800)),
                self.machine.summary)
        elif prompt_id == S6_SUMMARY_01:
            self.scheduler.after(
                "ask", int(self.stage_cfg.get("summary_hold_ms", 2200)),
                self.machine.ask_extensions)
        elif prompt_id in {info["prompt_id"] for info in EXTENSIONS.values()}:
            self.scheduler.after(
                "thanks", int(self.stage_cfg.get("scene_ms", 3600)),
                self.machine.thanks)

    # ------------------------------------------------------------ 记录
    def _on_choice_accepted(self, choice: str, channel: str) -> None:
        if choice in EXTENSIONS:
            key = choice
            self.session.record_extension(
                key, extension_label(key), extension_suggestion(key))
            self.events.log("stage6_adult_suggestion", stage_id="S6",
                            key=key, label=extension_label(key),
                            suggestion=extension_suggestion(key))
            try:
                self.ui.scene.set_extension({
                    "key": key, "label": extension_label(key)})
            except Exception:
                pass
        if choice == "today_end":
            self.events.log("stage6_today_end", stage_id="S6")
        if self.machine.state is Stage6State.S6_END:
            self._save_progress("stage6_end", finish=True)

    def _after_start(self) -> None:
        self._highfive_done = False
        self._hand_wave_count = 0
        self._highfive_visual_prompted = False
        self._real_highfive_logged = False
        self.rewards.reset_stage(self.stage_id)

    # ------------------------------------------------------------ 手部提前量
    def _handle_hand_signal(self, signal, state) -> None:
        kind = getattr(signal, "kind", "")
        fields = self._hand_state_fields(state)
        if kind == "wave":
            self._hand_wave(signal, fields)
            return
        if kind in ("approach", "near", "very_near"):
            self._hand_highfive_approach(signal, fields)
            return
        self._hand_log(signal, "ignored", **fields)

    def _hand_wave(self, signal, fields) -> None:
        if self.machine.state not in (Stage6State.S6_CHOOSE,
                                      Stage6State.S6_SCENE):
            self._hand_log(signal, "ignored", reason="state", **fields)
            return
        if self._hand_wave_count >= 1:
            self._hand_log(signal, "throttled", reason="max_per_stage",
                           **fields)
            return
        self._hand_wave_count += 1
        self._hand_log(signal, "wave_cue", **fields)
        if self._hand_emit_prompt(S6_HAND_WAVE_01):
            self._cue_and_perform("团团挥挥手", "H01",
                                  self.machine.last_prompt_id,
                                  reason="hand_wave")

    def _hand_highfive_approach(self, signal, fields) -> None:
        # 只有成人明确开启触摸后才接受视觉提前量；视觉永不算成功。
        if not bool(cfg_get(self.cfg, "parent_mode.touch_enabled", False)):
            self._hand_log(signal, "ignored", reason="touch_disabled",
                           **fields)
            return
        if self.machine.state not in (Stage6State.S6_CHOOSE,
                                      Stage6State.S6_SCENE):
            self._hand_log(signal, "ignored", reason="state", **fields)
            return
        if self._highfive_done or self._highfive_visual_prompted:
            return
        self._highfive_visual_prompted = True
        self._highfive_done = True
        self.events.log("highfive_visual_approach", stage_id="S6",
                        gesture=getattr(signal, "gesture", ""),
                        zone=getattr(signal, "zone", ""),
                        proximity=fields.get("proximity", ""),
                        source="hand_vision")
        self._hand_log(signal, "highfive_invite", **fields)
        self._hand_emit_prompt(S6_HAND_HIGHFIVE_01)
        self._cue_and_perform("和团团击个掌", "H09",
                              self.machine.last_prompt_id,
                              reason="hand_approach",
                              touch_action="high_five")

    def confirm_real_highfive(self, note: str = "") -> bool:
        """成人看到真实击掌后手动记录；不拍照、不识别身份。"""
        if self._real_highfive_logged:
            return False
        self._real_highfive_logged = True
        self.events.log("adult_confirmed_real_highfive", stage_id="S6",
                        source="adult", note=note[:40] if note else "")
        self._hand_show_cue("我看到你们击掌啦", ttl_ms=2000)
        return True

    def _view_items(self) -> Tuple[str, ...]:
        return tuple(str(item) for item in
                     (self.session.game_summary().get("foods") or []))

    def _view_placed(self) -> Tuple[str, ...]:
        game = self.session.game_summary()
        return tuple(str(entry.get("item")) for entry in game.get("layout") or [])

    def _view_extension(self) -> Optional[Dict[str, object]]:
        key = self.machine.extension
        if not key:
            return None
        return {"key": key, "label": extension_label(key),
                "suggestion": extension_suggestion(key)}

    # ------------------------------------------------------------ 视觉（默认关闭）
    def _vision_choice(self, result) -> Optional[str]:
        return None

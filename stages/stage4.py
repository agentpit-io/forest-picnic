"""阶段四控制器：轮流合作·一起布置野餐。

- 团团回合 H02/H03/H04 指向摆放位置；儿童回合 H05 张开邀请并高亮；
- 每完成一个回合给一次随机奖励手势；全部完成后击掌邀请；
- 视觉只确认“物件在野餐布 ROI”，不推断是谁放的/是否理解轮流；
- 儿童手进入安全区立即 H08 暂停机械手（on_safety_event）。
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Dict, Optional, Tuple

from core.prompts import Prompt
from core.prompts_stage4 import (
    PROMPTS,
    S4_ALL_DONE_01,
    S4_CLARIFY_01,
    S4_HAND_READY_01,
    S4_HELP_01,
    S4_ORDER_01,
    S4_PLACED_01,
    S4_START_01,
    S4_TRANSITION_01,
    S4_TURN_CHILD_01,
    S4_TURN_TT_01,
    TRANSIENT_PROMPTS,
    round_label,
    round_region,
)
from core.state_machine_stage4 import Stage4Machine, Stage4State
from services.vision_actions import VisionActionResult
from stages.game_stage import GameStageController

REGION_TEXT = {"left": "左边", "center": "中间", "right": "右边"}
REGION_HAND = {"left": "H02", "center": "H03", "right": "H04"}
ITEM_ALIASES = {
    "野餐布": "blanket", "蓝色野餐布": "blanket", "布": "blanket",
    "blanket": "blanket", "篮子": "basket", "野餐篮": "basket",
    "basket": "basket", "食物": "food", "吃的": "food", "food": "food",
}


class Stage4Controller(GameStageController):
    stage_id = "S4"
    cfg_key = "stage4"
    title_default = "我们一起布置"
    scene_default = "coop_in"
    CLARIFY_PROMPT_ID = S4_CLARIFY_01
    TRANSIENT_PROMPTS = TRANSIENT_PROMPTS

    def __init__(self, machine: Stage4Machine, ui, voice, hand, events,
                 scheduler, session, config: dict, **kwargs):
        super().__init__(machine, ui, voice, hand, events, scheduler,
                         session, config, **kwargs)
        self._highfive_invited = False
        self._highfive_visual_prompted = False
        self._hand_ready_count = 0

    def prompt_table(self) -> Dict[str, Prompt]:
        return PROMPTS

    # ------------------------------------------------------------ 文案/手部
    def _localize_prompt(self, prompt: Prompt) -> Prompt:
        if prompt.prompt_id in (S4_PLACED_01, S4_ALL_DONE_01):
            label = round_label(max(0, self.machine.round_index - 1))
            if prompt.prompt_id == S4_PLACED_01:
                return replace(prompt, voice_text=f"我们一起把{label}放好了。",
                               subtitle="一起完成")
            return replace(prompt, voice_text="野餐布布置好啦。",
                           subtitle="布置好啦")
        if prompt.prompt_id == S4_TURN_TT_01:
            region = REGION_TEXT.get(self.machine.current_region, "这一边")
            return replace(prompt, voice_text=f"我先放这一边。{region}。",
                           subtitle="团团先来")
        return prompt

    def _resolve_hand_action(self, prompt: Prompt) -> Optional[str]:
        if prompt.prompt_id == S4_TURN_TT_01:
            return REGION_HAND.get(self.machine.current_region, "H03")
        return prompt.hand_action_id

    def _point_cue(self) -> str:
        return "团团指一指"

    def _on_prompt(self, prompt_id: str) -> None:
        if prompt_id in (S4_ALL_DONE_01, S4_TURN_CHILD_01):
            self._highfive_visual_prompted = False
        super()._on_prompt(prompt_id)
        if prompt_id in (S4_PLACED_01, S4_ALL_DONE_01):
            if prompt_id == S4_PLACED_01:
                self._dispatch_reward("round", prompt_id=prompt_id)
            if self.machine.all_done and not self._highfive_invited:
                # 全部完成后邀请一次击掌；孩子不碰也照常继续。
                self._highfive_invited = True
                self._cue_and_perform("和团团击个掌", "H09", prompt_id,
                                      reason="all_done",
                                      touch_action="high_five")
        if prompt_id == S4_TURN_TT_01:
            self._highlight_choice("me")
            try:
                self.ui.scene.set_highlight(self.machine.current_region)
            except Exception:
                pass
        if prompt_id in (S4_TURN_CHILD_01, S4_ORDER_01):
            self._highlight_choice("ready")
            try:
                self.ui.scene.set_highlight(self.machine.current_region)
            except Exception:
                pass

    # ------------------------------------------------------------ 计时
    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        super()._schedule_prompt_timer(prompt_id)
        if prompt_id == S4_START_01:
            self.scheduler.after(
                "intro", int(self.stage_cfg.get("intro_ms", 1400)),
                self.machine.begin_round)
        elif prompt_id == S4_TURN_TT_01:
            self.scheduler.after(
                "tt_turn", int(self.stage_cfg.get("tt_turn_ms", 1600)),
                lambda: self.machine.child_turn("auto"))
        elif prompt_id == S4_PLACED_01:
            self.scheduler.after(
                "next_round", int(self.stage_cfg.get("placed_ms", 2200)),
                self.machine.next_round)
        elif prompt_id == S4_TRANSITION_01:
            self.scheduler.after(
                "transition", int(self.stage_cfg.get("transition_ms", 2600)),
                self.machine.transition_done)

    # ------------------------------------------------------------ 记录/奖励
    def _on_machine_log(self, event: str, fields: dict) -> None:
        if event == "stage4_round_completed":
            item = str(fields.get("item") or "")
            source = str(fields.get("source") or "")
            if item:
                self.session.record_layout(item, source)
            self.scheduler.cancel("tt_turn")
        super()._on_machine_log(event, fields)

    def _after_start(self) -> None:
        self._highfive_invited = False
        self._highfive_visual_prompted = False
        self._hand_ready_count = 0

    def _conflict_relevant(self, choice: str) -> bool:
        return choice in ("me", "you", "together")

    # ------------------------------------------------------------ 手部提前量
    def _handle_hand_signal(self, signal, state) -> None:
        kind = getattr(signal, "kind", "")
        fields = self._hand_state_fields(state)
        if kind == "open_palm":
            self._hand_ready_cue(signal, fields)
            return
        if kind in ("approach", "near", "very_near"):
            self._hand_highfive_approach(signal, fields)
            return
        self._hand_log(signal, "ignored", **fields)

    def _hand_ready_cue(self, signal, fields) -> None:
        # 只在儿童回合/帮助状态生效；团团回合、转场、暂停一律不触发。
        if self.machine.state not in (Stage4State.S4_TURN_CHILD,
                                      Stage4State.S4_HELP):
            self._hand_log(signal, "ignored", reason="not_child_turn",
                           **fields)
            return
        if self._hand_ready_count >= 2:
            self._hand_log(signal, "throttled", reason="max_per_stage",
                           **fields)
            return
        self._hand_ready_count += 1
        self._hand_log(signal, "ready_cue", **fields)
        self.events.log("hand_ready_cue", stage_id="S4",
                        source="hand_vision")
        # 先发临时提示（内部会清高亮），再点高亮，避免被 prompt 重置掉。
        self._hand_emit_prompt(S4_HAND_READY_01)
        self._highlight_choice("ready")

    def _hand_highfive_approach(self, signal, fields) -> None:
        # 视觉只提示“手伸过来了”，绝不播放掌声/标记成功；触觉是唯一确认。
        if self._touch_hand_action != "high_five":
            self._hand_log(signal, "ignored", reason="not_waiting_touch",
                           **fields)
            return
        if self._highfive_visual_prompted:
            return
        self._highfive_visual_prompted = True
        self.events.log("highfive_visual_approach", stage_id="S4",
                        gesture=getattr(signal, "gesture", ""),
                        zone=getattr(signal, "zone", ""),
                        proximity=fields.get("proximity", ""),
                        source="hand_vision")
        self._hand_show_cue("团团在等你", ttl_ms=2600)

    def on_touch_detected(self, payload: Optional[dict] = None) -> None:
        self._highfive_visual_prompted = False
        super().on_touch_detected(payload)

    def on_hand_result(self, result: str) -> None:
        self._highfive_visual_prompted = False
        super().on_hand_result(result)

    # ------------------------------------------------------------ 视觉
    def _vision_choice(self, result: VisionActionResult) -> Optional[str]:
        if result.action not in ("place_item", "pick_up", "open_palm"):
            return None
        item = ITEM_ALIASES.get(str(result.item or "").strip())
        if item:
            return item
        if result.action == "place_item":
            return self.machine.current_item
        return None

    def _propose_vision(self, result: VisionActionResult, choice: str) -> bool:
        if self.machine.state not in (Stage4State.S4_TURN_CHILD,
                                      Stage4State.S4_HELP):
            return False
        return self.machine.propose_place(choice, source="vision_medium")

    def _apply_vision(self, result: VisionActionResult, source: str) -> bool:
        if self.machine.state not in (Stage4State.S4_TURN_CHILD,
                                      Stage4State.S4_HELP,
                                      Stage4State.S4_CONFIRM):
            self._log_vision(result, "ignored", reason="not_child_turn")
            return False
        item = self._vision_choice(result)
        if not item:
            return False
        return self.machine.complete_round(source=source, item=item)

    def _view_placed(self) -> Tuple[str, ...]:
        return tuple(str(entry.get("item")) for entry in self.machine.placed)

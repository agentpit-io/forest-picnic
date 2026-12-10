"""阶段三控制器：一起探索·森林里找一找。

- 触摸地图道具 / 实体道具 / 指向确认三条路径都能找到物品；
- 找到目标说“找到了！”，找到别的物品也用中性语言命名（不判错）；
- 「给我提示」先停顿，再由 H02/H03/H04 指向目标区域并高亮；
- 找到任意物品后给一次随机奖励手势；可选击掌；
- 视觉低置信度回退图卡；中置信度先出“是这个吗？”；连续 2 次同结果才动作。
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Dict, Optional, Tuple

from core.prompts import Prompt
from core.prompts_stage3 import (
    PROMPTS,
    S3_CHANGE_01,
    S3_CLARIFY_01,
    S3_FOUND_OTHER_01,
    S3_FOUND_TARGET_01,
    S3_HELP_01,
    S3_HINT_01,
    S3_START_01,
    S3_TRANSITION_01,
    TARGETS,
    TRANSIENT_PROMPTS,
    target_label,
    target_region,
    target_short,
)
from core.state_machine_stage3 import Stage3Machine, Stage3State
from services.vision_actions import VisionActionResult
from stages.game_stage import GameStageController

REGION_TEXT = {
    "left": "左边",
    "center": "中间",
    "right": "右边",
    "tray": "桌子旁边",
    "blanket": "野餐布上",
    "table": "桌子上",
    "unknown": "桌子旁边",
}
REGION_HAND = {"left": "H02", "center": "H03", "right": "H04", "tray": "H03"}
ITEM_ALIASES = {
    "野餐布": "cloth", "蓝色野餐布": "cloth", "布": "cloth", "cloth": "cloth",
    "树叶": "leaf", "叶子": "leaf", "leaf": "leaf",
    "兔子": "rabbit", "小兔子": "rabbit", "玩偶兔": "rabbit",
    "rabbit": "rabbit",
}


class Stage3Controller(GameStageController):
    stage_id = "S3"
    cfg_key = "stage3"
    title_default = "一起找一找"
    scene_default = "map_in"
    CLARIFY_PROMPT_ID = S3_CLARIFY_01
    TRANSIENT_PROMPTS = TRANSIENT_PROMPTS

    def __init__(self, machine: Stage3Machine, ui, voice, hand, events,
                 scheduler, session, config: dict, **kwargs):
        super().__init__(machine, ui, voice, hand, events, scheduler,
                         session, config, **kwargs)

    def prompt_table(self) -> Dict[str, Prompt]:
        return PROMPTS

    # ------------------------------------------------------------ 文案
    def _localize_prompt(self, prompt: Prompt) -> Prompt:
        if prompt.prompt_id == S3_FOUND_TARGET_01:
            label = target_label(self.machine.target)
            return replace(prompt, voice_text=f"你发现了{label}！")
        if prompt.prompt_id == S3_FOUND_OTHER_01:
            item = self.machine.found_items[-1] if self.machine.found_items else "leaf"
            label = target_label(item)
            return replace(
                prompt,
                voice_text=f"你发现了{label}。{target_short(item)}也很漂亮。",
                subtitle=f"你发现了{target_short(item)}"[:12])
        if prompt.prompt_id == S3_HINT_01:
            region = self.machine.target_region_name
            text = REGION_TEXT.get(region, "桌子旁边")
            return replace(prompt, voice_text=f"我们看看{text}。",
                           subtitle=f"看看{text}"[:12])
        return prompt

    # ------------------------------------------------------------ 手部
    def _resolve_hand_action(self, prompt: Prompt) -> Optional[str]:
        if prompt.prompt_id == S3_HINT_01:
            return REGION_HAND.get(self.machine.target_region_name, "H03")
        return prompt.hand_action_id

    def _point_cue(self) -> str:
        return "团团指一指"

    def _on_prompt(self, prompt_id: str) -> None:
        super()._on_prompt(prompt_id)
        if prompt_id == S3_HINT_01:
            region = self.machine.target_region_name
            self._highlight_choice(self.machine.target)
            try:
                self.ui.scene.set_highlight(region)
            except Exception:
                pass
        if prompt_id in (S3_FOUND_TARGET_01, S3_FOUND_OTHER_01):
            self._dispatch_reward("found", prompt_id=prompt_id)

    # ------------------------------------------------------------ 计时
    def _schedule_prompt_timer(self, prompt_id: str) -> None:
        super()._schedule_prompt_timer(prompt_id)
        if prompt_id == S3_TRANSITION_01:
            self.scheduler.after(
                "transition",
                int(self.stage_cfg.get("transition_ms", 2600)),
                self.machine.transition_done)
        elif prompt_id in (S3_START_01, S3_CHANGE_01):
            self.scheduler.after(
                "explore_timeout",
                int(self.stage_cfg.get("explore_ms", 45000)),
                self._explore_timeout)

    def _explore_timeout(self) -> None:
        if self.machine.state is Stage3State.S3_EXPLORE:
            self.events.log("stage3_explore_timeout", stage_id="S3")
            self.machine.transition("explore_time")

    # ------------------------------------------------------------ 状态记录
    def _on_machine_log(self, event: str, fields: dict) -> None:
        if event == "stage3_found":
            item = str(fields.get("item") or "")
            if item:
                self.session.record_found(item)
            self.scheduler.cancel("explore_timeout")
        super()._on_machine_log(event, fields)

    def _on_choice_accepted(self, choice: str, channel: str) -> None:
        if choice in TARGETS:
            self.session.record_choice(choice, channel,
                                       self.machine.last_normal_prompt_id)
        # 确认卡解决后 2 秒再重新武装手部指向，避免同一段手被连续解读。
        self._hand_rearm_at = time.monotonic() + 2.0

    # ------------------------------------------------------------ 手部指向
    def _handle_hand_signal(self, signal, state) -> None:
        if self.machine.state is Stage3State.S3_CONFIRM:
            # 确认卡未解决前暂停手部规则；孩子/成人选择后再重新武装。
            return
        kind = getattr(signal, "kind", "")
        if kind != "point":
            self._hand_log(signal, "ignored", **self._hand_state_fields(state))
            return
        zone = str(getattr(signal, "zone", "") or "")
        candidate = self._hand_zone_choice(zone)
        if candidate is None:
            self._hand_log(signal, "ignored", reason="zone",
                           **self._hand_state_fields(state))
            return
        fields = self._hand_state_fields(state)
        fields["candidate"] = candidate
        if candidate in self.machine.found_items:
            self._hand_log(signal, "already", **fields)
            self.machine.propose_found(candidate, source="hand_point")
            return
        recent = self._recent_choice
        window = float(self.vision_cfg.get("conflict_window_s", 6.0))
        if (recent is not None and recent[0] != candidate
                and recent[1] in ("touch", "asr")
                and (time.monotonic() - recent[2]) <= window
                and self._can_clarify(recent[0], candidate)):
            self._hand_log(signal, "conflict", other=recent[0],
                           channel=recent[1], **fields)
            self._show_clarify(recent[0], candidate)
            return
        self._hand_log(signal, "proposed", **fields)
        if self._hand_propose(candidate):
            self._hand_rearm_at = time.monotonic() + 2.0
            self.scheduler.after(
                "hand_confirm_timeout", 10000, self._hand_confirm_timeout)

    def _hand_zone_choice(self, zone: str) -> Optional[str]:
        for candidate, meta in TARGETS.items():
            if meta.get("region") == zone:
                return candidate
        return None

    def _hand_propose(self, candidate: str) -> bool:
        # 手部只把“可能是哪一边”提前告诉屏幕，仍出确认卡，不直接 discover。
        return bool(self.machine.propose_found(candidate, source="hand_point"))

    def _hand_confirm_timeout(self) -> None:
        if self._closed or self.machine.state is not Stage3State.S3_CONFIRM:
            return
        self.events.log("stage3_hand_signal", stage_id="S3",
                        outcome="confirm_timeout", source="hand_vision")
        self.machine._explore_again()

    def _conflict_relevant(self, choice: str) -> bool:
        return choice in TARGETS

    # ------------------------------------------------------------ 视觉
    def request_scan(self, channel: str = "touch") -> bool:
        ok = super().request_scan(channel=channel)
        if not ok and self.machine.state is not Stage3State.S3_PAUSE:
            self.events.log("stage3_vision_fallback", stage_id="S3",
                            reason="unavailable")
            self.machine.vision_fallback()
        return ok

    def _vision_choice(self, result: VisionActionResult) -> Optional[str]:
        item = ITEM_ALIASES.get(str(result.item or "").strip())
        if item:
            return item
        if result.action in ("point_left", "point_center", "point_right",
                             "place_item", "pick_up"):
            region = result.region
            if region == "unknown":
                region = {"point_left": "left", "point_center": "center",
                          "point_right": "right"}.get(result.action, "unknown")
            for candidate, meta in TARGETS.items():
                if meta.get("region") == region:
                    return candidate
        return None

    def _propose_vision(self, result: VisionActionResult, choice: str) -> bool:
        return self.machine.propose_found(choice, source="vision_medium")

    def _apply_vision(self, result: VisionActionResult, source: str) -> bool:
        choice = self._vision_choice(result)
        if not choice:
            return False
        return self.machine.discover(choice, source=source,
                                     region=result.region)

    def _view_items(self) -> Tuple[str, ...]:
        return tuple(target_short(item) for item in self.machine.found_items)

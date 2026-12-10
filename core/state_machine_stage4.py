"""阶段四状态机：轮流合作·一起布置野餐（纯逻辑）。

- 每个回合：团团先放一角 → 轮到你 → 孩子/成人共同完成这一块；
- 至少两个回合（默认三个），允许跳序（我先来/你先来）、跳过和成人共同完成；
- 摄像头只确认“物件从待放区移动到野餐布 ROI”，不推断是谁放的，
  也不推断儿童是否理解轮流；轮次完全由状态机管理；
- “不要/休息/停止”立即中断，不因抢先、重复或不等待而惩罚。
"""
from __future__ import annotations

from enum import Enum
from typing import List, Optional, Tuple

from core.prompts_stage4 import (
    CHILD_CHOICES,
    CONFIRM_CHOICES,
    HELP_CHOICES,
    PAUSE_CHOICES,
    ROUNDS,
    S4_ALL_DONE_01,
    S4_ASR_RETRY_01,
    S4_CLARIFY_01,
    S4_CONFIRM_01,
    S4_HELP_01,
    S4_NEXT_01,
    S4_ORDER_01,
    S4_PLACED_01,
    S4_REST_01,
    S4_START_01,
    S4_STOP_01,
    S4_TRANSITION_01,
    S4_TURN_CHILD_01,
    S4_TURN_TT_01,
    S4_VISION_FALLBACK_01,
    TT_CHOICES,
    round_item,
    round_label,
    round_region,
)
from core.state_machine_common import BaseStageMachine


class Stage4State(str, Enum):
    IDLE = "IDLE"
    S4_INTRO = "S4_INTRO"
    S4_TURN_TT = "S4_TURN_TT"
    S4_TURN_CHILD = "S4_TURN_CHILD"
    S4_PLACED = "S4_PLACED"
    S4_HELP = "S4_HELP"
    S4_CONFIRM = "S4_CONFIRM"
    S4_TRANSITION = "S4_TRANSITION"
    S4_NEXT = "S4_NEXT"
    S4_PAUSE = "S4_PAUSE"
    S4_END = "S4_END"


class Stage4Machine(BaseStageMachine):
    stage_id = "S4"
    IDLE = Stage4State.IDLE
    END = Stage4State.S4_END
    PAUSE = Stage4State.S4_PAUSE
    ACTIVE_STATES = (Stage4State.S4_INTRO, Stage4State.S4_TURN_TT,
                     Stage4State.S4_TURN_CHILD, Stage4State.S4_PLACED,
                     Stage4State.S4_HELP, Stage4State.S4_CONFIRM)
    PLAY_STATES = ACTIVE_STATES + (Stage4State.S4_TRANSITION,
                                   Stage4State.S4_NEXT)
    RESTART_STATES = (Stage4State.S4_END, Stage4State.S4_NEXT,
                      Stage4State.S4_PAUSE)
    log_prefix = "stage4"
    REST_PROMPT_ID = S4_REST_01
    STOP_PROMPT_ID = S4_STOP_01

    def __init__(self, on_state=None, on_prompt=None, on_log=None):
        super().__init__(on_state, on_prompt, on_log)
        self.round_index = 0
        self.ready = False
        self.placed: List[dict] = []
        self.confirm_item: Optional[str] = None
        self.confirm_source: Optional[str] = None

    # ------------------------------------------------------------ 查询
    @property
    def current_item(self) -> str:
        return round_item(self.round_index)

    @property
    def current_label(self) -> str:
        return round_label(self.round_index)

    @property
    def current_region(self) -> str:
        return round_region(self.round_index)

    @property
    def rounds_total(self) -> int:
        return len(ROUNDS)

    @property
    def all_done(self) -> bool:
        return len(self.placed) >= self.rounds_total

    def choices_visible(self) -> Tuple[str, ...]:
        if self.state is Stage4State.S4_INTRO:
            return ("me", "you", "together", "skip")
        if self.state is Stage4State.S4_TURN_TT:
            return TT_CHOICES
        if self.state is Stage4State.S4_TURN_CHILD:
            return CHILD_CHOICES
        if self.state is Stage4State.S4_PLACED:
            return ("continue",)
        if self.state is Stage4State.S4_HELP:
            return HELP_CHOICES
        if self.state is Stage4State.S4_CONFIRM:
            return CONFIRM_CHOICES
        if self.state is Stage4State.S4_NEXT:
            return ("end",)
        if self.state is Stage4State.S4_PAUSE:
            return PAUSE_CHOICES
        return ()

    def show_help(self) -> bool:
        return self.state in (Stage4State.S4_TURN_TT,
                              Stage4State.S4_TURN_CHILD,
                              Stage4State.S4_INTRO,
                              Stage4State.S4_CONFIRM)

    def show_no(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_rest(self) -> bool:
        return self.state in self.PLAY_STATES

    def show_restart(self) -> bool:
        return self.state in (Stage4State.S4_END, Stage4State.S4_NEXT,
                              Stage4State.S4_PAUSE)

    def simplified(self) -> bool:
        return self.state is Stage4State.S4_HELP

    # ------------------------------------------------------------ 启动
    def start(self) -> bool:
        if self.state is not Stage4State.IDLE:
            return False
        self._set_state(Stage4State.S4_INTRO, "start")
        self._emit_prompt(S4_START_01)
        return True

    def begin_round(self, reason: str = "auto") -> bool:
        if self.state not in (Stage4State.S4_INTRO, Stage4State.S4_PLACED,
                              Stage4State.S4_HELP):
            return False
        self.confirm_item = None
        self.confirm_source = None
        self._log("stage4_round_start", {"round": self.round_index + 1,
                                         "item": self.current_item,
                                         "region": self.current_region,
                                         "reason": reason})
        self._set_state(Stage4State.S4_TURN_TT, f"round:{reason}")
        self._emit_prompt(S4_TURN_TT_01)
        return True

    def child_turn(self, reason: str = "auto") -> bool:
        if self.state not in (Stage4State.S4_TURN_TT, Stage4State.S4_INTRO,
                              Stage4State.S4_HELP):
            return False
        self._log("stage4_turn_child", {"round": self.round_index + 1,
                                        "item": self.current_item,
                                        "reason": reason})
        self._set_state(Stage4State.S4_TURN_CHILD, f"child_turn:{reason}")
        self._emit_prompt(S4_TURN_CHILD_01)
        return True

    # ------------------------------------------------------------ 儿童选择
    def choose(self, choice: str) -> bool:
        if choice == "stop":
            return self.stop("child", prompt_id=S4_STOP_01)
        if choice == "rest":
            return self.rest("child", prompt_id=S4_REST_01)
        if choice == "help":
            return self.help()
        if choice == "no":
            return self.transition("child_no")

        if self.state is Stage4State.S4_PAUSE:
            if choice == "continue":
                return self.resume()
            if choice == "end":
                return self.stop("pause_end", prompt_id=S4_STOP_01)
            return False

        if self.state is Stage4State.S4_CONFIRM:
            if choice == "yes":
                return self.confirm_yes()
            if choice == "change":
                return self.confirm_change()
            return False

        if choice == "done" and self.state in self.ACTIVE_STATES:
            # “已经很好”：提前进入下一阶段，不要求完成全部回合。
            return self.transition("child_done")
        if choice == "skip" and self.state in self.ACTIVE_STATES:
            return self.transition("child_skip")

        if self.state is Stage4State.S4_INTRO:
            if choice == "me":
                return self.child_turn("child_first")
            if choice == "you":
                return self.complete_round(source="tt")
            if choice == "together":
                return self.complete_round(source="together")
            return False

        if self.state is Stage4State.S4_TURN_TT:
            if choice == "me":
                self._emit_prompt(S4_ORDER_01)
                return self.child_turn("child_first")
            if choice == "you":
                return self.complete_round(source="tt")
            if choice == "together":
                return self.complete_round(source="together")
            return False

        if self.state is Stage4State.S4_TURN_CHILD:
            if choice in ("ready", "done"):
                return self.complete_round(source="child")
            if choice == "me":
                return self.child_turn("again")
            if choice == "you":
                return self.complete_round(source="tt")
            if choice == "together":
                return self.complete_round(source="together")
            return False

        if self.state is Stage4State.S4_PLACED:
            if choice == "continue":
                return self.next_round()
            return False

        if self.state is Stage4State.S4_HELP:
            if choice in ("ready", "done"):
                return self.complete_round(source="together")
            if choice == "you":
                return self.complete_round(source="tt")
            if choice == "together":
                return self.complete_round(source="together")
            if choice == "me":
                return self.child_turn("help")
            if choice == "continue":
                return self.child_turn("help_continue")
            return False

        if self.state is Stage4State.S4_NEXT and choice == "end":
            return self.stop("stub_end", prompt_id=S4_STOP_01)
        return False

    # ------------------------------------------------------------ 回合
    def complete_round(self, source: str = "child",
                       item: Optional[str] = None) -> bool:
        if self.state not in (Stage4State.S4_INTRO, Stage4State.S4_TURN_TT,
                              Stage4State.S4_TURN_CHILD, Stage4State.S4_HELP,
                              Stage4State.S4_CONFIRM):
            return False
        placed_item = item or self.current_item
        self.placed.append({"item": placed_item,
                            "label": round_label(self.round_index),
                            "source": source,
                            "round": self.round_index + 1})
        self.round_index += 1
        self.confirm_item = None
        self.confirm_source = None
        self._log("stage4_round_completed", {
            "item": placed_item,
            "label": round_label(max(0, self.round_index - 1)),
            "source": source,
            "round": self.round_index,
            "placed": len(self.placed),
            "total": self.rounds_total,
        })
        self._set_state(Stage4State.S4_PLACED, f"placed:{source}")
        self._emit_prompt(S4_ALL_DONE_01 if self.all_done else S4_PLACED_01)
        return True

    def next_round(self) -> bool:
        if self.state is not Stage4State.S4_PLACED:
            return False
        if self.all_done:
            return self.transition("all_done")
        return self.begin_round("next")

    # ------------------------------------------------------------ 视觉确认
    def propose_place(self, item: str, source: str = "vision_medium") -> bool:
        if self.state not in (Stage4State.S4_TURN_CHILD, Stage4State.S4_HELP):
            return False
        self.confirm_item = item
        self.confirm_source = source
        self._log("stage4_confirmation", {"target": item, "source": source})
        self._set_state(Stage4State.S4_CONFIRM, f"confirm:{item}:{source}")
        self._emit_prompt(S4_CONFIRM_01)
        return True

    def confirm_yes(self) -> bool:
        if self.state is not Stage4State.S4_CONFIRM:
            return False
        item = self.confirm_item or self.current_item
        source = self.confirm_source or "confirm"
        self._log("stage4_confirm_result", {"target": item,
                                            "source": source,
                                            "result": "yes"})
        return self.complete_round(source=source, item=item)

    def confirm_change(self) -> bool:
        if self.state is not Stage4State.S4_CONFIRM:
            return False
        self._log("stage4_confirm_result", {"target": self.confirm_item,
                                            "source": self.confirm_source,
                                            "result": "change"})
        self.confirm_item = None
        self.confirm_source = None
        self._set_state(Stage4State.S4_TURN_CHILD, "confirm_change")
        self._emit_prompt(S4_TURN_CHILD_01)
        return True

    # ------------------------------------------------------------ 帮助/转场
    def help(self) -> bool:
        if self.state is Stage4State.S4_HELP:
            return self.child_turn("help_again")
        if self.state not in (Stage4State.S4_INTRO, Stage4State.S4_TURN_TT,
                              Stage4State.S4_TURN_CHILD):
            return False
        self._log("stage4_help", {"from": self.state.value})
        self._set_state(Stage4State.S4_HELP, "help")
        self._emit_prompt(S4_HELP_01)
        return True

    def transition(self, reason: str = "done") -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("stage4_transition", {"reason": reason,
                                        "placed": list(self.placed)})
        self._set_state(Stage4State.S4_TRANSITION, f"transition:{reason}")
        self._emit_prompt(S4_TRANSITION_01)
        return True

    def transition_done(self) -> bool:
        if self.state is not Stage4State.S4_TRANSITION:
            return False
        self._set_state(Stage4State.S4_NEXT, "transition_done")
        self._emit_prompt(S4_NEXT_01)
        return True

    # ------------------------------------------------------------ 暂停/继续
    def resume(self) -> bool:
        if self.state is not Stage4State.S4_PAUSE:
            return False
        target = self.paused_from
        if target is Stage4State.S4_NEXT:
            self._set_state(target, "resume")
            self._emit_prompt(S4_NEXT_01)
            return True
        if target is Stage4State.S4_TRANSITION:
            self._set_state(target, "resume")
            self._emit_prompt(S4_TRANSITION_01)
            return True
        if target is Stage4State.S4_PLACED:
            self._set_state(target, "resume")
            self._emit_prompt(S4_ALL_DONE_01 if self.all_done else S4_PLACED_01)
            return True
        if target is Stage4State.S4_INTRO:
            self._set_state(target, "resume")
            self._emit_prompt(S4_START_01)
            return True
        self._set_state(Stage4State.S4_TURN_CHILD, "resume")
        self._emit_prompt(S4_TURN_CHILD_01)
        return True

    # ------------------------------------------------------------ 临时提示
    def asr_retry(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("asr_low_confidence", {})
        self._emit_prompt(S4_ASR_RETRY_01)
        return True

    def vision_fallback(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("stage4_vision_fallback", {})
        self._emit_prompt(S4_VISION_FALLBACK_01)
        return True

    def clarify(self, option_a: str, option_b: str) -> bool:
        self._log("stage4_conflict", {"options": [option_a, option_b]})
        self._emit_prompt(S4_CLARIFY_01)
        return True

    def _reset_stage_state(self) -> None:
        self.round_index = 0
        self.ready = False
        self.placed = []
        self.confirm_item = None
        self.confirm_source = None

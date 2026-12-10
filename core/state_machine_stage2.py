"""阶段二状态机：野餐篮里放什么（纯逻辑，不依赖 Qt）。

状态流：

    IDLE → S2_BASKET
    S2_BASKET → 苹果/香蕉 → S2_AFTER_ADD
               → 先不放   → S2_NONE
               → 够了     → S2_TRANSITION → S2_NEXT（阶段三占位）
    S2_AFTER_ADD → 继续选 → S2_BASKET
                 → 够了   → S2_TRANSITION
                 → 换一个 → 移除刚放的道具 → S2_BASKET
    S2_NONE → 继续选 / 够了 / 跳过
    S2_CONFIRM（语音或摄像头识别结果）→ 是 / 换一个
    S2_HELP（简化选项）→ 苹果/香蕉/继续选
    任意普通状态 → S2_PAUSE（休息）→ 继续 / 今天到这里
    任意状态     → S2_END（停止，最高优先级）

所有屏幕/语音/手部效果都由 `on_prompt(prompt_id)` 这一个事件发出；
状态机不直接说话、不碰机械手。
"""
from __future__ import annotations

from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple

from core.items_stage2 import normalize_item_label
from core.prompts_stage2 import (
    AFTER_ADD_CHOICES,
    CONFIRM_CHOICES,
    CONFIRM_PROMPTS,
    HELP_CHOICES,
    ITEM_PROMPTS,
    NONE_CHOICES,
    PAUSE_CHOICES,
    PRIMARY_CHOICES,
    S2_ALREADY_01,
    S2_ASR_RETRY_01,
    S2_CONFIRM_ITEM_01,
    S2_HELP_01,
    S2_ITEM_ADDED_01,
    S2_MORE_01,
    S2_NEXT_01,
    S2_NO_01,
    S2_NONE_01,
    S2_REMOVE_01,
    S2_REST_01,
    S2_SCAN_RETRY_01,
    S2_START_01,
    S2_STOP_01,
    S2_TRANSITION_01,
    S2_VISION_FALLBACK_01,
    TOUCH_ITEMS,
    TRANSIENT_PROMPTS,
)

class Stage2State(str, Enum):
    IDLE = "IDLE"
    S2_BASKET = "S2_BASKET"
    S2_AFTER_ADD = "S2_AFTER_ADD"
    S2_NONE = "S2_NONE"
    S2_CONFIRM = "S2_CONFIRM"
    S2_HELP = "S2_HELP"
    S2_TRANSITION = "S2_TRANSITION"
    S2_NEXT = "S2_NEXT"
    S2_PAUSE = "S2_PAUSE"
    S2_END = "S2_END"


ACTIVE_STATES = (
    Stage2State.S2_BASKET,
    Stage2State.S2_AFTER_ADD,
    Stage2State.S2_NONE,
    Stage2State.S2_CONFIRM,
    Stage2State.S2_HELP,
)
PLAY_STATES = ACTIVE_STATES + (Stage2State.S2_TRANSITION, Stage2State.S2_NEXT)


class Stage2Machine:
    def __init__(self,
                 on_state: Optional[Callable[[Stage2State, str], None]] = None,
                 on_prompt: Optional[Callable[[str], None]] = None,
                 on_log: Optional[Callable[[str, dict], None]] = None):
        self.on_state = on_state
        self.on_prompt = on_prompt
        self.on_log = on_log

        self.state = Stage2State.IDLE
        self.items: List[str] = []
        self.last_added: Optional[str] = None
        self.confirm_action: Optional[str] = None
        self.confirm_source: Optional[str] = None
        self.paused_from: Stage2State = Stage2State.S2_BASKET
        self.last_prompt_id: Optional[str] = None
        self.last_normal_prompt_id: Optional[str] = None
        self.ended_reason: Optional[str] = None
        self.choice_count = 0

    # ------------------------------------------------------------ 查询
    @property
    def stage_id(self) -> str:
        return "S3_STUB" if self.state is Stage2State.S2_NEXT else "S2"

    def is_ended(self) -> bool:
        return self.state is Stage2State.S2_END

    def remaining_items(self) -> Tuple[str, ...]:
        return tuple(item for item in TOUCH_ITEMS if item not in self.items)

    def choices_visible(self) -> Tuple[str, ...]:
        if self.state is Stage2State.S2_BASKET:
            return ("ready", "enough") if self.items else ("ready", "none")
        if self.state is Stage2State.S2_AFTER_ADD:
            return AFTER_ADD_CHOICES
        if self.state is Stage2State.S2_NONE:
            return NONE_CHOICES
        if self.state is Stage2State.S2_CONFIRM:
            return CONFIRM_CHOICES
        if self.state is Stage2State.S2_HELP:
            return HELP_CHOICES
        if self.state is Stage2State.S2_NEXT:
            return ("end",)
        if self.state is Stage2State.S2_PAUSE:
            return PAUSE_CHOICES
        return ()

    def show_help(self) -> bool:
        # 帮助页也保留固定沟通栏；再次点「帮助」回到普通选项。
        return self.state in (
            Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
            Stage2State.S2_NONE, Stage2State.S2_CONFIRM,
            Stage2State.S2_HELP,
        )

    def show_no(self) -> bool:
        return self.state in ACTIVE_STATES

    def show_rest(self) -> bool:
        return self.state in PLAY_STATES

    def show_stop(self) -> bool:
        return self.state not in (Stage2State.IDLE, Stage2State.S2_END)

    def show_comm_bar(self) -> bool:
        return self.state not in (Stage2State.IDLE, Stage2State.S2_PAUSE,
                                  Stage2State.S2_END)

    def show_restart(self) -> bool:
        return self.state in (Stage2State.S2_END, Stage2State.S2_NEXT)

    def simplified(self) -> bool:
        return self.state is Stage2State.S2_HELP

    # ------------------------------------------------------------ 启动
    def start(self) -> bool:
        if self.state is not Stage2State.IDLE:
            return False
        self._set_state(Stage2State.S2_BASKET, "start")
        self._emit_prompt(S2_START_01)
        return True

    # ------------------------------------------------------------ 儿童选择
    def choose(self, choice: str) -> bool:
        # 高优先级意图永远先处理，任何普通状态都不能覆盖。
        if choice == "stop":
            return self.stop("child")
        if choice == "rest":
            return self.rest("child")
        if choice == "help":
            return self.help()
        if choice == "no":
            return self.no_thanks()

        if self.state is Stage2State.S2_PAUSE:
            if choice == "continue":
                return self.resume()
            if choice == "end":
                return self.stop("pause_end")
            return False

        if self.state is Stage2State.S2_CONFIRM:
            if choice == "yes":
                return self.confirm_yes()
            if choice == "change":
                return self.confirm_change()
            return False

        if self.state is Stage2State.S2_BASKET:
            if choice in TOUCH_ITEMS:
                return self.add_item(choice, source="touch")
            if choice == "none":
                return self._choose_none()
            if choice == "enough":
                return self.transition("enough")
            if choice == "change":
                return self.remove_last(reason="change")
            return False

        if self.state is Stage2State.S2_AFTER_ADD:
            if choice == "continue":
                return self._basket_continue()
            if choice == "enough":
                return self.transition("enough")
            if choice == "change":
                return self.remove_last(reason="change")
            return False

        if self.state is Stage2State.S2_NONE:
            if choice == "continue":
                return self._basket_continue()
            if choice == "enough":
                return self.transition("enough")
            if choice == "skip":
                return self.transition("skip")
            return False

        if self.state is Stage2State.S2_HELP:
            if choice in TOUCH_ITEMS:
                return self.add_item(choice, source="touch")
            if choice == "continue":
                return self._basket_continue()
            return False

        if self.state is Stage2State.S2_NEXT and choice == "end":
            return self.stop("stub_end")
        return False

    # ------------------------------------------------------------ 篮子
    def add_item(self, item: str, source: str = "touch") -> bool:
        if self.state not in ACTIVE_STATES:
            return False
        label = normalize_item_label(item)
        if not label:
            self._log("stage2_basket_rejected", {"item": item, "source": source})
            return False
        if label in self.items:
            self._log("stage2_basket_duplicate", {"item": label, "source": source})
            self._emit_prompt(S2_ALREADY_01)
            return False
        self.items.append(label)
        self.last_added = label
        self.confirm_action = None
        self.confirm_source = None
        self._log("stage2_basket_added", {
            "item": label,
            "source": source,
            "items": list(self.items),
        })
        self._set_state(Stage2State.S2_AFTER_ADD, f"add:{label}:{source}")
        self._emit_prompt(ITEM_PROMPTS.get(label, S2_ITEM_ADDED_01))
        return True

    def remove_last(self, reason: str = "change") -> bool:
        if self.state not in ACTIVE_STATES:
            return False
        removed = self.items.pop() if self.items else None
        self.last_added = self.items[-1] if self.items else None
        self.confirm_action = None
        self.confirm_source = None
        self._log("stage2_basket_removed", {
            "item": removed,
            "reason": reason,
            "items": list(self.items),
        })
        self._set_state(Stage2State.S2_BASKET, f"remove:{reason}")
        self._emit_prompt(S2_REMOVE_01 if reason == "change" else S2_NO_01)
        return True

    def no_thanks(self, reason: str = "child") -> bool:
        """「不要」：移除当前候选，不追问原因；没有候选也平静接受。"""
        if self.state not in ACTIVE_STATES:
            return False
        removed = self.items.pop() if self.items else None
        self.last_added = self.items[-1] if self.items else None
        self.confirm_action = None
        self.confirm_source = None
        self._log("stage2_basket_removed", {
            "item": removed,
            "reason": f"no:{reason}",
            "items": list(self.items),
        })
        self._set_state(Stage2State.S2_BASKET, f"no:{reason}")
        self._emit_prompt(S2_NO_01)
        return True

    def _choose_none(self) -> bool:
        if self.state not in (Stage2State.S2_BASKET, Stage2State.S2_CONFIRM):
            return False
        self.confirm_action = None
        self.confirm_source = None
        self._set_state(Stage2State.S2_NONE, "choice:none")
        self._emit_prompt(S2_NONE_01)
        return True

    def _basket_continue(self) -> bool:
        self.confirm_action = None
        self.confirm_source = None
        self._set_state(Stage2State.S2_BASKET, "continue")
        self._emit_prompt(S2_MORE_01 if self.items else S2_START_01)
        return True

    # ------------------------------------------------------------ 语音/视觉确认
    def propose_confirm(self, action: str, source: str = "asr") -> bool:
        """把语音/视觉结果变成图卡确认，不直接改篮子。

        已知动作（苹果/香蕉/饼干/够了/先不放/跳过）走固定台词；
        摄像头识别出的任意物品走通用确认卡，由控制器填入中文标签。
        """
        if self.state not in ACTIVE_STATES:
            return False
        special = action in CONFIRM_PROMPTS
        label = action if special else normalize_item_label(action)
        if not label:
            return False
        if label in self.items:
            self._log("stage2_basket_duplicate", {"item": label, "source": source})
            self._emit_prompt(S2_ALREADY_01)
            return False
        self.confirm_action = label
        self.confirm_source = source
        self._log("stage2_confirmation", {
            "target": label,
            "source": source,
        })
        self._set_state(Stage2State.S2_CONFIRM, f"confirm:{label}:{source}")
        self._emit_prompt(CONFIRM_PROMPTS.get(action, S2_CONFIRM_ITEM_01))
        return True

    def confirm_yes(self) -> bool:
        if self.state is not Stage2State.S2_CONFIRM or not self.confirm_action:
            return False
        action = self.confirm_action
        source = self.confirm_source or "confirm"
        self.confirm_action = None
        self.confirm_source = None
        self._log("stage2_confirm_result", {"target": action, "source": source,
                                            "result": "yes"})
        if action == "none":
            return self._choose_none()
        if action in ("enough", "skip"):
            return self.transition(f"confirm_{action}")
        return self.add_item(action, source=source)

    def confirm_change(self) -> bool:
        if self.state is not Stage2State.S2_CONFIRM:
            return False
        action = self.confirm_action
        source = self.confirm_source or "confirm"
        self.confirm_action = None
        self.confirm_source = None
        self._log("stage2_confirm_result", {"target": action, "source": source,
                                            "result": "change"})
        self._set_state(Stage2State.S2_BASKET, "confirm_change")
        if action not in ("none", "enough", "skip") and normalize_item_label(action):
            self._emit_prompt(S2_REMOVE_01)
        else:
            self._emit_prompt(S2_MORE_01 if self.items else S2_START_01)
        return True

    # ------------------------------------------------------------ 帮助
    def help(self) -> bool:
        if self.state is Stage2State.S2_HELP:
            # 再点一次「帮助」收起简化选项，回到普通选择。
            return self._basket_continue()
        if self.state not in (Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                              Stage2State.S2_NONE, Stage2State.S2_CONFIRM):
            return False
        self._log("stage2_help", {"from": self.state.value})
        self._set_state(Stage2State.S2_HELP, "help")
        self._emit_prompt(S2_HELP_01)
        return True

    # ------------------------------------------------------------ 转场
    def transition(self, reason: str = "enough") -> bool:
        if self.state not in (Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                              Stage2State.S2_NONE, Stage2State.S2_HELP,
                              Stage2State.S2_CONFIRM):
            return False
        self._set_state(Stage2State.S2_TRANSITION, f"transition:{reason}")
        self._emit_prompt(S2_TRANSITION_01)
        return True

    def transition_done(self) -> bool:
        if self.state is not Stage2State.S2_TRANSITION:
            return False
        self._set_state(Stage2State.S2_NEXT, "transition_done")
        self._emit_prompt(S2_NEXT_01)
        return True

    # ------------------------------------------------------------ 高优先级
    def rest(self, reason: str = "child") -> bool:
        if self.state not in PLAY_STATES:
            return False
        self.paused_from = self.state
        self._log("stage2_pause", {"reason": reason, "from": self.state.value})
        self._set_state(Stage2State.S2_PAUSE, f"rest:{reason}")
        self._emit_prompt(S2_REST_01)
        return True

    def resume(self) -> bool:
        if self.state is not Stage2State.S2_PAUSE:
            return False
        target = self.paused_from
        if target is Stage2State.S2_NEXT:
            resume_to = Stage2State.S2_NEXT
        elif target is Stage2State.S2_TRANSITION:
            resume_to = Stage2State.S2_TRANSITION
        else:
            resume_to = Stage2State.S2_BASKET
        self._log("stage2_resume", {"to": resume_to.value,
                                    "from_state": target.value})
        if resume_to is Stage2State.S2_NEXT:
            self._set_state(Stage2State.S2_NEXT, "resume")
            self._emit_prompt(S2_NEXT_01)
        elif resume_to is Stage2State.S2_TRANSITION:
            self._set_state(Stage2State.S2_TRANSITION, "resume")
            self._emit_prompt(S2_TRANSITION_01)
        else:
            self._set_state(Stage2State.S2_BASKET, "resume")
            self._emit_prompt(S2_MORE_01 if self.items else S2_START_01)
        return True

    def stop(self, reason: str = "child") -> bool:
        if self.state in (Stage2State.IDLE, Stage2State.S2_END):
            return False
        self.ended_reason = reason
        self._log("stage2_stop", {"reason": reason, "from": self.state.value})
        self._set_state(Stage2State.S2_END, f"stop:{reason}")
        self._emit_prompt(S2_STOP_01)
        return True

    def restart(self) -> bool:
        if self.state not in (Stage2State.S2_END, Stage2State.S2_NEXT,
                              Stage2State.S2_PAUSE):
            return False
        self._log("restart", {"from": self.state.value})
        self.items = []
        self.last_added = None
        self.confirm_action = None
        self.confirm_source = None
        self.paused_from = Stage2State.S2_BASKET
        self.last_prompt_id = None
        self.last_normal_prompt_id = None
        self.ended_reason = None
        self.state = Stage2State.IDLE
        return self.start()

    # ------------------------------------------------------------ 提示（临时）
    def asr_retry(self) -> bool:
        if self.state not in ACTIVE_STATES:
            return False
        self._log("asr_low_confidence", {})
        self._emit_prompt(S2_ASR_RETRY_01)
        return True

    def vision_fallback(self) -> bool:
        if self.state not in ACTIVE_STATES:
            return False
        self._log("stage2_vision_fallback", {})
        self._emit_prompt(S2_VISION_FALLBACK_01)
        return True

    def scan_retry(self) -> bool:
        """点「放好啦」但画面里没认出来时，回到温和的再试提示。"""
        if self.state not in (Stage2State.S2_BASKET, Stage2State.S2_AFTER_ADD,
                              Stage2State.S2_NONE, Stage2State.S2_HELP):
            return False
        self._log("stage2_scan_retry", {})
        self._emit_prompt(S2_SCAN_RETRY_01)
        return True

    # ------------------------------------------------------------ 内部
    def _emit_prompt(self, prompt_id: str) -> None:
        self.last_prompt_id = prompt_id
        if prompt_id not in TRANSIENT_PROMPTS:
            self.last_normal_prompt_id = prompt_id
        if self.on_prompt is not None:
            self.on_prompt(prompt_id)

    def _set_state(self, state: Stage2State, reason: str) -> None:
        old = self.state
        self.state = state
        self._log("state_change", {"old": old.value, "new": state.value,
                                   "reason": reason})
        if self.on_state is not None:
            self.on_state(state, reason)

    def _log(self, event: str, fields: Dict) -> None:
        if self.on_log is not None:
            self.on_log(event, fields)

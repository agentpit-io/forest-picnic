"""阶段三状态机：一起探索·森林里找一找（纯逻辑）。

状态流：

    IDLE → S3_EXPLORE（地图 + 我找到了/给我提示/换一个）
    S3_EXPLORE → 点地图道具 / 找到目标 / 找到别的 → S3_FOUND
               → 给我提示 → S3_EXPLORE（一次低强度提示）
               → 换一个 → S3_EXPLORE（切换目标）
               → 去野餐 / 自由探索超时 → S3_TRANSITION → S3_NEXT
    S3_CONFIRM（视觉/语音中置信度）→ 是 / 换一个
    S3_HELP → 回到探索
    任意普通状态 → S3_PAUSE（休息）→ 继续 / 今天到这里
    任意状态     → S3_END（停止，最高优先级）

不判错：找到非目标物品也进入 S3_FOUND，只做中性命名。
"""
from __future__ import annotations

from enum import Enum
from typing import List, Optional, Tuple

from core.prompts_stage3 import (
    CONFIRM_CHOICES,
    EXPLORE_CHOICES,
    FOUND_CHOICES,
    HELP_CHOICES,
    PAUSE_CHOICES,
    S3_ALREADY_01,
    S3_ASR_RETRY_01,
    S3_CHANGE_01,
    S3_CLARIFY_01,
    S3_CONFIRM_01,
    S3_FOUND_OTHER_01,
    S3_FOUND_TARGET_01,
    S3_HELP_01,
    S3_HINT_01,
    S3_NEXT_01,
    S3_REST_01,
    S3_START_01,
    S3_STOP_01,
    S3_TRANSITION_01,
    S3_VISION_FALLBACK_01,
    TARGET_ORDER,
    TARGETS,
    target_label,
    target_region,
    target_short,
)
from core.state_machine_common import BaseStageMachine


class Stage3State(str, Enum):
    IDLE = "IDLE"
    S3_EXPLORE = "S3_EXPLORE"
    S3_FOUND = "S3_FOUND"
    S3_CONFIRM = "S3_CONFIRM"
    S3_HELP = "S3_HELP"
    S3_TRANSITION = "S3_TRANSITION"
    S3_NEXT = "S3_NEXT"
    S3_PAUSE = "S3_PAUSE"
    S3_END = "S3_END"


class Stage3Machine(BaseStageMachine):
    stage_id = "S3"
    IDLE = Stage3State.IDLE
    END = Stage3State.S3_END
    PAUSE = Stage3State.S3_PAUSE
    ACTIVE_STATES = (Stage3State.S3_EXPLORE, Stage3State.S3_FOUND,
                     Stage3State.S3_CONFIRM, Stage3State.S3_HELP)
    PLAY_STATES = ACTIVE_STATES + (Stage3State.S3_TRANSITION,
                                   Stage3State.S3_NEXT)
    RESTART_STATES = (Stage3State.S3_END, Stage3State.S3_NEXT,
                      Stage3State.S3_PAUSE)
    log_prefix = "stage3"
    REST_PROMPT_ID = S3_REST_01
    STOP_PROMPT_ID = S3_STOP_01

    def __init__(self, on_state=None, on_prompt=None, on_log=None,
                 targets: Optional[Tuple[str, ...]] = None,
                 explore_regions: Optional[Tuple[str, ...]] = None):
        super().__init__(on_state, on_prompt, on_log)
        self.targets: List[str] = [t for t in (targets or TARGET_ORDER)
                                   if t in TARGETS] or list(TARGET_ORDER)
        self.explore_regions = tuple(explore_regions or
                                     ("left", "center", "right"))
        self.target_index = 0
        self.found_items: List[str] = []
        self.found_target = False
        self.confirm_item: Optional[str] = None
        self.confirm_source: Optional[str] = None
        self.hint_count = 0

    # ------------------------------------------------------------ 查询
    @property
    def target(self) -> str:
        return self.targets[self.target_index % len(self.targets)]

    @property
    def target_region_name(self) -> str:
        return target_region(self.target)

    def choices_visible(self) -> Tuple[str, ...]:
        if self.state is Stage3State.S3_EXPLORE:
            return EXPLORE_CHOICES
        if self.state is Stage3State.S3_FOUND:
            return FOUND_CHOICES
        if self.state is Stage3State.S3_CONFIRM:
            return CONFIRM_CHOICES
        if self.state is Stage3State.S3_HELP:
            return HELP_CHOICES
        if self.state is Stage3State.S3_NEXT:
            return ("end",)
        if self.state is Stage3State.S3_PAUSE:
            return PAUSE_CHOICES
        return ()

    def show_help(self) -> bool:
        return self.state in (Stage3State.S3_EXPLORE,
                              Stage3State.S3_FOUND,
                              Stage3State.S3_CONFIRM)

    def show_no(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_rest(self) -> bool:
        return self.state in self.PLAY_STATES

    def show_restart(self) -> bool:
        return self.state in (Stage3State.S3_END, Stage3State.S3_NEXT,
                              Stage3State.S3_PAUSE)

    def simplified(self) -> bool:
        return self.state is Stage3State.S3_HELP

    # ------------------------------------------------------------ 启动
    def start(self) -> bool:
        if self.state is not Stage3State.IDLE:
            return False
        self._set_state(Stage3State.S3_EXPLORE, "start")
        self._emit_prompt(S3_START_01)
        return True

    # ------------------------------------------------------------ 儿童选择
    def choose(self, choice: str) -> bool:
        if choice == "stop":
            return self.stop("child", prompt_id=S3_STOP_01)
        if choice == "rest":
            return self.rest("child", prompt_id=S3_REST_01)
        if choice == "help":
            return self.help()
        if choice == "no":
            # 「不要」只结束当前寻找目标，不结束整个故事。
            return self.change_target(reason="no")

        if self.state is Stage3State.S3_PAUSE:
            if choice == "continue":
                return self.resume()
            if choice == "end":
                return self.stop("pause_end", prompt_id=S3_STOP_01)
            return False

        if self.state is Stage3State.S3_CONFIRM:
            if choice == "yes":
                return self.confirm_yes()
            if choice == "change":
                return self.confirm_change()
            return False

        if choice in TARGETS:
            return self.discover(choice, source="touch")

        if self.state is Stage3State.S3_EXPLORE:
            if choice == "found":
                self._log("stage3_scan_requested", {"target": self.target})
                return True
            if choice == "hint":
                return self.hint()
            if choice == "change":
                return self.change_target()
            if choice in ("next", "skip"):
                return self.transition("child_next")
            if choice == "continue":
                return self._explore_again()
            return False

        if self.state is Stage3State.S3_FOUND:
            if choice == "found":
                self._log("stage3_scan_requested", {"target": self.target})
                return True
            if choice == "hint":
                return self.hint()
            if choice == "change":
                return self.change_target()
            if choice in ("next", "skip"):
                return self.transition("child_next")
            if choice == "continue":
                return self._explore_again()
            return False

        if self.state is Stage3State.S3_HELP:
            if choice == "found":
                self._log("stage3_scan_requested", {"target": self.target})
                return True
            if choice == "hint":
                return self.hint()
            if choice == "change":
                return self.change_target()
            if choice == "continue":
                return self._explore_again()
            return False

        if self.state is Stage3State.S3_NEXT and choice == "end":
            return self.stop("stub_end", prompt_id=S3_STOP_01)
        return False

    # ------------------------------------------------------------ 发现
    def discover(self, item: str, source: str = "touch",
                 region: Optional[str] = None) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        if item not in TARGETS:
            self._log("stage3_discover_rejected", {"item": item,
                                                   "source": source})
            return False
        if item in self.found_items:
            self._emit_prompt(S3_ALREADY_01)
            return False
        self.found_items.append(item)
        is_target = item == self.target
        self.found_target = is_target
        self._log("stage3_found", {
            "item": item,
            "label": target_label(item),
            "is_target": is_target,
            "target": self.target,
            "region": region or target_region(item),
            "source": source,
        })
        self._set_state(Stage3State.S3_FOUND, f"found:{item}:{source}")
        self._emit_prompt(S3_FOUND_TARGET_01 if is_target
                          else S3_FOUND_OTHER_01)
        return True

    def propose_found(self, item: str, source: str = "vision_medium") -> bool:
        """中置信度识别先出确认卡，不直接改状态。"""
        if self.state not in self.ACTIVE_STATES or item not in TARGETS:
            return False
        if item in self.found_items:
            self._emit_prompt(S3_ALREADY_01)
            return False
        self.confirm_item = item
        self.confirm_source = source
        self._log("stage3_confirmation", {"target": item, "source": source})
        self._set_state(Stage3State.S3_CONFIRM, f"confirm:{item}:{source}")
        self._emit_prompt(S3_CONFIRM_01)
        return True

    def confirm_yes(self) -> bool:
        if self.state is not Stage3State.S3_CONFIRM or not self.confirm_item:
            return False
        item = self.confirm_item
        source = self.confirm_source or "confirm"
        self.confirm_item = None
        self.confirm_source = None
        self._log("stage3_confirm_result", {"target": item, "source": source,
                                            "result": "yes"})
        return self.discover(item, source=source)

    def confirm_change(self) -> bool:
        if self.state is not Stage3State.S3_CONFIRM:
            return False
        source = self.confirm_source or "confirm"
        self._log("stage3_confirm_result", {"target": self.confirm_item,
                                            "source": source,
                                            "result": "change"})
        self.confirm_item = None
        self.confirm_source = None
        return self._explore_again()

    # ------------------------------------------------------------ 探索
    def hint(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self.hint_count += 1
        self._log("stage3_hint", {"target": self.target,
                                  "region": self.target_region_name,
                                  "count": self.hint_count})
        if self.state is not Stage3State.S3_FOUND:
            self._set_state(Stage3State.S3_EXPLORE, "hint")
        self._emit_prompt(S3_HINT_01)
        return True

    def change_target(self, reason: str = "change") -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self.target_index = (self.target_index + 1) % len(self.targets)
        self.found_target = False
        self.confirm_item = None
        self.confirm_source = None
        self._log("stage3_target_changed", {"target": self.target,
                                            "reason": reason,
                                            "count": len(self.found_items)})
        self._set_state(Stage3State.S3_EXPLORE, f"change:{reason}")
        self._emit_prompt(S3_CHANGE_01)
        return True

    def _explore_again(self) -> bool:
        self.confirm_item = None
        self.confirm_source = None
        self._set_state(Stage3State.S3_EXPLORE, "explore_again")
        self._emit_prompt(S3_START_01)
        return True

    def help(self) -> bool:
        if self.state is Stage3State.S3_HELP:
            return self._explore_again()
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("stage3_help", {"from": self.state.value})
        self._set_state(Stage3State.S3_HELP, "help")
        self._emit_prompt(S3_HELP_01)
        return True

    # ------------------------------------------------------------ 转场
    def transition(self, reason: str = "found") -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("stage3_transition", {"reason": reason,
                                        "found": list(self.found_items)})
        self._set_state(Stage3State.S3_TRANSITION, f"transition:{reason}")
        self._emit_prompt(S3_TRANSITION_01)
        return True

    def transition_done(self) -> bool:
        if self.state is not Stage3State.S3_TRANSITION:
            return False
        self._set_state(Stage3State.S3_NEXT, "transition_done")
        self._emit_prompt(S3_NEXT_01)
        return True

    # ------------------------------------------------------------ 暂停/继续
    def resume(self) -> bool:
        if self.state is not Stage3State.S3_PAUSE:
            return False
        target = self.paused_from
        if target in (Stage3State.S3_NEXT, Stage3State.S3_TRANSITION):
            resume_to = target
        elif self.found_items:
            resume_to = Stage3State.S3_FOUND
        else:
            resume_to = Stage3State.S3_EXPLORE
        self._log("stage3_resume", {"to": resume_to.value,
                                    "from_state": target.value})
        if resume_to is Stage3State.S3_NEXT:
            self._set_state(resume_to, "resume")
            self._emit_prompt(S3_NEXT_01)
        elif resume_to is Stage3State.S3_TRANSITION:
            self._set_state(resume_to, "resume")
            self._emit_prompt(S3_TRANSITION_01)
        elif resume_to is Stage3State.S3_FOUND:
            self._set_state(resume_to, "resume")
            self._emit_prompt(S3_FOUND_TARGET_01 if self.found_target
                              else S3_FOUND_OTHER_01)
        else:
            self._set_state(resume_to, "resume")
            self._emit_prompt(S3_START_01)
        return True

    # ------------------------------------------------------------ 临时提示
    def asr_retry(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("asr_low_confidence", {})
        self._emit_prompt(S3_ASR_RETRY_01)
        return True

    def vision_fallback(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("stage3_vision_fallback", {})
        self._emit_prompt(S3_VISION_FALLBACK_01)
        return True

    def clarify(self, option_a: str, option_b: str) -> bool:
        self._log("stage3_conflict", {"options": [option_a, option_b]})
        self._emit_prompt(S3_CLARIFY_01)
        return True

    def _reset_stage_state(self) -> None:
        self.target_index = 0
        self.found_items = []
        self.found_target = False
        self.confirm_item = None
        self.confirm_source = None
        self.hint_count = 0

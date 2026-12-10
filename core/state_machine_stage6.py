"""阶段六状态机：走进生活·把野餐带到真实世界（纯逻辑）。

- 完整野餐场景 → 汇总前面阶段的选择 → 三个现实延伸 + 今天结束；
- 随机庆祝手势一次，可选击掌；结束 H08；
- “今天结束”是完整有效的结果，不挽留；现实延伸只记录选择，不要求执行。
"""
from __future__ import annotations

from enum import Enum
from typing import Optional, Tuple

from core.prompts_stage6 import (
    ASK_CHOICES,
    EXTENSIONS,
    PAUSE_CHOICES,
    S6_ASR_RETRY_01,
    S6_ASK_01,
    S6_CLARIFY_01,
    S6_END_01,
    S6_REST_01,
    S6_START_01,
    S6_STOP_01,
    S6_SUMMARY_01,
    S6_THANKS_01,
    THANKS_CHOICES,
    extension_label,
)
from core.state_machine_common import BaseStageMachine


class Stage6State(str, Enum):
    IDLE = "IDLE"
    S6_PICNIC = "S6_PICNIC"
    S6_CHOOSE = "S6_CHOOSE"
    S6_SCENE = "S6_SCENE"
    S6_THANKS = "S6_THANKS"
    S6_PAUSE = "S6_PAUSE"
    S6_END = "S6_END"


class Stage6Machine(BaseStageMachine):
    stage_id = "S6"
    IDLE = Stage6State.IDLE
    END = Stage6State.S6_END
    PAUSE = Stage6State.S6_PAUSE
    ACTIVE_STATES = (Stage6State.S6_PICNIC, Stage6State.S6_CHOOSE,
                     Stage6State.S6_SCENE, Stage6State.S6_THANKS)
    PLAY_STATES = ACTIVE_STATES
    RESTART_STATES = (Stage6State.S6_END, Stage6State.S6_PAUSE,
                      Stage6State.S6_THANKS)
    log_prefix = "stage6"

    def __init__(self, on_state=None, on_prompt=None, on_log=None):
        super().__init__(on_state, on_prompt, on_log)
        self.extension: Optional[str] = None
        self.finished = False

    # ------------------------------------------------------------ 查询
    def choices_visible(self) -> Tuple[str, ...]:
        if self.state is Stage6State.S6_PICNIC:
            return ("continue",)
        if self.state is Stage6State.S6_CHOOSE:
            return ASK_CHOICES
        if self.state is Stage6State.S6_SCENE:
            return THANKS_CHOICES
        if self.state is Stage6State.S6_THANKS:
            return THANKS_CHOICES
        if self.state is Stage6State.S6_PAUSE:
            return PAUSE_CHOICES
        return ()

    def show_help(self) -> bool:
        return self.state in (Stage6State.S6_CHOOSE, Stage6State.S6_SCENE,
                              Stage6State.S6_THANKS)

    def show_no(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_rest(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_restart(self) -> bool:
        return self.state in (Stage6State.S6_END, Stage6State.S6_PAUSE,
                              Stage6State.S6_THANKS)

    # ------------------------------------------------------------ 启动
    def start(self) -> bool:
        if self.state is not Stage6State.IDLE:
            return False
        self._set_state(Stage6State.S6_PICNIC, "start")
        self._emit_prompt(S6_START_01)
        return True

    def summary(self) -> bool:
        if self.state is not Stage6State.S6_PICNIC:
            return False
        self._emit_prompt(S6_SUMMARY_01)
        return True

    def ask_extensions(self) -> bool:
        if self.state not in (Stage6State.S6_PICNIC, Stage6State.S6_THANKS):
            return False
        self._set_state(Stage6State.S6_CHOOSE, "ask_extensions")
        self._emit_prompt(S6_ASK_01)
        return True

    # ------------------------------------------------------------ 儿童选择
    def choose(self, choice: str) -> bool:
        if choice == "stop" or choice == "today_end":
            return self.finish("child_end" if choice == "today_end"
                               else "child_stop")
        if choice == "rest":
            return self.rest("child", prompt_id=S6_REST_01)
        if choice == "no":
            return self.finish("child_no")
        if choice == "help":
            return self.help()

        if self.state is Stage6State.S6_PAUSE:
            if choice == "continue":
                return self.resume()
            if choice == "end":
                return self.finish("pause_end")
            return False

        if self.state is Stage6State.S6_PICNIC and choice == "continue":
            return self.ask_extensions()

        if self.state is Stage6State.S6_CHOOSE:
            if choice in EXTENSIONS:
                return self.choose_extension(choice)
            return False

        if self.state is Stage6State.S6_SCENE and choice in THANKS_CHOICES:
            return self.thanks()
        if self.state is Stage6State.S6_THANKS and choice == "today_end":
            return self.finish("thanks_end")
        return False

    def choose_extension(self, key: str) -> bool:
        if self.state is not Stage6State.S6_CHOOSE or key not in EXTENSIONS:
            return False
        self.extension = key
        info = EXTENSIONS[key]
        self._log("stage6_extension", {"key": key,
                                       "label": extension_label(key)})
        self._set_state(Stage6State.S6_SCENE, f"extension:{key}")
        self._emit_prompt(info["prompt_id"])
        return True

    def thanks(self) -> bool:
        if self.state not in (Stage6State.S6_SCENE, Stage6State.S6_CHOOSE):
            return False
        self._set_state(Stage6State.S6_THANKS, "thanks")
        self._emit_prompt(S6_THANKS_01)
        return True

    def help(self) -> bool:
        if self.state is Stage6State.S6_CHOOSE:
            self._emit_prompt(S6_ASK_01)
            return True
        if self.state is Stage6State.S6_THANKS:
            self._emit_prompt(S6_THANKS_01)
            return True
        return False

    def finish(self, reason: str = "child_end") -> bool:
        if self.state in (Stage6State.IDLE, Stage6State.S6_END):
            return False
        self.finished = True
        self.ended_reason = reason
        self._log("stage6_finish", {"reason": reason,
                                    "extension": self.extension})
        self._set_state(Stage6State.S6_END, f"finish:{reason}")
        self._emit_prompt(S6_END_01)
        return True

    def stop(self, reason: str = "child", prompt_id: Optional[str] = None) -> bool:
        return self.finish(reason)

    # ------------------------------------------------------------ 休息/继续
    def rest(self, reason: str = "child", prompt_id: Optional[str] = None) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self.paused_from = self.state
        self._log("stage6_pause", {"reason": reason, "from": self.state.value})
        self._set_state(Stage6State.S6_PAUSE, f"rest:{reason}")
        self._emit_prompt(prompt_id or S6_REST_01)
        return True

    def resume(self) -> bool:
        if self.state is not Stage6State.S6_PAUSE:
            return False
        target = self.paused_from
        if target in (Stage6State.S6_CHOOSE, Stage6State.S6_SCENE,
                      Stage6State.S6_THANKS):
            self._set_state(target, "resume")
            if target is Stage6State.S6_CHOOSE:
                self._emit_prompt(S6_ASK_01)
            elif target is Stage6State.S6_SCENE and self.extension in EXTENSIONS:
                self._emit_prompt(EXTENSIONS[self.extension]["prompt_id"])
            else:
                self._emit_prompt(S6_THANKS_01)
            return True
        self._set_state(Stage6State.S6_PICNIC, "resume")
        self._emit_prompt(S6_START_01)
        return True

    # ------------------------------------------------------------ 临时提示
    def asr_retry(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("asr_low_confidence", {})
        self._emit_prompt(S6_ASR_RETRY_01)
        return True

    def vision_fallback(self) -> bool:
        return False

    def clarify(self, option_a: str, option_b: str) -> bool:
        self._log("stage6_conflict", {"options": [option_a, option_b]})
        self._emit_prompt(S6_CLARIFY_01)
        return True

    def _reset_stage_state(self) -> None:
        self.extension = None
        self.finished = False

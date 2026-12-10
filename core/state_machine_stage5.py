"""阶段五状态机：我的心情·我们现在需要什么（纯逻辑）。

- 六张状态卡：继续 / 休息 / 帮助 / 换一个 / 不要 / 还不知道；
- 不做情绪识别，不推断“开心/难过/配合”；
- 休息立即进入安静 PAUSE，降低动画与声音；恢复后回到状态卡；
- 帮助可选 T02 掌心安慰位，但不触摸也能继续；
- 不知道也是有效选择，系统不继续追问。
"""
from __future__ import annotations

from enum import Enum
from typing import Optional, Tuple

from core.prompts_stage5 import (
    CHANGE_CHOICES,
    COMFORT_CHOICES,
    HELP_CHOICES,
    MOOD_CHOICES,
    PAUSE_CHOICES,
    S5_ASR_RETRY_01,
    S5_CHANGE_01,
    S5_CLARIFY_01,
    S5_COMFORT_01,
    S5_COMFORT_OK_01,
    S5_CONTINUE_01,
    S5_HELP_01,
    S5_LOOK_01,
    S5_NEXT_01,
    S5_NO_01,
    S5_REST_01,
    S5_START_01,
    S5_STOP_01,
    S5_STORY_01,
    S5_TRANSITION_01,
    S5_UNKNOWN_01,
)
from core.state_machine_common import BaseStageMachine


class Stage5State(str, Enum):
    IDLE = "IDLE"
    S5_ASK = "S5_ASK"
    S5_HELP = "S5_HELP"
    S5_COMFORT = "S5_COMFORT"
    S5_CHANGE = "S5_CHANGE"
    S5_REST = "S5_REST"
    S5_DONE = "S5_DONE"
    S5_TRANSITION = "S5_TRANSITION"
    S5_NEXT = "S5_NEXT"
    S5_END = "S5_END"


class Stage5Machine(BaseStageMachine):
    stage_id = "S5"
    IDLE = Stage5State.IDLE
    END = Stage5State.S5_END
    PAUSE = Stage5State.S5_REST
    ACTIVE_STATES = (Stage5State.S5_ASK, Stage5State.S5_HELP,
                     Stage5State.S5_COMFORT, Stage5State.S5_CHANGE,
                     Stage5State.S5_DONE)
    PLAY_STATES = ACTIVE_STATES + (Stage5State.S5_TRANSITION,
                                   Stage5State.S5_NEXT)
    RESTART_STATES = (Stage5State.S5_END, Stage5State.S5_NEXT,
                      Stage5State.S5_REST)
    log_prefix = "stage5"
    REST_PROMPT_ID = S5_REST_01
    STOP_PROMPT_ID = S5_STOP_01

    def __init__(self, on_state=None, on_prompt=None, on_log=None):
        super().__init__(on_state, on_prompt, on_log)
        self.mood: Optional[str] = None
        self.mood_detail: str = ""
        self.done_prompt: Optional[str] = None
        self.touched_comfort = False

    # ------------------------------------------------------------ 查询
    def choices_visible(self) -> Tuple[str, ...]:
        if self.state is Stage5State.S5_ASK:
            return MOOD_CHOICES
        if self.state is Stage5State.S5_HELP:
            return HELP_CHOICES
        if self.state is Stage5State.S5_COMFORT:
            return COMFORT_CHOICES
        if self.state is Stage5State.S5_CHANGE:
            return CHANGE_CHOICES
        if self.state is Stage5State.S5_REST:
            return PAUSE_CHOICES
        if self.state is Stage5State.S5_DONE:
            return ("continue",)
        if self.state is Stage5State.S5_NEXT:
            return ("end",)
        return ()

    def show_help(self) -> bool:
        return self.state in (Stage5State.S5_ASK, Stage5State.S5_HELP,
                              Stage5State.S5_COMFORT)

    def show_no(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_rest(self) -> bool:
        return self.state in self.PLAY_STATES and self.state is not Stage5State.S5_REST

    def show_restart(self) -> bool:
        return self.state in (Stage5State.S5_END, Stage5State.S5_NEXT,
                              Stage5State.S5_REST)

    def simplified(self) -> bool:
        return self.state is Stage5State.S5_HELP

    # ------------------------------------------------------------ 启动
    def start(self) -> bool:
        if self.state is not Stage5State.IDLE:
            return False
        self._set_state(Stage5State.S5_ASK, "start")
        self._emit_prompt(S5_START_01)
        return True

    # ------------------------------------------------------------ 儿童选择
    def choose(self, choice: str) -> bool:
        if choice == "stop":
            return self.stop("child", prompt_id=S5_STOP_01)
        if choice == "rest":
            return self.choose_mood("m_rest", detail="global_rest")
        if choice == "help":
            return self.choose_mood("m_help")
        if choice == "no":
            return self.choose_mood("m_no")

        if self.state is Stage5State.S5_REST:
            if choice == "continue":
                return self.resume()
            if choice == "end":
                return self.stop("pause_end", prompt_id=S5_STOP_01)
            return False

        if choice in MOOD_CHOICES:
            return self.choose_mood(choice)
        if choice == "comfort":
            return self.comfort()
        if choice in ("story", "look"):
            return self.choose_alternative(choice)
        if choice == "continue":
            if self.state is Stage5State.S5_DONE:
                return self.transition("done_continue")
            return self._ask_again()
        if choice == "end":
            return self.stop("child_end", prompt_id=S5_STOP_01)
        return False

    def choose_mood(self, mood: str, detail: str = "") -> bool:
        if self.state not in self.ACTIVE_STATES and self.state is not Stage5State.S5_ASK:
            return False
        self.mood = mood
        self.mood_detail = detail
        self._log("stage5_mood", {"mood": mood, "detail": detail,
                                  "from": self.state.value})
        if mood == "m_continue":
            self._set_state(Stage5State.S5_DONE, "mood:continue")
            self.done_prompt = S5_CONTINUE_01
            self._emit_prompt(S5_CONTINUE_01)
            return True
        if mood == "m_rest":
            self.paused_from = Stage5State.S5_ASK
            self._set_state(Stage5State.S5_REST, "mood:rest")
            self._emit_prompt(S5_REST_01)
            return True
        if mood == "m_help":
            self._set_state(Stage5State.S5_HELP, "mood:help")
            self._emit_prompt(S5_HELP_01)
            return True
        if mood == "m_change":
            self._set_state(Stage5State.S5_CHANGE, "mood:change")
            self._emit_prompt(S5_CHANGE_01)
            return True
        if mood == "m_no":
            self._set_state(Stage5State.S5_DONE, "mood:no")
            self.done_prompt = S5_NO_01
            self._emit_prompt(S5_NO_01)
            return True
        if mood == "m_unknown":
            # 不知道也可以：不继续追问，保留同一组状态卡。
            self._set_state(Stage5State.S5_ASK, "mood:unknown")
            self._emit_prompt(S5_UNKNOWN_01)
            return True
        return False

    def comfort(self) -> bool:
        if self.state is Stage5State.S5_COMFORT:
            self._emit_prompt(S5_COMFORT_01)
            return True
        if self.state not in (Stage5State.S5_HELP, Stage5State.S5_ASK):
            return False
        self._log("stage5_comfort", {"from": self.state.value})
        self._set_state(Stage5State.S5_COMFORT, "comfort")
        self._emit_prompt(S5_COMFORT_01)
        return True

    def comfort_done(self) -> bool:
        if self.state is not Stage5State.S5_COMFORT:
            return False
        self.touched_comfort = True
        self._emit_prompt(S5_COMFORT_OK_01)
        return True

    def choose_alternative(self, alternative: str) -> bool:
        if self.state is not Stage5State.S5_CHANGE:
            return False
        self.mood_detail = alternative
        self._log("stage5_alternative", {"alternative": alternative})
        self._set_state(Stage5State.S5_DONE, f"alternative:{alternative}")
        self.done_prompt = S5_STORY_01 if alternative == "story" else S5_LOOK_01
        self._emit_prompt(self.done_prompt)
        return True

    def _ask_again(self) -> bool:
        self._set_state(Stage5State.S5_ASK, "ask_again")
        self._emit_prompt(S5_START_01)
        return True

    # ------------------------------------------------------------ 转场
    def transition(self, reason: str = "done") -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("stage5_transition", {"reason": reason, "mood": self.mood})
        self._set_state(Stage5State.S5_TRANSITION, f"transition:{reason}")
        self._emit_prompt(S5_TRANSITION_01)
        return True

    def transition_done(self) -> bool:
        if self.state is not Stage5State.S5_TRANSITION:
            return False
        self._set_state(Stage5State.S5_NEXT, "transition_done")
        self._emit_prompt(S5_NEXT_01)
        return True

    # ------------------------------------------------------------ 休息/继续
    def rest(self, reason: str = "child", prompt_id: Optional[str] = None) -> bool:
        if self.state not in self.PLAY_STATES or self.state is Stage5State.S5_REST:
            return False
        self.paused_from = self.state
        self.mood = self.mood or "m_rest"
        self._log("stage5_pause", {"reason": reason, "from": self.state.value})
        self._set_state(Stage5State.S5_REST, f"rest:{reason}")
        self._emit_prompt(prompt_id or S5_REST_01)
        return True

    def resume(self) -> bool:
        if self.state is not Stage5State.S5_REST:
            return False
        target = self.paused_from
        if target in (Stage5State.S5_NEXT, Stage5State.S5_TRANSITION,
                      Stage5State.S5_DONE):
            self._log("stage5_resume", {"to": target.value})
            self._set_state(target, "resume")
            if target is Stage5State.S5_NEXT:
                self._emit_prompt(S5_NEXT_01)
            elif target is Stage5State.S5_TRANSITION:
                self._emit_prompt(S5_TRANSITION_01)
            else:
                self._emit_prompt(self.done_prompt or S5_CONTINUE_01)
            return True
        self._log("stage5_resume", {"to": "S5_ASK"})
        self._set_state(Stage5State.S5_ASK, "resume")
        self._emit_prompt(S5_START_01)
        return True

    # ------------------------------------------------------------ 临时提示
    def asr_retry(self) -> bool:
        if self.state not in self.ACTIVE_STATES:
            return False
        self._log("asr_low_confidence", {})
        self._emit_prompt(S5_ASR_RETRY_01)
        return True

    def vision_fallback(self) -> bool:
        return False

    def clarify(self, option_a: str, option_b: str) -> bool:
        self._log("stage5_conflict", {"options": [option_a, option_b]})
        self._emit_prompt(S5_CLARIFY_01)
        return True

    def _reset_stage_state(self) -> None:
        self.mood = None
        self.mood_detail = ""
        self.done_prompt = None
        self.touched_comfort = False

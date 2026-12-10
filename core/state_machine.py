"""阶段一状态机：纯逻辑，不依赖 Qt，方便单测。

状态流（对应 STAGE1_PLAN 第 4 节）：

    IDLE → S1_APPEAR → S1_INVITE
    S1_INVITE → S1_HELLO / S1_HIGHFIVE / S1_TRANSITION / S1_PAUSE / S1_HELP
    S1_HELLO → S1_TRANSITION
    S1_HIGHFIVE → S1_HIGHFIVE_OK（触觉确认）/ S1_INVITE（超时）/ S1_PAUSE
    S1_HIGHFIVE_OK → S1_TRANSITION（掌声结束）
    S1_HELP → S1_INVITE
    S1_TRANSITION → S2_STUB
    S1_PAUSE → 回到暂停前状态 / S1_END
    任意普通状态 → S1_END（停止最高优先级）

所有屏幕/语音/手部效果都由 `on_prompt(prompt_id)` 这一个事件发出；
状态机自己不下发语音、不碰机械手。

注意：状态先切换、再发 prompt，这样控制器渲染时看到的是新状态。
"""
from __future__ import annotations

from enum import Enum
from typing import Callable, Optional, Tuple

from core.prompts import (
    S1_ASR_RETRY_01,
    S1_END_01,
    S1_HELLO_01,
    S1_HELP_01,
    S1_HIGHFIVE_CUE_01,
    S1_HIGHFIVE_OK_01,
    S1_HIGHFIVE_WAIT_01,
    S1_HINT_01,
    S1_INTRO_01,
    S1_INVITE_01,
    S1_REST_01,
    S1_REPEAT_01,
    S1_SKIP_01,
    S1_TRANSITION_01,
    S2_STUB_01,
)

PRIMARY_CHOICES: Tuple[str, ...] = ("hello", "highfive", "skip", "rest")
PAUSE_CHOICES: Tuple[str, ...] = ("continue", "end")


class Stage1State(str, Enum):
    IDLE = "IDLE"
    S1_APPEAR = "S1_APPEAR"
    S1_INVITE = "S1_INVITE"
    S1_HELLO = "S1_HELLO"
    S1_HIGHFIVE = "S1_HIGHFIVE"
    S1_HIGHFIVE_OK = "S1_HIGHFIVE_OK"
    S1_HELP = "S1_HELP"
    S1_TRANSITION = "S1_TRANSITION"
    S1_PAUSE = "S1_PAUSE"
    S1_END = "S1_END"
    S2_STUB = "S2_STUB"


class Stage1Machine:
    def __init__(self,
                 on_state: Optional[Callable[[Stage1State, str], None]] = None,
                 on_prompt: Optional[Callable[[str], None]] = None,
                 on_repeat: Optional[Callable[[str], None]] = None,
                 on_transient: Optional[Callable[[str], None]] = None,
                 on_log: Optional[Callable[[str, dict], None]] = None):
        self.on_state = on_state
        self.on_prompt = on_prompt
        self.on_repeat = on_repeat
        self.on_transient = on_transient
        self.on_log = on_log

        self.state = Stage1State.IDLE
        self.last_prompt_id: Optional[str] = None
        self.last_normal_prompt_id: Optional[str] = None
        self.paused_from: Stage1State = Stage1State.S1_INVITE
        self.help_return: Stage1State = Stage1State.S1_INVITE
        self.hint_used = False
        self.ended_reason: Optional[str] = None
        self.choice_count = 0

    # ------------------------------------------------------------ 查询
    @property
    def stage_id(self) -> str:
        return "S2_STUB" if self.state is Stage1State.S2_STUB else "S1"

    def is_ended(self) -> bool:
        return self.state is Stage1State.S1_END

    def choices_visible(self) -> Tuple[str, ...]:
        if self.state is Stage1State.S1_INVITE:
            return PRIMARY_CHOICES
        if self.state is Stage1State.S1_PAUSE:
            return PAUSE_CHOICES
        if self.state is Stage1State.S2_STUB:
            return ("end",)
        return ()

    def show_repeat_help(self) -> bool:
        return self.state in (Stage1State.S1_INVITE, Stage1State.S1_HIGHFIVE,
                              Stage1State.S1_HELP)

    def show_rest_stop(self) -> bool:
        return self.state in (Stage1State.S1_APPEAR, Stage1State.S1_INVITE,
                              Stage1State.S1_HELLO, Stage1State.S1_HIGHFIVE,
                              Stage1State.S1_HIGHFIVE_OK, Stage1State.S1_HELP,
                              Stage1State.S1_TRANSITION, Stage1State.S2_STUB)

    # ------------------------------------------------------------ 启动与推进
    def start(self) -> bool:
        if self.state is not Stage1State.IDLE:
            return False
        self._set_state(Stage1State.S1_APPEAR, "start")
        self._emit_prompt(S1_INTRO_01)
        return True

    def appear_done(self) -> bool:
        if self.state is not Stage1State.S1_APPEAR:
            return False
        self._set_state(Stage1State.S1_INVITE, "appear_done")
        self._emit_prompt(S1_INVITE_01)
        return True

    def response_done(self) -> bool:
        if self.state is not Stage1State.S1_HELLO:
            return False
        self._set_state(Stage1State.S1_TRANSITION, "response_done")
        self._emit_prompt(S1_TRANSITION_01)
        return True

    def transition_done(self) -> bool:
        if self.state is not Stage1State.S1_TRANSITION:
            return False
        self._set_state(Stage1State.S2_STUB, "transition_done")
        self._emit_prompt(S2_STUB_01)
        return True

    def highfive_touched(self) -> bool:
        """触觉确认（或屏幕虚拟击掌）→ 掌声阶段。"""
        if self.state is not Stage1State.S1_HIGHFIVE:
            return False
        self._set_state(Stage1State.S1_HIGHFIVE_OK, "highfive_touched")
        self._emit_prompt(S1_HIGHFIVE_OK_01)
        return True

    def highfive_done(self) -> bool:
        """掌声结束 → 转场。"""
        if self.state is not Stage1State.S1_HIGHFIVE_OK:
            return False
        self._set_state(Stage1State.S1_TRANSITION, "highfive_done")
        self._emit_prompt(S1_TRANSITION_01)
        return True

    def highfive_timeout(self) -> bool:
        """10 秒没有接触 → 回退图卡。"""
        if self.state is not Stage1State.S1_HIGHFIVE:
            return False
        self._set_state(Stage1State.S1_INVITE, "highfive_timeout")
        self._emit_prompt(S1_HIGHFIVE_WAIT_01)
        return True

    def highfive_wait_done(self) -> bool:
        """回退提示说完，重新显示邀请图卡。"""
        if self.state is not Stage1State.S1_INVITE:
            return False
        if self.last_prompt_id != S1_HIGHFIVE_WAIT_01:
            return False
        self._emit_prompt(S1_INVITE_01)
        return True

    def help_done(self) -> bool:
        if self.state is not Stage1State.S1_HELP:
            return False
        self._set_state(Stage1State.S1_INVITE, "help_done")
        self._emit_prompt(S1_INVITE_01)
        return True

    # ------------------------------------------------------------ 儿童选择
    def choose(self, choice: str) -> bool:
        if choice == "stop":
            return self.stop("child")
        if choice == "rest":
            return self.rest("child")
        if choice == "help":
            return self.help()
        if choice == "repeat":
            return self.repeat()

        if self.state is Stage1State.S1_INVITE:
            if choice == "hello":
                return self._hello()
            if choice == "highfive":
                return self._highfive()
            if choice == "skip":
                return self._skip()
            return False

        if self.state is Stage1State.S1_PAUSE:
            if choice == "continue":
                return self.resume()
            if choice == "end":
                return self.end_session("pause_end")
            return False

        if self.state is Stage1State.S2_STUB and choice == "end":
            return self.end_session("stub_end")
        return False

    def help(self) -> bool:
        if self.state is not Stage1State.S1_INVITE:
            return False
        self.help_return = self.state
        self._set_state(Stage1State.S1_HELP, "help")
        self._emit_prompt(S1_HELP_01)
        return True

    def repeat(self) -> bool:
        if self.state in (Stage1State.S1_END, Stage1State.S1_PAUSE,
                          Stage1State.IDLE):
            return False
        if not self.last_normal_prompt_id:
            return False
        self._log("prompt_repeated", {"prompt_id": self.last_normal_prompt_id})
        if self.on_repeat is not None:
            self.on_repeat(self.last_normal_prompt_id)
        return True

    def hint(self) -> bool:
        if self.state is not Stage1State.S1_INVITE or self.hint_used:
            return False
        self.hint_used = True
        self._log("hint_shown", {"prompt_id": S1_HINT_01})
        self._emit_prompt(S1_HINT_01)
        return True

    def asr_low_confidence(self) -> bool:
        if self.state not in (Stage1State.S1_INVITE, Stage1State.S1_HELP):
            return False
        self._log("asr_low_confidence", {})
        if self.on_transient is not None:
            self.on_transient(S1_ASR_RETRY_01)
        return True

    # ------------------------------------------------------------ 高优先级
    def rest(self, reason: str = "child") -> bool:
        if self.state in (Stage1State.IDLE, Stage1State.S1_END,
                          Stage1State.S1_PAUSE):
            return False
        if self.state is Stage1State.S1_HELP:
            self.paused_from = self.help_return
        elif self.state is Stage1State.S2_STUB:
            self.paused_from = Stage1State.S2_STUB
        else:
            # 击掌等待中休息/停止后，一律回到邀请，不恢复等待
            self.paused_from = Stage1State.S1_INVITE
        self._log("pause", {"reason": reason, "from": self.state.value})
        self._set_state(Stage1State.S1_PAUSE, f"rest:{reason}")
        self._emit_prompt(S1_REST_01)
        return True

    def resume(self) -> bool:
        if self.state is not Stage1State.S1_PAUSE:
            return False
        target = self.paused_from
        self._log("resume", {"to": target.value})
        if target is Stage1State.S2_STUB:
            self._set_state(Stage1State.S2_STUB, "resume")
            self._emit_prompt(S2_STUB_01)
        else:
            self._set_state(Stage1State.S1_INVITE, "resume")
            self._emit_prompt(S1_INVITE_01)
        return True

    def stop(self, reason: str = "child") -> bool:
        if self.state is Stage1State.S1_END:
            return False
        self.ended_reason = reason
        self._log("stop", {"reason": reason, "from": self.state.value})
        self._set_state(Stage1State.S1_END, f"stop:{reason}")
        self._emit_prompt(S1_END_01)
        return True

    def end_session(self, reason: str = "adult") -> bool:
        return self.stop(reason)

    def restart(self) -> bool:
        if self.state not in (Stage1State.S1_END, Stage1State.S2_STUB,
                              Stage1State.S1_PAUSE):
            return False
        self._log("restart", {"from": self.state.value})
        self.last_prompt_id = None
        self.last_normal_prompt_id = None
        self.paused_from = Stage1State.S1_INVITE
        self.help_return = Stage1State.S1_INVITE
        self.hint_used = False
        self.ended_reason = None
        self.state = Stage1State.IDLE
        return self.start()

    # ------------------------------------------------------------ 内部
    def _hello(self) -> bool:
        self._set_state(Stage1State.S1_HELLO, "choice:hello")
        self._emit_prompt(S1_HELLO_01)
        return True

    def _highfive(self) -> bool:
        self._set_state(Stage1State.S1_HIGHFIVE, "choice:highfive")
        self._emit_prompt(S1_HIGHFIVE_CUE_01)
        return True

    def _skip(self) -> bool:
        self._set_state(Stage1State.S1_TRANSITION, "choice:skip")
        self._emit_prompt(S1_SKIP_01)
        return True

    def _emit_prompt(self, prompt_id: str) -> None:
        self.last_prompt_id = prompt_id
        # 轻提示和 ASR 反馈是临时提示，不覆盖“当前主台词”。
        if prompt_id not in (S1_REPEAT_01, S1_ASR_RETRY_01, S1_HINT_01):
            self.last_normal_prompt_id = prompt_id
        if self.on_prompt is not None:
            self.on_prompt(prompt_id)

    def _set_state(self, state: Stage1State, reason: str) -> None:
        old = self.state
        self.state = state
        self._log("state_change", {"old": old.value, "new": state.value,
                                   "reason": reason})
        if self.on_state is not None:
            self.on_state(state, reason)

    def _log(self, event: str, fields: dict) -> None:
        if self.on_log is not None:
            self.on_log(event, fields)

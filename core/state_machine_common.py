"""阶段三~六共用状态机基类：纯逻辑，不依赖 Qt。

只负责状态、选项可见性、暂停/停止/重启这些共同部分；
每个阶段自己的回合/选择逻辑放在子类 `choose()` 与 `start()` 里。

所有屏幕/语音/手部效果都由 `on_prompt(prompt_id)` 这一个事件发出；
状态机不直接说话、不碰机械手。
"""
from __future__ import annotations

from enum import Enum
from typing import Callable, Dict, Optional, Tuple


class BaseStageMachine:
    stage_id = "SX"
    ACTIVE_STATES: Tuple[Enum, ...] = ()
    PLAY_STATES: Tuple[Enum, ...] = ()
    RESTART_STATES: Tuple[Enum, ...] = ()
    REST_PROMPT_ID: Optional[str] = None
    STOP_PROMPT_ID: Optional[str] = None

    def __init__(self,
                 on_state: Optional[Callable[[Enum, str], None]] = None,
                 on_prompt: Optional[Callable[[str], None]] = None,
                 on_log: Optional[Callable[[str, dict], None]] = None):
        self.on_state = on_state
        self.on_prompt = on_prompt
        self.on_log = on_log
        self.state: Enum = self.IDLE
        self.paused_from: Enum = self.ACTIVE_STATES[0] if self.ACTIVE_STATES else self.IDLE
        self.last_prompt_id: Optional[str] = None
        self.last_normal_prompt_id: Optional[str] = None
        self.ended_reason: Optional[str] = None
        self.choice_count = 0

    # 子类在类定义里赋值：IDLE 枚举成员。
    IDLE: Enum

    # ------------------------------------------------------------ 查询
    def is_ended(self) -> bool:
        return self.state is self.END

    @property
    def END(self) -> Enum:  # 子类覆盖
        raise NotImplementedError

    def choices_visible(self) -> Tuple[str, ...]:
        return ()

    def show_help(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_no(self) -> bool:
        return self.state in self.ACTIVE_STATES

    def show_rest(self) -> bool:
        return self.state in self.PLAY_STATES

    def show_stop(self) -> bool:
        return self.state not in (self.IDLE, self.END)

    def show_comm_bar(self) -> bool:
        return self.state not in (self.IDLE, self.PAUSE, self.END)

    def show_restart(self) -> bool:
        return self.state in self.RESTART_STATES

    def simplified(self) -> bool:
        return False

    # ------------------------------------------------------------ 高优先级
    def stop(self, reason: str = "child", prompt_id: Optional[str] = None) -> bool:
        if self.state in (self.IDLE, self.END):
            return False
        self.ended_reason = reason
        self._log(f"{self.log_prefix}_stop", {"reason": reason,
                                              "from": self.state.value})
        self._set_state(self.END, f"stop:{reason}")
        final_prompt = prompt_id or self.STOP_PROMPT_ID
        if final_prompt:
            self._emit_prompt(final_prompt)
        return True

    def rest(self, reason: str = "child", prompt_id: Optional[str] = None) -> bool:
        if self.state not in self.PLAY_STATES:
            return False
        self.paused_from = self.state
        self._log(f"{self.log_prefix}_pause", {"reason": reason,
                                               "from": self.state.value})
        self._set_state(self.PAUSE, f"rest:{reason}")
        final_prompt = prompt_id or self.REST_PROMPT_ID
        if final_prompt:
            self._emit_prompt(final_prompt)
        return True

    def restart(self) -> bool:
        if self.state not in self.RESTART_STATES:
            return False
        self._log("restart", {"from": self.state.value})
        self.state = self.IDLE
        self.last_prompt_id = None
        self.last_normal_prompt_id = None
        self.ended_reason = None
        self.paused_from = self.ACTIVE_STATES[0] if self.ACTIVE_STATES else self.IDLE
        self._reset_stage_state()
        return self.start()

    def _reset_stage_state(self) -> None:
        """子类清空自己的回合/选择字段。"""

    @property
    def log_prefix(self) -> str:
        return self.stage_id.lower()

    # ------------------------------------------------------------ 内部
    def _emit_prompt(self, prompt_id: str) -> None:
        self.last_prompt_id = prompt_id
        self.last_normal_prompt_id = prompt_id
        if self.on_prompt is not None:
            self.on_prompt(prompt_id)

    def _set_state(self, state: Enum, reason: str) -> None:
        old = self.state
        self.state = state
        self._log("state_change", {"old": old.value, "new": state.value,
                                   "reason": reason})
        if self.on_state is not None:
            self.on_state(state, reason)

    def _log(self, event: str, fields: Dict) -> None:
        if self.on_log is not None:
            self.on_log(event, fields)

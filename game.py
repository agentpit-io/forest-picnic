"""「你好朋友」最小状态机（纯逻辑，不依赖 Qt，方便单测）。

状态：IDLE → INVITE → WAIT → HELLO/LOOK → WAIT → ... → REST
全局规则：
- REST 优先级最高，任何状态都能进入；
- 休息后 1 秒内停止手部动作（由 HandClient/桥接保证）；
- 无响应只降低提示，不判失败。
"""
from __future__ import annotations

from enum import Enum
from typing import Callable, Optional

from pet_brain import PetBrain


# 只认这几个词；孩子说别的什么都不做
SPEECH_INTENTS = (
    ("hello", ("你好", "您好", "嗨", "哈喽", "在吗", "hello")),
    ("look", ("看看", "看一下", "看下", "看", "手里")),
    ("rest", ("休息", "不玩", "停", "再见", "拜拜")),
)


def match_speech(text: str):
    """把识别文本映射到游戏动作，认不出返回 None。"""
    clean = (text or "").strip().lower()
    if not clean:
        return None
    for intent, words in SPEECH_INTENTS:
        for word in words:
            if word in clean:
                return intent
    return None


class State(str, Enum):
    IDLE = "IDLE"
    INVITE = "INVITE"
    WAIT = "WAIT"
    GRASP = "GRASP"
    HELLO = "HELLO"
    LOOK = "LOOK"
    SOFT_WAIT = "SOFT_WAIT"
    REST = "REST"


class GameStateMachine:
    def __init__(self, hand, brain: PetBrain, logger,
                 on_state: Optional[Callable[[State], None]] = None,
                 on_line: Optional[Callable[[str], None]] = None,
                 on_speak: Optional[Callable[[str], None]] = None,
                 hand_required: bool = False,
                 vision_enabled: bool = True):
        self.hand = hand
        self.brain = brain
        self.logger = logger
        self.on_state = on_state
        self.on_line = on_line
        self.on_speak = on_speak
        self.hand_required = hand_required  # 只用于启动提示，不影响流程推进
        self.vision_enabled = vision_enabled
        self.state = State.IDLE
        self.line = ""
        self.last_choice = ""
        self._hint_said = False

    # ---------- 对外动作 ----------
    def start(self) -> None:
        if self.state is not State.IDLE:
            return
        self.logger.log("app_start")
        self._set_state(State.INVITE, "start")
        self._hand_action("greet")
        self._say("invite")

    def invite_done(self) -> None:
        if self.state is State.INVITE:
            self._set_state(State.WAIT, "invite_done")

    def hello(self) -> None:
        # 软等待阶段只保留「看看/休息」，不再允许「你好」
        if self.state is not State.WAIT:
            return
        self.last_choice = "hello"
        self.logger.log("child_choice", value="hello", input_mode="touch")
        self.logger.log("child_hello")
        self._set_state(State.HELLO, "choice:hello")
        self._hand_action("wave")
        self._say("hello")

    def look(self) -> None:
        """进入视觉抓取理解：先看孩子手里拿了什么，再决定手部回应。"""
        if self.state not in (State.WAIT, State.SOFT_WAIT):
            return
        self.last_choice = "look"
        self.logger.log("child_choice", value="look", input_mode="touch")
        self.logger.log("child_look")
        if not self.vision_enabled:
            # 不开摄像头时退回最朴素的动作：手张开
            self._set_state(State.LOOK, "choice:look:no_vision")
            self._hand_action("open_palm")
            self._say("look")
            return
        self._set_state(State.GRASP, "choice:look")
        # 先张开手给即时反馈；视觉结果回来后若看到东西再补一次挥手
        self._hand_action("open_palm")
        self._say("grasp")

    def grasp_result(self, status: str, label: str = "", line: str = "") -> None:
        """视觉抓取结果：holding / empty / uncertain。"""
        if self.state is not State.GRASP:
            return
        self.logger.log("grasp_result", status=status, object=label)
        if status == "holding":
            self.last_choice = f"grasp:{label}"
            self._hand_action("wave")
            self._set_state(State.LOOK, "grasp:holding")
            text = line or self.brain.grasp_line(label)
            self._say_text(text, source="model" if line else "template")
            return
        # 空的或没看清：不再重复发动作，进入 GRASP 时已经张开过手
        self._set_state(State.WAIT, f"grasp:{status}")
        if line:
            self._say_text(line, source="template")
        elif status == "empty":
            self._say_text("没看到东西", source="template")
        else:
            self._say_text("没看清", source="template")

    def response_done(self) -> None:
        if self.state in (State.HELLO, State.LOOK):
            self._set_state(State.WAIT, "response_done")

    def soft_timeout(self) -> None:
        if self.state is State.WAIT:
            self._set_state(State.SOFT_WAIT, "soft_timeout")

    def rest(self, reason: str = "child") -> None:
        if self.state is State.REST:
            return
        self.logger.log("child_rest" if reason == "child" else "adult_stop", reason=reason)
        self._set_state(State.REST, f"rest:{reason}")
        self.hand.stop_and_rest()
        self._say("rest")

    def on_speech(self, text: str):
        """语音输入：认得出就执行，认不出就什么都不做，不提示失败。"""
        intent = match_speech(text)
        self.logger.log("speech_heard", text=text, intent=intent or "")
        if intent == "hello":
            self.hello()
        elif intent == "look":
            self.look()
        elif intent == "rest":
            self.rest("child")
        return intent

    def hint(self) -> None:
        """WAIT 里一段时间没动静，说一次怎么玩；每次会话只说一次。"""
        if self.state is not State.WAIT or self._hint_said:
            return
        self._hint_said = True
        self._say("hint")

    def replay(self) -> None:
        if self.state is not State.REST:
            return
        self.logger.log("replay")
        self._hint_said = False
        self._set_state(State.INVITE, "replay")
        self._hand_action("greet")
        self._say("invite")

    # ---------- 查询 ----------
    def show_choices(self) -> bool:
        return self.state in (State.WAIT, State.SOFT_WAIT)

    def show_look_button(self) -> bool:
        return self.state in (State.WAIT, State.SOFT_WAIT)

    def show_hello_button(self) -> bool:
        return self.state is State.WAIT

    # ---------- 内部 ----------
    def _set_state(self, state: State, reason: str) -> None:
        old = self.state
        self.state = state
        self.logger.log("state_change", old=old.value, new=state.value, reason=reason)
        if self.on_state is not None:
            self.on_state(state)

    def _say(self, intent: str) -> None:
        self.line = self.brain.line(intent)
        self.logger.log("pet_line", intent=intent, text=self.line, source=self.brain.source(intent))
        if self.on_line is not None:
            self.on_line(self.line)
        self._speak(self.brain.speech_line(intent) if hasattr(self.brain, "speech_line") else self.line)

    def _say_text(self, text: str, source: str = "template") -> None:
        self.line = text
        self.logger.log("pet_line", intent="custom", text=text, source=source)
        if self.on_line is not None:
            self.on_line(text)
        self._speak(text)

    def _speak(self, text: str) -> None:
        """只发声：屏幕上的字保持短，嘴里说的话可以完整一点。"""
        if self.on_speak is not None and text:
            self.on_speak(text)

    def _hand_action(self, name: str) -> bool:
        """手部失败静默：动作进后台队列，绝不因为手部问题阻断或报错。"""
        try:
            self.hand.action(name)
        except Exception:
            self.logger.log("hand_fault", action=name)
        return True

    def upgrade_current_line(self, intent: str) -> bool:
        """模型台词就绪后，用模型版本替换首屏模板台词。"""
        if self.brain.source(intent) != "model":
            return False
        line = self.brain.line(intent)
        if not line or line == self.line:
            return False
        self.line = line
        self.logger.log("pet_line_upgraded", intent=intent, text=line, source="model")
        if self.on_line is not None:
            self.on_line(line)
        return True

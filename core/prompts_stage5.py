"""阶段五台词表：我的心情·我们现在需要什么。

不做情绪识别；六张状态卡只是表达需要的工具。
每种选择都进入对应路径，“还不知道”也是有效选择。
"""
from __future__ import annotations

from typing import Dict, Tuple

from core.prompts import FORBIDDEN_DISPLAY_WORDS, Prompt

STAGE_ID = "S5"
NEXT_STAGE_ID = "S6"

S5_START_01 = "S5_START_01"
S5_CONTINUE_01 = "S5_CONTINUE_01"
S5_REST_01 = "S5_REST_01"
S5_HELP_01 = "S5_HELP_01"
S5_COMFORT_01 = "S5_COMFORT_01"
S5_COMFORT_OK_01 = "S5_COMFORT_OK_01"
S5_CHANGE_01 = "S5_CHANGE_01"
S5_STORY_01 = "S5_STORY_01"
S5_LOOK_01 = "S5_LOOK_01"
S5_NO_01 = "S5_NO_01"
S5_UNKNOWN_01 = "S5_UNKNOWN_01"
S5_ASR_RETRY_01 = "S5_ASR_RETRY_01"
S5_STOP_01 = "S5_STOP_01"
S5_CLARIFY_01 = "S5_CLARIFY_01"
S5_TRANSITION_01 = "S5_TRANSITION_01"
S5_NEXT_01 = "S5_NEXT_01"
S5_HAND_CHOOSE_01 = "S5_HAND_CHOOSE_01"

MOOD_CHOICES: Tuple[str, ...] = ("m_continue", "m_rest", "m_help",
                                 "m_change", "m_no", "m_unknown")
HELP_CHOICES: Tuple[str, ...] = ("comfort", "m_continue", "m_change", "m_no")
COMFORT_CHOICES: Tuple[str, ...] = ("m_continue", "m_change", "m_no", "m_rest")
CHANGE_CHOICES: Tuple[str, ...] = ("story", "look")
PAUSE_CHOICES: Tuple[str, ...] = ("continue", "end")
CHOICES: Tuple[str, ...] = (
    "m_continue", "m_rest", "m_help", "m_change", "m_no", "m_unknown",
    "comfort", "story", "look", "continue", "end", "help", "no", "rest",
    "stop",
)

STAGE5_HAND_ACTIONS = (None, "H05", "H08", "T02")
TRANSIENT_PROMPTS = (S5_HAND_CHOOSE_01, S5_ASR_RETRY_01)

VOCABULARY_STAGE5: Dict[str, str] = {
    "停止": "stop", "停": "stop",
    "休息": "m_rest", "累了": "m_rest", "想休息": "m_rest",
    "不要": "m_no", "不要了": "m_no", "不喜欢": "m_no",
    "帮助": "m_help", "帮我": "m_help", "帮帮我": "m_help",
    "需要帮助": "m_help",
    "继续": "m_continue", "想继续": "m_continue",
    "换一个": "m_change", "换": "m_change",
    "不知道": "m_unknown", "还不知道": "m_unknown",
    "摸摸手": "comfort", "握手": "comfort",
    "听故事": "story", "看图片": "look",
}
HIGH_PRIORITY_STAGE5 = ("stop", "m_rest", "m_no")


PROMPTS: Dict[str, Prompt] = {
    S5_START_01: Prompt(
        prompt_id=S5_START_01,
        voice_text="我想休息一下。你现在想怎样？",
        subtitle="你想怎样？",
        animation="mood_in",
        options=MOOD_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_CONTINUE_01: Prompt(
        prompt_id=S5_CONTINUE_01,
        voice_text="好，我们继续准备。",
        subtitle="继续",
        animation="calm",
        options=("continue",),
        title="现在，你想怎样？",
    ),
    S5_REST_01: Prompt(
        prompt_id=S5_REST_01,
        voice_text="好，我们一起安静一会儿。",
        subtitle="休息",
        animation="rest",
        hand_action_id="H08",
        options=PAUSE_CHOICES,
        voice_on_enter=False,
        title="",
    ),
    S5_HELP_01: Prompt(
        prompt_id=S5_HELP_01,
        voice_text="我在这里，可以帮你。",
        subtitle="需要帮助",
        animation="help_glow",
        hand_action_id="H05",
        options=HELP_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_COMFORT_01: Prompt(
        prompt_id=S5_COMFORT_01,
        voice_text="团团把手停好了。轻轻摸摸这里就可以，不想摸也没关系。",
        subtitle="摸摸团团的手",
        animation="comfort",
        hand_action_id="T02",
        options=COMFORT_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_COMFORT_OK_01: Prompt(
        prompt_id=S5_COMFORT_OK_01,
        voice_text="谢谢你给团团加油。我们可以一起再试一次。",
        subtitle="谢谢你",
        animation="calm",
        options=COMFORT_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_CHANGE_01: Prompt(
        prompt_id=S5_CHANGE_01,
        voice_text="好的，我们换一种玩法。",
        subtitle="换一个",
        animation="mood_in",
        options=CHANGE_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_STORY_01: Prompt(
        prompt_id=S5_STORY_01,
        voice_text="我给你讲一个短短的野餐故事。",
        subtitle="听故事",
        animation="calm",
        options=("m_continue",),
        title="现在，你想怎样？",
    ),
    S5_LOOK_01: Prompt(
        prompt_id=S5_LOOK_01,
        voice_text="我们看看野餐篮里的图片。",
        subtitle="看图片",
        animation="calm",
        options=("m_continue",),
        title="现在，你想怎样？",
    ),
    S5_NO_01: Prompt(
        prompt_id=S5_NO_01,
        voice_text="知道了，我们不做这个。",
        subtitle="不要",
        animation="calm",
        hand_action_id="H08",
        options=("continue",),
        title="现在，你想怎样？",
    ),
    S5_UNKNOWN_01: Prompt(
        prompt_id=S5_UNKNOWN_01,
        voice_text="没关系，不知道也可以。",
        subtitle="还不知道",
        animation="mood_in",
        options=MOOD_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_ASR_RETRY_01: Prompt(
        prompt_id=S5_ASR_RETRY_01,
        voice_text="我没听清，我们也可以点图片。",
        subtitle="没听清，可以点图片",
        animation="mood_in",
        title="现在，你想怎样？",
    ),
    S5_STOP_01: Prompt(
        prompt_id=S5_STOP_01,
        voice_text="好的，今天可以到这里。",
        subtitle="今天先结束",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
        title="",
    ),
    S5_CLARIFY_01: Prompt(
        prompt_id=S5_CLARIFY_01,
        voice_text="我听到两个不一样的想法。你想选哪个？",
        subtitle="你想选哪个？",
        animation="confirm",
        title="现在，你想怎样？",
    ),
    S5_TRANSITION_01: Prompt(
        prompt_id=S5_TRANSITION_01,
        voice_text="谢谢你告诉我。我们可以按你的想法来。",
        subtitle="谢谢你告诉我",
        animation="transition",
        title="现在，你想怎样？",
    ),
    # 手部提前量：只提示“我看到了，你想选哪一张”，绝不替孩子选心情。
    S5_HAND_CHOOSE_01: Prompt(
        prompt_id=S5_HAND_CHOOSE_01,
        voice_text="我看到了。你想选哪一张？",
        subtitle="你想选哪一张？",
        animation="mood_in",
        options=MOOD_CHOICES,
        title="现在，你想怎样？",
    ),
    S5_NEXT_01: Prompt(
        prompt_id=S5_NEXT_01,
        voice_text="我们一起去看看，下次可以在哪里一起玩。",
        subtitle="下一站：走进生活",
        animation="transition",
        options=("end",),
        title="走进生活",
    ),
}

STAGE5_PROMPT_IDS = tuple(PROMPTS)


def get_prompt(prompt_id: str) -> Prompt:
    return PROMPTS[prompt_id]


def validate_stage5_prompts() -> list[str]:
    problems: list[str] = []
    for prompt_id, prompt in PROMPTS.items():
        if prompt.prompt_id != prompt_id:
            problems.append(f"{prompt_id}: prompt_id 字段不一致")
        if not prompt.subtitle:
            problems.append(f"{prompt_id}: 缺字幕")
            continue
        if len(prompt.subtitle) > 12:
            problems.append(f"{prompt_id}: 字幕超过 12 字（{len(prompt.subtitle)}）")
        for word in FORBIDDEN_DISPLAY_WORDS:
            if word in prompt.subtitle:
                problems.append(f"{prompt_id}: 字幕含禁用词「{word}」")
            if word in prompt.voice_text:
                problems.append(f"{prompt_id}: 语音含禁用词「{word}」")
        if not prompt.voice_text:
            problems.append(f"{prompt_id}: 缺语音文本")
        if not prompt.animation:
            problems.append(f"{prompt_id}: 缺屏幕动画")
        if prompt.hand_action_id not in STAGE5_HAND_ACTIONS:
            problems.append(
                f"{prompt_id}: 手部动作不在阶段五白名单 {prompt.hand_action_id}")
        for option in prompt.options:
            if option not in CHOICES:
                problems.append(f"{prompt_id}: 未知选项 {option}")
    return problems


def assert_stage5_prompts_valid() -> None:
    problems = validate_stage5_prompts()
    if problems:
        raise ValueError("阶段五台词表不合格：\n" + "\n".join(problems))

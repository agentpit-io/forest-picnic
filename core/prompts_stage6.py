"""阶段六台词表：走进生活·把野餐带到真实世界。"""
from __future__ import annotations

from typing import Dict, Tuple

from core.prompts import FORBIDDEN_DISPLAY_WORDS, Prompt

STAGE_ID = "S6"

S6_START_01 = "S6_START_01"
S6_SUMMARY_01 = "S6_SUMMARY_01"
S6_ASK_01 = "S6_ASK_01"
S6_KINDERGARTEN_01 = "S6_KINDERGARTEN_01"
S6_HOME_01 = "S6_HOME_01"
S6_FRIENDS_01 = "S6_FRIENDS_01"
S6_THANKS_01 = "S6_THANKS_01"
S6_END_01 = "S6_END_01"
S6_REST_01 = "S6_REST_01"
S6_STOP_01 = "S6_STOP_01"
S6_ASR_RETRY_01 = "S6_ASR_RETRY_01"
S6_CLARIFY_01 = "S6_CLARIFY_01"
S6_HAND_WAVE_01 = "S6_HAND_WAVE_01"
S6_HAND_HIGHFIVE_01 = "S6_HAND_HIGHFIVE_01"

EXTENSIONS: Dict[str, dict] = {
    "kindergarten": {
        "label": "幼儿园点心时间",
        "prompt_id": S6_KINDERGARTEN_01,
        "voice": "可以和老师一起准备点心。",
        "suggestion": "和老师一起选一份点心；孩子指一指、点头或说一说都可以。",
    },
    "home": {
        "label": "和家人准备野餐",
        "prompt_id": S6_HOME_01,
        "voice": "可以和家人一起选水果。",
        "suggestion": "和家人一起选一样水果放进篮子；不想选也可以。",
    },
    "friends": {
        "label": "和朋友一起玩",
        "prompt_id": S6_FRIENDS_01,
        "voice": "可以邀请朋友一起搭积木。",
        "suggestion": "邀请熟悉的人一起摆积木或分享玩具，由孩子决定玩多久。",
    },
}
EXTENSION_ORDER: Tuple[str, ...] = ("kindergarten", "home", "friends")

ASK_CHOICES: Tuple[str, ...] = ("kindergarten", "home", "friends", "today_end")
THANKS_CHOICES: Tuple[str, ...] = ("today_end",)
PAUSE_CHOICES: Tuple[str, ...] = ("continue", "end")
CHOICES: Tuple[str, ...] = (
    "kindergarten", "home", "friends", "today_end", "continue", "end",
    "repeat", "help", "no", "rest", "stop",
)

STAGE6_HAND_ACTIONS = (None, "H05", "H07", "H08")
TRANSIENT_PROMPTS = (S6_HAND_WAVE_01, S6_HAND_HIGHFIVE_01,
                     S6_ASR_RETRY_01)

VOCABULARY_STAGE6: Dict[str, str] = {
    "停止": "stop", "停": "stop",
    "休息": "rest", "不要": "no", "不要了": "no",
    "帮助": "help", "帮我": "help",
    "幼儿园": "kindergarten", "老师": "kindergarten",
    "家里": "home", "家": "home", "家人": "home",
    "朋友": "friends", "和朋友": "friends",
    "结束": "today_end", "今天结束": "today_end", "今天到这里": "today_end",
    "继续": "continue",
}
HIGH_PRIORITY_STAGE6 = ("stop", "rest", "no")


PROMPTS: Dict[str, Prompt] = {
    S6_START_01: Prompt(
        prompt_id=S6_START_01,
        voice_text="我们的野餐准备好了！",
        subtitle="野餐准备好了",
        animation="picnic_in",
        options=("continue",),
        title="下一次，我们在哪里一起玩？",
    ),
    S6_SUMMARY_01: Prompt(
        prompt_id=S6_SUMMARY_01,
        voice_text="我们的野餐准备好了！",
        subtitle="看看我们的野餐",
        animation="picnic_in",
        options=("continue",),
        title="下一次，我们在哪里一起玩？",
    ),
    S6_ASK_01: Prompt(
        prompt_id=S6_ASK_01,
        voice_text="下次你想在哪里一起玩？",
        subtitle="下次在哪里？",
        animation="picnic_in",
        options=ASK_CHOICES,
        title="下一次，我们在哪里一起玩？",
    ),
    S6_KINDERGARTEN_01: Prompt(
        prompt_id=S6_KINDERGARTEN_01,
        voice_text="可以和老师一起准备点心。",
        subtitle="幼儿园点心时间",
        animation="extension",
        options=THANKS_CHOICES,
        title="下一次，我们在哪里一起玩？",
    ),
    S6_HOME_01: Prompt(
        prompt_id=S6_HOME_01,
        voice_text="可以和家人一起选水果。",
        subtitle="和家人准备野餐",
        animation="extension",
        options=THANKS_CHOICES,
        title="下一次，我们在哪里一起玩？",
    ),
    S6_FRIENDS_01: Prompt(
        prompt_id=S6_FRIENDS_01,
        voice_text="可以邀请朋友一起搭积木。",
        subtitle="和朋友一起玩",
        animation="extension",
        options=THANKS_CHOICES,
        title="下一次，我们在哪里一起玩？",
    ),
    S6_THANKS_01: Prompt(
        prompt_id=S6_THANKS_01,
        voice_text="谢谢你和我一起准备野餐。今天的故事先放在这里。",
        subtitle="谢谢你一起玩",
        animation="calm",
        options=THANKS_CHOICES,
        title="彩虹野餐",
    ),
    # 手部提前量：只轻提示，不选择任何现实延伸场景。
    S6_HAND_WAVE_01: Prompt(
        prompt_id=S6_HAND_WAVE_01,
        voice_text="我看到你在挥手。下次你想在哪里一起玩？",
        subtitle="下次在哪里？",
        animation="picnic_in",
        options=ASK_CHOICES,
        title="下一次，我们在哪里一起玩？",
    ),
    S6_HAND_HIGHFIVE_01: Prompt(
        prompt_id=S6_HAND_HIGHFIVE_01,
        voice_text="来，和团团击个掌。",
        subtitle="来击掌吧",
        animation="picnic_in",
        options=ASK_CHOICES,
        title="下一次，我们在哪里一起玩？",
    ),
    S6_END_01: Prompt(
        prompt_id=S6_END_01,
        voice_text="好的，今天玩到这里。",
        subtitle="今天结束",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
        title="",
    ),
    S6_REST_01: Prompt(
        prompt_id=S6_REST_01,
        voice_text="好，我们先休息一下。",
        subtitle="休息中",
        animation="rest",
        hand_action_id="H08",
        options=PAUSE_CHOICES,
        voice_on_enter=False,
        title="",
    ),
    S6_STOP_01: Prompt(
        prompt_id=S6_STOP_01,
        voice_text="好的，今天可以到这里。",
        subtitle="今天先结束",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
        title="",
    ),
    S6_ASR_RETRY_01: Prompt(
        prompt_id=S6_ASR_RETRY_01,
        voice_text="我没听清，我们也可以点图片。",
        subtitle="没听清，可以点图片",
        animation="picnic_in",
        title="下一次，我们在哪里一起玩？",
    ),
    S6_CLARIFY_01: Prompt(
        prompt_id=S6_CLARIFY_01,
        voice_text="我听到两个不一样的想法。你想选哪个？",
        subtitle="你想选哪个？",
        animation="confirm",
        title="下一次，我们在哪里一起玩？",
    ),
}

STAGE6_PROMPT_IDS = tuple(PROMPTS)


def get_prompt(prompt_id: str) -> Prompt:
    return PROMPTS[prompt_id]


def extension_label(key: str) -> str:
    return EXTENSIONS.get(key, {}).get("label", "")


def extension_suggestion(key: str) -> str:
    return EXTENSIONS.get(key, {}).get("suggestion", "")


def validate_stage6_prompts() -> list[str]:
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
        if prompt.hand_action_id not in STAGE6_HAND_ACTIONS:
            problems.append(
                f"{prompt_id}: 手部动作不在阶段六白名单 {prompt.hand_action_id}")
        for option in prompt.options:
            if option not in CHOICES:
                problems.append(f"{prompt_id}: 未知选项 {option}")
    return problems


def assert_stage6_prompts_valid() -> None:
    problems = validate_stage6_prompts()
    if problems:
        raise ValueError("阶段六台词表不合格：\n" + "\n".join(problems))

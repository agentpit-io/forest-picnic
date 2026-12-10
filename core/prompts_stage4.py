"""阶段四台词表：轮流合作·一起布置野餐。"""
from __future__ import annotations

from typing import Dict, Tuple

from core.prompts import FORBIDDEN_DISPLAY_WORDS, Prompt

STAGE_ID = "S4"
NEXT_STAGE_ID = "S5"

S4_START_01 = "S4_START_01"
S4_TURN_TT_01 = "S4_TURN_TT_01"
S4_TURN_CHILD_01 = "S4_TURN_CHILD_01"
S4_ORDER_01 = "S4_ORDER_01"
S4_PLACED_01 = "S4_PLACED_01"
S4_ALL_DONE_01 = "S4_ALL_DONE_01"
S4_HELP_01 = "S4_HELP_01"
S4_CONFIRM_01 = "S4_CONFIRM_01"
S4_ASR_RETRY_01 = "S4_ASR_RETRY_01"
S4_VISION_FALLBACK_01 = "S4_VISION_FALLBACK_01"
S4_REST_01 = "S4_REST_01"
S4_STOP_01 = "S4_STOP_01"
S4_CLARIFY_01 = "S4_CLARIFY_01"
S4_TRANSITION_01 = "S4_TRANSITION_01"
S4_NEXT_01 = "S4_NEXT_01"
S4_HAND_READY_01 = "S4_HAND_READY_01"

# 三个回合：每个回合团团先放一角，孩子/成人共同完成这一块。
ROUNDS: Tuple[Dict[str, str], ...] = (
    {"item": "blanket", "label": "野餐布", "region": "left"},
    {"item": "basket", "label": "篮子", "region": "center"},
    {"item": "food", "label": "食物", "region": "right"},
)
ROUND_ORDER = tuple(round_info["item"] for round_info in ROUNDS)
REGIONS = ("left", "center", "right", "tray", "blanket")

TT_CHOICES: Tuple[str, ...] = ("me", "you", "together", "skip")
CHILD_CHOICES: Tuple[str, ...] = ("ready", "you", "together", "skip")
PLACED_CHOICES: Tuple[str, ...] = ("continue",)
HELP_CHOICES: Tuple[str, ...] = ("ready", "you", "together", "continue")
CONFIRM_CHOICES: Tuple[str, ...] = ("yes", "change")
PAUSE_CHOICES: Tuple[str, ...] = ("continue", "end")
CHOICES: Tuple[str, ...] = (
    "me", "you", "together", "ready", "done", "continue", "skip",
    "yes", "change", "end", "help", "no", "rest", "stop",
)

STAGE4_HAND_ACTIONS = (None, "H02", "H03", "H04", "H05", "H07", "H08")
TRANSIENT_PROMPTS = (S4_HAND_READY_01, S4_ASR_RETRY_01,
                     S4_VISION_FALLBACK_01)

VOCABULARY_STAGE4: Dict[str, str] = {
    "停止": "stop", "停": "stop",
    "休息": "rest", "不要": "no", "不要了": "no",
    "帮助": "help", "帮我": "help", "帮帮我": "help",
    "我来": "me", "轮到我": "me", "我先来": "me",
    "你来": "you", "轮到团团": "you", "你先来": "you",
    "一起": "together", "一起做": "together",
    "放好了": "ready", "好了": "ready", "完成": "ready",
    "继续": "continue", "跳过": "skip", "已经很好": "done",
    "是": "yes", "对": "yes", "换一个": "change",
}
HIGH_PRIORITY_STAGE4 = ("stop", "rest", "no")


PROMPTS: Dict[str, Prompt] = {
    S4_START_01: Prompt(
        prompt_id=S4_START_01,
        voice_text="我们一起铺野餐布。",
        subtitle="一起铺布",
        animation="coop_in",
        hand_action_id="H05",
        options=("me", "you", "together", "skip"),
        title="我们一起布置",
    ),
    S4_TURN_TT_01: Prompt(
        prompt_id=S4_TURN_TT_01,
        voice_text="我先放这一边。",
        subtitle="团团先来",
        animation="tt_turn",
        options=TT_CHOICES,
        title="我们一起布置",
    ),
    S4_TURN_CHILD_01: Prompt(
        prompt_id=S4_TURN_CHILD_01,
        voice_text="现在轮到你。你可以放这里。",
        subtitle="轮到你",
        animation="child_turn",
        hand_action_id="H05",
        options=CHILD_CHOICES,
        title="我们一起布置",
    ),
    S4_ORDER_01: Prompt(
        prompt_id=S4_ORDER_01,
        voice_text="你想先放也可以。",
        subtitle="你可以先来",
        animation="child_turn",
        hand_action_id="H05",
        options=CHILD_CHOICES,
        title="我们一起布置",
    ),
    S4_PLACED_01: Prompt(
        prompt_id=S4_PLACED_01,
        voice_text="我们一起完成了这一块。",
        subtitle="一起完成",
        animation="placed",
        options=PLACED_CHOICES,
        title="我们一起布置",
    ),
    S4_ALL_DONE_01: Prompt(
        prompt_id=S4_ALL_DONE_01,
        voice_text="野餐布布置好啦。",
        subtitle="布置好啦",
        animation="placed",
        options=PLACED_CHOICES,
        title="我们一起布置",
    ),
    S4_HELP_01: Prompt(
        prompt_id=S4_HELP_01,
        voice_text="我来给你一点提示。",
        subtitle="一起试试",
        animation="help_glow",
        hand_action_id="H05",
        options=HELP_CHOICES,
        title="我们一起布置",
    ),
    S4_CONFIRM_01: Prompt(
        prompt_id=S4_CONFIRM_01,
        voice_text="我看到野餐布上有东西。是这个吗？",
        subtitle="是这个吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="我们一起布置",
    ),
    S4_ASR_RETRY_01: Prompt(
        prompt_id=S4_ASR_RETRY_01,
        voice_text="我没听清，我们也可以点图片。",
        subtitle="没听清，可以点图片",
        animation="coop_in",
        title="我们一起布置",
    ),
    S4_VISION_FALLBACK_01: Prompt(
        prompt_id=S4_VISION_FALLBACK_01,
        voice_text="没关系，我们可以点图片。",
        subtitle="可以点图片",
        animation="coop_in",
        title="我们一起布置",
    ),
    S4_REST_01: Prompt(
        prompt_id=S4_REST_01,
        voice_text="可以，我们先停在这里。",
        subtitle="可以暂停",
        animation="rest",
        hand_action_id="H08",
        options=PAUSE_CHOICES,
        voice_on_enter=False,
        title="",
    ),
    S4_STOP_01: Prompt(
        prompt_id=S4_STOP_01,
        voice_text="好的，今天可以到这里。",
        subtitle="今天先结束",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
        title="",
    ),
    S4_CLARIFY_01: Prompt(
        prompt_id=S4_CLARIFY_01,
        voice_text="我听到两个不一样的想法。你想选哪个？",
        subtitle="你想选哪个？",
        animation="confirm",
        title="我们一起布置",
    ),
    S4_TRANSITION_01: Prompt(
        prompt_id=S4_TRANSITION_01,
        voice_text="野餐布准备好了。我们看看大家现在感觉怎么样。",
        subtitle="去看看心情",
        animation="transition",
        title="我们一起布置",
    ),
    # 手部提前量：张开手掌只高亮/轻提示，绝不自动完成回合。
    S4_HAND_READY_01: Prompt(
        prompt_id=S4_HAND_READY_01,
        voice_text="我看到你准备好了。放好了就点一下。",
        subtitle="准备好了",
        animation="coop_in",
        options=CHILD_CHOICES,
        title="我们一起布置",
    ),
    S4_NEXT_01: Prompt(
        prompt_id=S4_NEXT_01,
        voice_text="我们一起去看看心情吧。",
        subtitle="下一站：我的心情",
        animation="transition",
        options=("end",),
        title="我的心情",
    ),
}

STAGE4_PROMPT_IDS = tuple(PROMPTS)


def get_prompt(prompt_id: str) -> Prompt:
    return PROMPTS[prompt_id]


def round_item(index: int) -> str:
    if not ROUNDS:
        return "blanket"
    return ROUNDS[index % len(ROUNDS)]["item"]


def round_label(index: int) -> str:
    if not ROUNDS:
        return "野餐布"
    return ROUNDS[index % len(ROUNDS)]["label"]


def round_region(index: int) -> str:
    if not ROUNDS:
        return "left"
    return ROUNDS[index % len(ROUNDS)]["region"]


def validate_stage4_prompts() -> list[str]:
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
        if prompt.hand_action_id not in STAGE4_HAND_ACTIONS:
            problems.append(
                f"{prompt_id}: 手部动作不在阶段四白名单 {prompt.hand_action_id}")
        for option in prompt.options:
            if option not in CHOICES:
                problems.append(f"{prompt_id}: 未知选项 {option}")
    return problems


def assert_stage4_prompts_valid() -> None:
    problems = validate_stage4_prompts()
    if problems:
        raise ValueError("阶段四台词表不合格：\n" + "\n".join(problems))

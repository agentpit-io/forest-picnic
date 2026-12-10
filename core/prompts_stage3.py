"""阶段三台词表：一起探索·森林里找一找。

一条 prompt 同时绑定字幕、语音、屏幕动画、机械手动作（V2 SY-01）。
字幕最多 12 字，禁止失败/错误/答错等词。
"""
from __future__ import annotations

from typing import Dict, Tuple

from core.prompts import FORBIDDEN_DISPLAY_WORDS, Prompt

STAGE_ID = "S3"
NEXT_STAGE_ID = "S4"

S3_START_01 = "S3_START_01"
S3_FOUND_TARGET_01 = "S3_FOUND_TARGET_01"
S3_FOUND_OTHER_01 = "S3_FOUND_OTHER_01"
S3_ALREADY_01 = "S3_ALREADY_01"
S3_HINT_01 = "S3_HINT_01"
S3_CHANGE_01 = "S3_CHANGE_01"
S3_HELP_01 = "S3_HELP_01"
S3_CONFIRM_01 = "S3_CONFIRM_01"
S3_ASR_RETRY_01 = "S3_ASR_RETRY_01"
S3_VISION_FALLBACK_01 = "S3_VISION_FALLBACK_01"
S3_REST_01 = "S3_REST_01"
S3_STOP_01 = "S3_STOP_01"
S3_CLARIFY_01 = "S3_CLARIFY_01"
S3_TRANSITION_01 = "S3_TRANSITION_01"
S3_NEXT_01 = "S3_NEXT_01"

# 可寻找的桌面道具；区域用于 H02/H03/H04 指向与屏幕高亮。
TARGETS: Dict[str, dict] = {
    "cloth": {"label": "蓝色野餐布", "short": "野餐布", "region": "center"},
    "leaf": {"label": "树叶", "short": "树叶", "region": "left"},
    "rabbit": {"label": "小兔子", "short": "小兔子", "region": "right"},
}
TARGET_ORDER: Tuple[str, ...] = ("cloth", "leaf", "rabbit")
REGIONS: Tuple[str, ...] = ("left", "center", "right", "tray")

# 主路径：我找到了 / 给我提示 / 换一个；找到后可继续或去铺野餐布。
EXPLORE_CHOICES: Tuple[str, ...] = ("found", "hint", "change")
FOUND_CHOICES: Tuple[str, ...] = ("found", "hint", "change", "next")
HELP_CHOICES: Tuple[str, ...] = ("found", "hint", "change", "continue")
CONFIRM_CHOICES: Tuple[str, ...] = ("yes", "change")
PAUSE_CHOICES: Tuple[str, ...] = ("continue", "end")
CHOICES: Tuple[str, ...] = (
    "found", "hint", "change", "next", "cloth", "leaf", "rabbit",
    "continue", "yes", "skip", "end", "help", "no", "rest", "stop",
)

STAGE3_HAND_ACTIONS = (None, "H02", "H03", "H04", "H05", "H07", "H08")

TRANSIENT_PROMPTS = (
    S3_ALREADY_01,
    S3_ASR_RETRY_01,
    S3_VISION_FALLBACK_01,
)

VOCABULARY_STAGE3: Dict[str, str] = {
    "停止": "stop", "停": "stop",
    "休息": "rest", "不要": "no", "不要了": "no",
    "帮助": "help", "帮我": "help", "帮帮我": "help",
    "找到了": "found", "我找到了": "found", "找到": "found",
    "提示": "hint", "给我提示": "hint",
    "换一个": "change", "换": "change",
    "继续": "continue", "跳过": "skip",
    "野餐布": "cloth", "蓝色野餐布": "cloth", "布": "cloth",
    "树叶": "leaf", "叶子": "leaf",
    "兔子": "rabbit", "小兔子": "rabbit",
    "去野餐": "next", "铺野餐布": "next",
}
HIGH_PRIORITY_STAGE3 = ("stop", "rest", "no")


PROMPTS: Dict[str, Prompt] = {
    S3_START_01: Prompt(
        prompt_id=S3_START_01,
        voice_text="野餐还需要一块布。我们一起找找。",
        subtitle="一起找野餐布",
        animation="map_in",
        hand_action_id="H05",
        options=EXPLORE_CHOICES,
        title="一起找一找",
    ),
    S3_FOUND_TARGET_01: Prompt(
        prompt_id=S3_FOUND_TARGET_01,
        voice_text="你发现了蓝色野餐布！",
        subtitle="找到了！",
        animation="found",
        options=FOUND_CHOICES,
        title="一起找一找",
    ),
    S3_FOUND_OTHER_01: Prompt(
        prompt_id=S3_FOUND_OTHER_01,
        voice_text="你发现了树叶。树叶也很漂亮。",
        subtitle="你发现了树叶",
        animation="found_other",
        options=FOUND_CHOICES,
        title="一起找一找",
    ),
    S3_ALREADY_01: Prompt(
        prompt_id=S3_ALREADY_01,
        voice_text="这个我们已经找到啦。",
        subtitle="已经找到啦",
        animation="map_in",
        title="一起找一找",
    ),
    S3_HINT_01: Prompt(
        prompt_id=S3_HINT_01,
        voice_text="我们看看桌子旁边。",
        subtitle="看看桌子旁",
        animation="hint",
        title="一起找一找",
    ),
    S3_CHANGE_01: Prompt(
        prompt_id=S3_CHANGE_01,
        voice_text="好，我们找找别的。",
        subtitle="换一个",
        animation="map_in",
        options=EXPLORE_CHOICES,
        title="一起找一找",
    ),
    S3_HELP_01: Prompt(
        prompt_id=S3_HELP_01,
        voice_text="我来帮你看看。",
        subtitle="一起看看",
        animation="help_glow",
        hand_action_id="H05",
        options=HELP_CHOICES,
        title="一起找一找",
    ),
    S3_CONFIRM_01: Prompt(
        prompt_id=S3_CONFIRM_01,
        voice_text="是这个吗？",
        subtitle="是这个吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="一起找一找",
    ),
    S3_ASR_RETRY_01: Prompt(
        prompt_id=S3_ASR_RETRY_01,
        voice_text="我没听清，我们也可以点图片。",
        subtitle="没听清，可以点图片",
        animation="map_in",
        title="一起找一找",
    ),
    S3_VISION_FALLBACK_01: Prompt(
        prompt_id=S3_VISION_FALLBACK_01,
        voice_text="没关系，我们可以点图片。",
        subtitle="可以点图片",
        animation="map_in",
        title="一起找一找",
    ),
    S3_REST_01: Prompt(
        prompt_id=S3_REST_01,
        voice_text="我们先停一停。",
        subtitle="休息中",
        animation="rest",
        hand_action_id="H08",
        options=PAUSE_CHOICES,
        voice_on_enter=False,
        title="",
    ),
    S3_STOP_01: Prompt(
        prompt_id=S3_STOP_01,
        voice_text="好的，今天可以到这里。",
        subtitle="今天先结束",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
        title="",
    ),
    S3_CLARIFY_01: Prompt(
        prompt_id=S3_CLARIFY_01,
        voice_text="我看到两个不一样的想法。你想选哪个？",
        subtitle="你想选哪个？",
        animation="confirm",
        title="一起找一找",
    ),
    S3_TRANSITION_01: Prompt(
        prompt_id=S3_TRANSITION_01,
        voice_text="我们找到需要的东西啦。接下来一起把野餐布铺好吧。",
        subtitle="去铺野餐布",
        animation="transition",
        title="一起找一找",
    ),
    S3_NEXT_01: Prompt(
        prompt_id=S3_NEXT_01,
        voice_text="野餐布准备好了。我们一起去布置吧。",
        subtitle="下一站：一起布置",
        animation="transition",
        options=("end",),
        title="一起布置",
    ),
}

STAGE3_PROMPT_IDS = tuple(PROMPTS)


def get_prompt(prompt_id: str) -> Prompt:
    return PROMPTS[prompt_id]


def target_label(target: str) -> str:
    return TARGETS.get(target, {}).get("label", "野餐布")


def target_short(target: str) -> str:
    return TARGETS.get(target, {}).get("short", "野餐布")


def target_region(target: str) -> str:
    return TARGETS.get(target, {}).get("region", "center")


def validate_stage3_prompts() -> list[str]:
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
        if prompt.hand_action_id not in STAGE3_HAND_ACTIONS:
            problems.append(
                f"{prompt_id}: 手部动作不在阶段三白名单 {prompt.hand_action_id}")
        for option in prompt.options:
            if option not in CHOICES:
                problems.append(f"{prompt_id}: 未知选项 {option}")
    return problems


def assert_stage3_prompts_valid() -> None:
    problems = validate_stage3_prompts()
    if problems:
        raise ValueError("阶段三台词表不合格：\n" + "\n".join(problems))

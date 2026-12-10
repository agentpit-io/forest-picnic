"""阶段二台词表：野餐篮里放什么。

与阶段一相同的硬约束（V2 SY-01）：
一条 prompt 同时绑定字幕、语音、屏幕动画、机械手动作。

阶段二只允许：
- H05 `open_palm`：孩子选择「帮助」时张开手掌，配合简化图卡；
- H08 `stop` + `rest`：休息、停止、异常时安全归位。
V2 里苹果/香蕉指向的 H02/H04 桥接尚未支持：本模块不定义这两个动作，
控制器只记录 hand_unavailable（pointing_not_supported），不伪造动作。
"""
from __future__ import annotations

from typing import Dict, Tuple

from core.prompts import (
    FORBIDDEN_DISPLAY_WORDS,
    Prompt,
)

STAGE_ID = "S2"
NEXT_STAGE_ID = "S3_STUB"

S2_START_01 = "S2_START_01"
S2_LOOK_01 = "S2_LOOK_01"
S2_SCAN_RETRY_01 = "S2_SCAN_RETRY_01"
S2_APPLE_01 = "S2_APPLE_01"
S2_BANANA_01 = "S2_BANANA_01"
S2_COOKIE_01 = "S2_COOKIE_01"
S2_ITEM_ADDED_01 = "S2_ITEM_ADDED_01"
S2_NONE_01 = "S2_NONE_01"
S2_MORE_01 = "S2_MORE_01"
S2_ALREADY_01 = "S2_ALREADY_01"
S2_REMOVE_01 = "S2_REMOVE_01"
S2_HELP_01 = "S2_HELP_01"
S2_NO_01 = "S2_NO_01"
S2_REST_01 = "S2_REST_01"
S2_STOP_01 = "S2_STOP_01"
S2_ASR_RETRY_01 = "S2_ASR_RETRY_01"
S2_VISION_FALLBACK_01 = "S2_VISION_FALLBACK_01"
S2_CONFIRM_APPLE_01 = "S2_CONFIRM_APPLE_01"
S2_CONFIRM_BANANA_01 = "S2_CONFIRM_BANANA_01"
S2_CONFIRM_COOKIE_01 = "S2_CONFIRM_COOKIE_01"
S2_CONFIRM_ITEM_01 = "S2_CONFIRM_ITEM_01"
S2_CONFIRM_ENOUGH_01 = "S2_CONFIRM_ENOUGH_01"
S2_CONFIRM_NONE_01 = "S2_CONFIRM_NONE_01"
S2_CONFIRM_SKIP_01 = "S2_CONFIRM_SKIP_01"
S2_TRANSITION_01 = "S2_TRANSITION_01"
S2_NEXT_01 = "S2_NEXT_01"
S2_HAND_IN_01 = "S2_HAND_IN_01"

# 主图卡 / 固定沟通栏动作
# 第二幕主路径是「把真实玩具放进篮子 → 摄像头识别 → 图卡确认」，
# 不再让孩子从苹果/香蕉两张固定卡片里二选一。
PRIMARY_CHOICES: Tuple[str, ...] = ("ready", "none")
AFTER_ADD_CHOICES: Tuple[str, ...] = ("continue", "enough", "change")
NONE_CHOICES: Tuple[str, ...] = ("continue", "enough", "skip")
CONFIRM_CHOICES: Tuple[str, ...] = ("yes", "change")
HELP_CHOICES: Tuple[str, ...] = ("ready", "none", "continue")
PAUSE_CHOICES: Tuple[str, ...] = ("continue", "end")

# 仍保留苹果/香蕉作为语音或视觉识别出的普通标签，但不在首屏当固定选项。
TOUCH_ITEMS: Tuple[str, ...] = ("apple", "banana")
BASKET_ITEMS: Tuple[str, ...] = ("apple", "banana", "cookie")

CHOICES = (
    "ready", "apple", "banana", "none", "enough", "change", "yes",
    "continue", "skip", "end", "help", "no", "rest", "stop",
)
CONFIRMABLE = ("apple", "banana", "cookie", "enough", "none", "skip")

STAGE2_HAND_ACTIONS = (None, "H05", "H08")

TRANSIENT_PROMPTS = (
    S2_HAND_IN_01,
    S2_LOOK_01,
    S2_SCAN_RETRY_01,
    S2_ASR_RETRY_01,
    S2_VISION_FALLBACK_01,
    S2_ALREADY_01,
)

ITEM_PROMPTS: Dict[str, str] = {
    "apple": S2_APPLE_01,
    "banana": S2_BANANA_01,
    "cookie": S2_COOKIE_01,
}

CONFIRM_PROMPTS: Dict[str, str] = {
    "apple": S2_CONFIRM_APPLE_01,
    "banana": S2_CONFIRM_BANANA_01,
    "cookie": S2_CONFIRM_COOKIE_01,
    "enough": S2_CONFIRM_ENOUGH_01,
    "none": S2_CONFIRM_NONE_01,
    "skip": S2_CONFIRM_SKIP_01,
}


# 阶段二按键说话词表：苹果 / 香蕉 / 不要 / 帮帮我 / 休息 / 停止 / 够了，
# 另外加入确认流程需要的「是 / 换一个 / 继续 / 跳过 / 先不放 / 饼干」。
VOCABULARY_STAGE2: Dict[str, str] = {
    "停止": "stop",
    "停": "stop",
    "休息": "rest",
    "不要": "no",
    "不要了": "no",
    "帮助": "help",
    "帮我": "help",
    "帮帮我": "help",
    "苹果": "apple",
    "红苹果": "apple",
    "香蕉": "banana",
    "黄香蕉": "banana",
    "饼干": "cookie",
    "够了": "enough",
    "够": "enough",
    "先不放": "none",
    "不放": "none",
    "换一个": "change",
    "换": "change",
    "是": "yes",
    "对": "yes",
    "好的": "yes",
    "继续选": "continue",
    "继续": "continue",
    "跳过": "skip",
}

# 「不要 / 停 / 休息」是阶段二的高优先级意图，识别到后立即响应。
HIGH_PRIORITY_STAGE2 = ("stop", "rest", "no")


PROMPTS: Dict[str, Prompt] = {
    S2_START_01: Prompt(
        prompt_id=S2_START_01,
        voice_text="野餐篮还空着。把想带的玩具放进篮子，我来看看。",
        subtitle="把玩具放进篮子",
        animation="basket_in",
        options=PRIMARY_CHOICES,
        title="野餐篮放什么？",
    ),
    # 孩子点「放好啦」后的临时提示；识别成功会被确认卡替换，失败会回到主提示。
    S2_LOOK_01: Prompt(
        prompt_id=S2_LOOK_01,
        voice_text="我看看篮子里有什么。",
        subtitle="我看看…",
        animation="basket_wait",
        options=("none",),
        title="野餐篮放什么？",
    ),
    S2_SCAN_RETRY_01: Prompt(
        prompt_id=S2_SCAN_RETRY_01,
        voice_text="把玩具放稳一点，再点放好啦。",
        subtitle="放稳一点，再试一次",
        animation="basket_in",
        options=PRIMARY_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_APPLE_01: Prompt(
        prompt_id=S2_APPLE_01,
        voice_text="苹果放进篮子里啦。",
        subtitle="苹果",
        animation="item_added",
        options=AFTER_ADD_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_BANANA_01: Prompt(
        prompt_id=S2_BANANA_01,
        voice_text="好，香蕉也很适合。",
        subtitle="香蕉",
        animation="item_added",
        options=AFTER_ADD_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_COOKIE_01: Prompt(
        prompt_id=S2_COOKIE_01,
        voice_text="饼干也放进篮子里啦。",
        subtitle="饼干",
        animation="item_added",
        options=AFTER_ADD_CHOICES,
        title="野餐篮放什么？",
    ),
    # 任意物品识别后的通用回执；控制器会把字幕/语音替换成识别到的中文标签。
    S2_ITEM_ADDED_01: Prompt(
        prompt_id=S2_ITEM_ADDED_01,
        voice_text="放进篮子里啦。",
        subtitle="放进篮子啦",
        animation="item_added",
        options=AFTER_ADD_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_NONE_01: Prompt(
        prompt_id=S2_NONE_01,
        voice_text="可以，我们等一会儿。",
        subtitle="先不放",
        animation="basket_wait",
        options=NONE_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_MORE_01: Prompt(
        prompt_id=S2_MORE_01,
        voice_text="还想再放一个吗？放好后点放好啦。",
        subtitle="还想再放一个吗？",
        animation="cards_in",
        options=PRIMARY_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_ALREADY_01: Prompt(
        prompt_id=S2_ALREADY_01,
        voice_text="这个已经在篮子里啦。",
        subtitle="已经在篮子里",
        animation="basket_wait",
        title="野餐篮放什么？",
    ),
    S2_REMOVE_01: Prompt(
        prompt_id=S2_REMOVE_01,
        voice_text="好，我们换一个。",
        subtitle="换一个",
        animation="basket_wait",
        options=PRIMARY_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_HELP_01: Prompt(
        prompt_id=S2_HELP_01,
        voice_text="我来帮你看看。",
        subtitle="一起看看",
        animation="help_glow",
        hand_action_id="H05",
        options=HELP_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_NO_01: Prompt(
        prompt_id=S2_NO_01,
        voice_text="好的，不要也可以。",
        subtitle="不要也可以",
        animation="basket_wait",
        hand_action_id="H08",
        options=PRIMARY_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_REST_01: Prompt(
        prompt_id=S2_REST_01,
        voice_text="好，我们暂停一下。",
        subtitle="休息中",
        animation="rest",
        hand_action_id="H08",
        options=PAUSE_CHOICES,
        voice_on_enter=False,
    ),
    S2_STOP_01: Prompt(
        prompt_id=S2_STOP_01,
        voice_text="好的，今天可以到这里。",
        subtitle="今天先结束",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
    ),
    S2_ASR_RETRY_01: Prompt(
        prompt_id=S2_ASR_RETRY_01,
        voice_text="我没听清，我们也可以点图片。",
        subtitle="没听清，可以点图片",
        animation="cards_keep",
        title="野餐篮放什么？",
    ),
    S2_VISION_FALLBACK_01: Prompt(
        prompt_id=S2_VISION_FALLBACK_01,
        voice_text="没关系，我们可以点图片。",
        subtitle="可以点图片",
        animation="cards_keep",
        title="野餐篮放什么？",
    ),
    S2_CONFIRM_APPLE_01: Prompt(
        prompt_id=S2_CONFIRM_APPLE_01,
        voice_text="你放了苹果。对吗？",
        subtitle="你放了苹果。对吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_CONFIRM_BANANA_01: Prompt(
        prompt_id=S2_CONFIRM_BANANA_01,
        voice_text="你放了香蕉。对吗？",
        subtitle="你放了香蕉。对吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_CONFIRM_COOKIE_01: Prompt(
        prompt_id=S2_CONFIRM_COOKIE_01,
        voice_text="你放了饼干，对吗？",
        subtitle="你放了饼干。对吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    # 任意物品确认卡；控制器会把字幕/语音替换成识别到的中文标签。
    S2_CONFIRM_ITEM_01: Prompt(
        prompt_id=S2_CONFIRM_ITEM_01,
        voice_text="是这个吗？",
        subtitle="是这个吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_CONFIRM_ENOUGH_01: Prompt(
        prompt_id=S2_CONFIRM_ENOUGH_01,
        voice_text="现在就够了吗？",
        subtitle="够了吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_CONFIRM_NONE_01: Prompt(
        prompt_id=S2_CONFIRM_NONE_01,
        voice_text="先不放，对吗？",
        subtitle="先不放，对吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_CONFIRM_SKIP_01: Prompt(
        prompt_id=S2_CONFIRM_SKIP_01,
        voice_text="我们要跳过吗？",
        subtitle="跳过吗？",
        animation="confirm",
        options=CONFIRM_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_TRANSITION_01: Prompt(
        prompt_id=S2_TRANSITION_01,
        voice_text="篮子准备好了。我们去找找还需要什么吧。",
        subtitle="去找找还需要什么",
        animation="transition",
        title="野餐篮放什么？",
    ),
    # 手部提前量：只提示“我看到手在篮子这里”，绝不说“放进去了”。
    S2_HAND_IN_01: Prompt(
        prompt_id=S2_HAND_IN_01,
        voice_text="我看到你的手在篮子这里。放稳一点，我来看看。",
        subtitle="我看到啦",
        animation="basket_wait",
        options=PRIMARY_CHOICES,
        title="野餐篮放什么？",
    ),
    S2_NEXT_01: Prompt(
        prompt_id=S2_NEXT_01,
        voice_text="我们一起去森林里找找吧。",
        subtitle="下一站：一起探索",
        animation="stub",
        options=("end",),
        title="一起探索",
    ),
}

STAGE2_PROMPT_IDS = tuple(PROMPTS)


def get_prompt(prompt_id: str) -> Prompt:
    return PROMPTS[prompt_id]


def validate_stage2_prompts() -> list[str]:
    """返回问题列表；空列表表示阶段二台词表合格。"""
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
        if prompt.hand_action_id not in STAGE2_HAND_ACTIONS:
            problems.append(
                f"{prompt_id}: 手部动作不在阶段二白名单 {prompt.hand_action_id}")
        for option in prompt.options:
            if option not in CHOICES:
                problems.append(f"{prompt_id}: 未知选项 {option}")
    return problems


def assert_stage2_prompts_valid() -> None:
    problems = validate_stage2_prompts()
    if problems:
        raise ValueError("阶段二台词表不合格：\n" + "\n".join(problems))

"""阶段一台词表：一条 prompt 同时绑定字幕、语音、屏幕动画、机械手动作。

硬约束（V2 SY-01）：
屏幕、语音、机械手必须由同一个 prompt_id 触发，不能各自偷偷触发。

约定：
- subtitle 是屏幕字，最多 12 字；
- voice_text 是团团嘴里说的话，可以比字幕完整；
- hand_action_id 只允许 None / H01 / H08；
- voice_on_enter=False 用于「休息/停止」：高优先级动作要求立即静音，
  不再起新的台词（字幕仍然显示）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

STAGE_ID = "S1"
STAGE2_STUB_ID = "S2_STUB"

S1_INTRO_01 = "S1_INTRO_01"
S1_INVITE_01 = "S1_INVITE_01"
S1_HELLO_01 = "S1_HELLO_01"
S1_HIGHFIVE_CUE_01 = "S1_HIGHFIVE_CUE_01"
S1_HIGHFIVE_OK_01 = "S1_HIGHFIVE_OK_01"
S1_HIGHFIVE_WAIT_01 = "S1_HIGHFIVE_WAIT_01"
S1_SKIP_01 = "S1_SKIP_01"
S1_REST_01 = "S1_REST_01"
S1_HINT_01 = "S1_HINT_01"
S1_REPEAT_01 = "S1_REPEAT_01"
S1_HELP_01 = "S1_HELP_01"
S1_TRANSITION_01 = "S1_TRANSITION_01"
S1_END_01 = "S1_END_01"
S1_ASR_RETRY_01 = "S1_ASR_RETRY_01"
S2_STUB_01 = "S2_STUB_01"

# 主图卡与工具栏动作
CHOICES = ("hello", "highfive", "skip", "rest", "help", "repeat", "continue", "end", "stop")
PRIMARY_CHOICES = ("hello", "highfive", "skip", "rest")
ALLOWED_HAND_ACTIONS = (None, "H01", "H08", "H09")


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    voice_text: str
    subtitle: str
    animation: str
    hand_action_id: Optional[str] = None
    options: Tuple[str, ...] = ()
    voice_on_enter: bool = True
    interruptible: bool = True
    voice_profile_id: str = "tuantuan_zh_cn_v1"
    character: str = "团团"
    audio_asset: Optional[str] = None
    title: str = ""

    def to_dict(self) -> dict:
        return {
            "prompt_id": self.prompt_id,
            "character": self.character,
            "voice_profile_id": self.voice_profile_id,
            "voice_text": self.voice_text,
            "subtitle": self.subtitle,
            "audio_asset": self.audio_asset,
            "subtitle_id": self.prompt_id,
            "screen_animation": self.animation,
            "hand_action_id": self.hand_action_id,
            "interruptible": self.interruptible,
            "voice_on_enter": self.voice_on_enter,
            "options": list(self.options),
            "title": self.title,
        }


PROMPTS: Dict[str, Prompt] = {
    S1_INTRO_01: Prompt(
        prompt_id=S1_INTRO_01,
        voice_text="你好，我是团团。今天，我们要给新来的小兔米米准备一场欢迎野餐。",
        subtitle="你好，我是团团。",
        animation="appear",
        hand_action_id="H08",
        title="团团来啦",
    ),
    S1_INVITE_01: Prompt(
        prompt_id=S1_INVITE_01,
        voice_text="你愿意加入野餐小队，和我一起准备吗？",
        subtitle="加入野餐小队？",
        animation="cards_in",
        hand_action_id="H08",
        options=PRIMARY_CHOICES,
        title="团团来啦",
    ),
    S1_HELLO_01: Prompt(
        prompt_id=S1_HELLO_01,
        voice_text="你好！欢迎你加入野餐小队。",
        subtitle="你好！",
        animation="happy",
        hand_action_id="H01",
    ),
    S1_HIGHFIVE_CUE_01: Prompt(
        prompt_id=S1_HIGHFIVE_CUE_01,
        voice_text="愿意加入的话，我们击掌吧！把手放到团团的手上。",
        subtitle="来击掌吧",
        animation="highfive_wait",
        hand_action_id="H09",
    ),
    S1_HIGHFIVE_OK_01: Prompt(
        prompt_id=S1_HIGHFIVE_OK_01,
        voice_text="击掌成功！欢迎你加入野餐小队！",
        subtitle="击掌成功！",
        animation="happy",
        hand_action_id="H08",
    ),
    S1_HIGHFIVE_WAIT_01: Prompt(
        prompt_id=S1_HIGHFIVE_WAIT_01,
        voice_text="没关系，我们也可以点图片。",
        subtitle="可以点图片",
        animation="cards_keep",
        hand_action_id="H08",
    ),
    S1_SKIP_01: Prompt(
        prompt_id=S1_SKIP_01,
        voice_text="好的，我们去看看野餐篮。",
        subtitle="去看看野餐篮",
        animation="transition",
        hand_action_id="H08",
    ),
    S1_REST_01: Prompt(
        prompt_id=S1_REST_01,
        voice_text="好，我们先休息。",
        subtitle="休息中",
        animation="rest",
        hand_action_id="H08",
        options=("continue", "end"),
        voice_on_enter=False,
    ),
    S1_HINT_01: Prompt(
        prompt_id=S1_HINT_01,
        voice_text="我在这里。",
        subtitle="我在这里。",
        animation="hint_glow",
        hand_action_id=None,
    ),
    S1_REPEAT_01: Prompt(
        prompt_id=S1_REPEAT_01,
        voice_text="",  # 重播当前台词，由控制器填充
        subtitle="",    # 重播当前字幕，由控制器填充
        animation="subtitle_flash",
        hand_action_id=None,
    ),
    S1_HELP_01: Prompt(
        prompt_id=S1_HELP_01,
        voice_text="可以点你好、看一看、跳过，也可以休息。",
        subtitle="我来告诉你",
        animation="help_glow",
        hand_action_id=None,
    ),
    S1_TRANSITION_01: Prompt(
        prompt_id=S1_TRANSITION_01,
        voice_text="谢谢你来陪我。我们一起看看野餐要准备什么吧。",
        subtitle="谢谢你陪我",
        animation="transition",
        hand_action_id="H08",
    ),
    S1_END_01: Prompt(
        prompt_id=S1_END_01,
        voice_text="好的，我们停在这里。野餐还在这里。",
        subtitle="今天到这里",
        animation="end",
        hand_action_id="H08",
        options=("end",),
        voice_on_enter=False,
    ),
    S1_ASR_RETRY_01: Prompt(
        prompt_id=S1_ASR_RETRY_01,
        voice_text="我没听清，我们也可以点图片。",
        subtitle="没听清，可以点图片",
        animation="cards_keep",
        hand_action_id=None,
    ),
    S2_STUB_01: Prompt(
        prompt_id=S2_STUB_01,
        voice_text="野餐篮还空着，我们下次再来准备吧。",
        subtitle="野餐篮还空着",
        animation="stub",
        hand_action_id=None,
        options=("end",),
        title="野餐篮",
    ),
}

STAGE1_PROMPT_IDS = tuple(
    prompt_id for prompt_id in PROMPTS if prompt_id != S2_STUB_01
)

FORBIDDEN_DISPLAY_WORDS = (
    "失败", "错误", "答错", "红叉", "扣分", "倒计时", "不及格", "你真笨",
)


def get_prompt(prompt_id: str) -> Prompt:
    return PROMPTS[prompt_id]


def validate_prompts() -> list[str]:
    """返回问题列表；空列表表示台词表合格。测试和启动自检共用。"""
    problems: list[str] = []
    seen: set[str] = set()
    for prompt_id, prompt in PROMPTS.items():
        if prompt.prompt_id != prompt_id:
            problems.append(f"{prompt_id}: prompt_id 字段不一致")
        if prompt_id in seen:
            problems.append(f"{prompt_id}: 重复")
        seen.add(prompt_id)

        # S1_REPEAT_01 是“重播当前台词”的模板，字幕/语音在运行时填充。
        if prompt_id == S1_REPEAT_01:
            if not prompt.animation:
                problems.append(f"{prompt_id}: 缺屏幕动画")
            if prompt.hand_action_id not in ALLOWED_HAND_ACTIONS:
                problems.append(f"{prompt_id}: 手部动作不在白名单 {prompt.hand_action_id}")
            continue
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
        if not prompt.voice_text and prompt_id != S1_REPEAT_01:
            problems.append(f"{prompt_id}: 缺语音文本")
        if not prompt.animation:
            problems.append(f"{prompt_id}: 缺屏幕动画")
        if prompt.hand_action_id not in ALLOWED_HAND_ACTIONS:
            problems.append(f"{prompt_id}: 手部动作不在白名单 {prompt.hand_action_id}")
        for option in prompt.options:
            if option not in CHOICES:
                problems.append(f"{prompt_id}: 未知选项 {option}")
    return problems


def assert_prompts_valid() -> None:
    problems = validate_prompts()
    if problems:
        raise ValueError("台词表不合格：\n" + "\n".join(problems))

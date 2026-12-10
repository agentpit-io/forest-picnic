"""阶段二物品中文标签：视觉识别、状态机、界面共用。

识别结果不写死类别，只要求是简短中文名词（手机、鼠标、矿泉水、水杯……）。
本模块负责：

- 去掉「一个 / 一瓶 / 这个」等口语量词和标点；
- 拒绝人物/身体/情绪相关标签，避免把儿童或成人当成物品；
- 拒绝和游戏按钮冲突的词（继续、够了、休息、停止……）；
- 限制长度，保证字幕和图卡不会被长句撑爆。
"""
from __future__ import annotations

import re

MAX_LABEL_CHARS = 12

# 和游戏按钮/流程冲突的词，不能当成篮内物品。
RESERVED_LABELS = frozenset({
    "none", "unknown", "empty", "null", "无", "没有", "空", "不确定",
    "继续", "继续选", "够了", "够", "不要", "不要了", "帮助", "帮帮我",
    "休息", "停止", "停", "跳过", "先不放", "不放", "换一个", "换",
    "是", "对", "好的", "结束", "回到开始",
})

# 人物、身体、情绪相关标签一律拒绝；视觉只做物品类别。
# 单字用精确匹配，避免把「手机/鼠标/手套」这类物品误杀。
FORBIDDEN_EXACT_LABELS = frozenset({
    "人", "脸", "手", "指", "男", "女", "眼", "嘴", "头发",
    "person", "face", "hand", "child", "emotion",
})
FORBIDDEN_LABEL_PARTS = (
    "儿童", "孩子", "宝宝", "表情", "情绪", "年龄", "注视",
    "身体", "人脸", "手掌", "手指", "人手", "人的手",
)

# 固定野餐道具统一成内部 ID，复用原有苹果/香蕉/饼干图卡；
# 其余物品保留中文名，作为篮子里的通用标签卡。
_CANONICAL_ALIASES = {
    "苹果": "apple", "红苹果": "apple", "apple": "apple",
    "香蕉": "banana", "黄香蕉": "banana", "banana": "banana",
    "饼干": "cookie", "曲奇": "cookie", "biscuit": "cookie", "cookie": "cookie",
    "矿泉水": "矿泉水", "矿泉水瓶": "矿泉水", "瓶装水": "矿泉水",
    "水瓶": "矿泉水", "water bottle": "矿泉水",
    "水杯": "水杯", "杯子": "水杯", "cup": "水杯",
    "手机": "手机", "智能手机": "手机", "phone": "手机",
    "鼠标": "鼠标", "mouse": "鼠标",
    # 模型偶尔会先答英文；统一成界面上的中文标签。
    "car": "小汽车", "toy car": "小汽车", "toy": "玩具",
    "doll": "玩偶", "teddy": "毛绒玩具", "teddy bear": "毛绒玩具",
    "stuffed animal": "毛绒玩具", "plush": "毛绒玩具",
    "block": "积木", "blocks": "积木", "lego": "积木",
    "ball": "球", "book": "书", "pen": "笔", "pencil": "铅笔",
    "bottle": "矿泉水",
}

# 常见口语量词/指示词前缀，只剥一层。
_STRIP_PREFIXES = (
    "一个", "一只", "一瓶", "一杯", "一部", "一台", "一本",
    "这个", "那个", "这是", "那是", "我的", "你的",
)

_ALLOWED_CHARS = re.compile(r"^[一-鿿A-Za-z0-9·\- ]{1,%d}$" % MAX_LABEL_CHARS)
_PUNCT = "。.,，！!？?、:：;；\"'“”‘’()（）[]【】{}<>《》 \t\r\n"


def normalize_item_label(raw) -> str:
    """把模型/语音给的原词整理成可显示的中文标签；不合法时返回空串。"""
    text = str(raw or "").strip()
    text = re.sub(r"\s+", " ", text)
    text = text.strip(_PUNCT)
    for prefix in _STRIP_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix):
            text = text[len(prefix):].strip(_PUNCT)
            break
    if not text:
        return ""
    alias_key = text.lower() if text.isascii() else text
    text = _CANONICAL_ALIASES.get(alias_key, text)
    lowered = text.lower()
    if lowered in RESERVED_LABELS or text in RESERVED_LABELS:
        return ""
    if lowered in FORBIDDEN_EXACT_LABELS:
        return ""
    if any(word in text for word in FORBIDDEN_LABEL_PARTS):
        return ""
    if not _ALLOWED_CHARS.match(text):
        return ""
    return text


def is_valid_item_label(raw) -> bool:
    return bool(normalize_item_label(raw))

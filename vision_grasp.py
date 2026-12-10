"""视觉抓取理解：判断孩子手里是否拿着物品，并用一个词描述它。

只做“看画面里有没有手/物品”这一件事：
- 不识别身份、不判断情绪、不评分；
- 看不清就返回 uncertain，由屏幕按钮兜底；
- 图片只在内存中传给模型，不落盘。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Optional

from model_client import ModelClient, ModelError

ALLOWED_OBJECTS = ("兔子", "熊", "球", "杯子", "笔", "积木", "玩具", "手机", "其他")

PROMPT = (
    "你在看一个儿童桌面游戏的摄像头画面。只判断：孩子手里是否拿着一个物品/玩具？"
    "如果拿着，用一个词说出是什么（例如：兔子、熊、球、杯子、笔、积木、手机、玩具）；"
    "没有拿就写“无”；看不清就写“不确定”。不要猜测。"
    '只输出 JSON：{"holding": true/false, "object": "兔子", "confidence": 0.0}'
)


@dataclass
class GraspResult:
    status: str          # holding / empty / uncertain
    object_label: str
    confidence: float
    raw: str = ""

    @property
    def holding(self) -> bool:
        return self.status == "holding"


class GraspUnderstanding:
    def __init__(self, client: ModelClient, threshold: float = 0.6, logger=None):
        self.client = client
        self.threshold = float(threshold)
        self.logger = logger

    def analyze(self, image_png: bytes) -> GraspResult:
        try:
            raw = self.client.vision(image_png, PROMPT, max_tokens=64)
        except ModelError as exc:
            self._log("vision_error", error=str(exc))
            return GraspResult("uncertain", "", 0.0, raw=str(exc))

        data = self._parse_json(raw)
        if data is None:
            self._log("vision_unparsed", raw=raw)
            return GraspResult("uncertain", "", 0.0, raw=raw)

        holding = bool(data.get("holding", False))
        label = str(data.get("object", "")).strip()
        try:
            confidence = float(data.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))

        # 归一化对象词，避免模型给出长句
        if label in ("无", "none", "None", ""):
            label = "无"
        elif label in ("不确定", "unknown", "Unknown"):
            label = "不确定"
        elif label not in ALLOWED_OBJECTS:
            label = "其他"

        if label == "不确定" or confidence < self.threshold:
            status = "uncertain"
        elif holding and label not in ("无",):
            status = "holding"
        elif not holding and label == "无":
            status = "empty"
        else:
            status = "uncertain"

        result = GraspResult(status, label, confidence, raw=raw)
        self._log("vision_result", status=result.status, object=label,
                  confidence=confidence, holding=holding)
        return result

    @staticmethod
    def _parse_json(raw: str) -> Optional[dict]:
        match = re.search(r"\{.*?\}", raw or "", re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(event, **fields)

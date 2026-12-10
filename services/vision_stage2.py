"""阶段二摄像头物品识别（默认关闭，可选）。

边界（硬约束）：
- 只识别野餐篮/托盘 ROI 内的物品，返回简短中文名词（手机、鼠标、矿泉水、水杯……）；
- 不写死类别，但拒绝人物、人脸、手、表情、情绪、注视等标签；
- 画面只在内存里裁剪后发送给视觉模型，不落盘、不写日志；
- 没有 ONEAPI_API_KEY、没有摄像头、请求失败或置信度低 → 静默回退图卡；
- 绝不返回写死的演示结果。

调用关系：
    CameraService.capture_png() → 内存裁剪 ROI → ModelClient.vision()
    → VisionResult(item, labels, confidence, bucket)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional, Tuple

try:
    import cv2
except Exception:  # pragma: no cover - 服务器无 opencv 时禁用识别
    cv2 = None

from camera_service import CameraError, CameraService
from core.items_stage2 import normalize_item_label
from model_client import ModelClient, ModelConfig

VISION_PROMPT = (
    "你是桌面玩具/物品识别器。图片来自摄像头，已经大致对准孩子面前的野餐篮/桌面。"
    "只识别画面里最显眼的真实物品，用简体中文常用名词回答，最多 8 个汉字，"
    "例如：小汽车、玩偶、积木、毛绒玩具、手机、鼠标、矿泉水、水杯、苹果、香蕉。"
    "物品可能只露出一部分、被手挡住或不在正中间，也要根据可见部分尽量识别；"
    "不要因为物品没有完全进入画面就回答 none。"
    "最多返回 3 个物品；画面里确实没有玩具/物品时返回 none。"
    "不要识别背景里的家具、墙面、屏幕、灯具、衣物，也不要描述人物、手、脸、"
    "身体、表情、情绪、年龄或场景。"
    '只输出一行 JSON，不要别的内容：'
    '{"objects":["小汽车"],"primary":"小汽车","confidence":0.0}'
)

_EMPTY_WORDS = {"none", "empty", "nothing", "没有", "无", "空", "不确定",
                "unknown", "null"}


@dataclass(frozen=True)
class VisionResult:
    item: str
    confidence: float
    bucket: str          # high / medium / low / unknown
    labels: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def usable(self) -> bool:
        return bool(self.item) and self.item not in _EMPTY_WORDS \
            and self.bucket in ("high", "medium")


def _parse_model_json(text: str) -> tuple[str, tuple[str, ...], float]:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        return "unknown", (), 0.0
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return "unknown", (), 0.0

    raw_items = []
    for key in ("objects", "items", "labels", "object"):
        value = data.get(key)
        if isinstance(value, (list, tuple)):
            raw_items.extend(value)
        elif isinstance(value, str):
            raw_items.append(value)
    for key in ("primary", "item", "label", "name"):
        value = data.get(key)
        if isinstance(value, str):
            raw_items.append(value)

    labels = []
    for raw in raw_items:
        label = normalize_item_label(raw)
        if label and label not in labels:
            labels.append(label)
    labels = tuple(labels[:3])

    raw_primary = str(data.get("primary") or data.get("item") or "").strip()
    primary = normalize_item_label(raw_primary)
    if not primary:
        primary = labels[0] if labels else ""
    if not primary:
        lowered = raw_primary.lower()
        if lowered in ("unknown", "不确定"):
            primary = "unknown"
        elif lowered in _EMPTY_WORDS:
            primary = "none"
        else:
            primary = "unknown"

    try:
        confidence = float(data.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return primary, labels, max(0.0, min(1.0, confidence))


class Stage2Vision:
    def __init__(self, config: Optional[dict] = None, events=None,
                 client: Any = None, camera: Any = None):
        self.cfg = config or {}
        self.events = events
        self.enabled = bool(self.cfg.get("enabled", False))
        self.high = float(self.cfg.get("high_confidence", 0.80))
        self.medium = float(self.cfg.get("medium_confidence", 0.50))
        self.camera = camera or CameraService(
            index=int(self.cfg.get("camera_index", 0)),
            logger=events,
        )
        if client is not None:
            self.client = client
        else:
            self.client = ModelClient(ModelConfig.from_env(
                timeout_s=float(self.cfg.get("timeout_s", 20.0))))
        self.failures = 0
        self.disabled = False
        self.last_result: Optional[VisionResult] = None
        self.available = bool(self.enabled
                              and getattr(self.client, "available", False)
                              and cv2 is not None)
        if self.enabled and not self.available:
            reason = "no_credentials" if not getattr(self.client, "available", False) \
                else "no_opencv"
            self._log("stage2_vision_result", result="unavailable",
                      reason=reason)

    def scan_once(self, png: Optional[bytes] = None) -> Optional[VisionResult]:
        """识别一次篮子；可复用 HandVisionRuntime 的同一帧，避免重复开摄像头。"""
        if not self.available:
            return None
        if png:
            try:
                cropped = self._crop_roi(png)
            except Exception as exc:
                self._fail("crop", type(exc).__name__)
                return None
            return self._recognize(cropped)
        try:
            png = self.camera.capture_png()
        except CameraError as exc:
            self._fail("camera", type(exc).__name__)
            return None
        except Exception as exc:
            self._fail("camera", type(exc).__name__)
            return None

        try:
            cropped = self._crop_roi(png)
        except Exception as exc:
            self._fail("crop", type(exc).__name__)
            return None
        return self._recognize(cropped)

    def _recognize(self, cropped: bytes) -> Optional[VisionResult]:
        try:
            if cropped[:2] == b"\xff\xd8":
                try:
                    text = self.client.vision(
                        cropped, VISION_PROMPT,
                        max_tokens=int(self.cfg.get("max_tokens", 80)),
                        mime="image/jpeg")
                except TypeError:  # 旧测试替身只接受三个参数
                    text = self.client.vision(
                        cropped, VISION_PROMPT,
                        max_tokens=int(self.cfg.get("max_tokens", 80)))
            else:
                text = self.client.vision(
                    cropped, VISION_PROMPT,
                    max_tokens=int(self.cfg.get("max_tokens", 80)))
        except Exception as exc:
            self._fail("model", type(exc).__name__)
            return None

        item, labels, confidence = _parse_model_json(text)
        if item == "unknown":
            bucket = "unknown"
        elif confidence < self.medium:
            bucket = "low"
        elif confidence < self.high:
            bucket = "medium"
        else:
            bucket = "high"
        result = VisionResult(item=item, confidence=confidence,
                              bucket=bucket, labels=labels)
        self.last_result = result
        self.failures = 0
        self._log("stage2_vision_result", result="observed", item=item,
                  labels_seen=len(labels), bucket=bucket,
                  confidence=round(confidence, 2), source="model")
        return result

    def _crop_roi(self, png: bytes) -> bytes:
        roi = self.cfg.get("roi") or []
        if not roi or len(roi) != 4 or cv2 is None:
            return png
        import numpy as np  # opencv 已依赖 numpy

        image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8),
                             cv2.IMREAD_COLOR)
        if image is None:
            return png
        height, width = image.shape[:2]
        x, y, w, h = [float(value) for value in roi]
        left = max(0, min(width - 1, int(x * width)))
        top = max(0, min(height - 1, int(y * height)))
        right = max(left + 1, min(width, int((x + w) * width)))
        bottom = max(top + 1, min(height, int((y + h) * height)))
        crop = image[top:bottom, left:right]
        ok, buffer = cv2.imencode(".png", crop)
        return buffer.tobytes() if ok else png

    def _fail(self, stage: str, error: str) -> None:
        self.failures += 1
        self._log("stage2_vision_result", result="unavailable",
                  reason=stage, error=error, failures=self.failures)
        if self.failures >= 3:
            self.disabled = True
            self.available = False
            self._log("stage2_vision_result", result="disabled",
                      reason="repeated_failures")

    def close(self) -> None:
        self.disabled = True
        self.available = False

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            self.events.log(event, **fields)

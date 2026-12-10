"""儿童游戏动作识别（阶段三/四的主路径）。

复用 `services/vision_stage2.py` 的摄像头抓帧 / ROI 裁剪 / 模型调用方式，
不另起一套摄像头。只识别“游戏动作 + 桌面物件状态”：

- point_left / point_center / point_right：指向左/中/右区域；
- place_item：把道具放进指定 ROI（桌垫/托盘/野餐布）；
- pick_up：拿起道具；
- raise_hand：举手；
- ok_sign / thumbs_up / open_palm：OK、竖大拇指、张开手掌（准备击掌）；
- none / uncertain：无动作 / 不确定。

硬边界：
- 不判断人脸身份、情绪、专注度、能力或“是否配合”；
- 原始画面只在本轮内存里裁剪后发给模型，不落盘、不写日志；
- 返回的 frame_png 仅用于本轮内存，调用方不得保存；
- 无摄像头 / 无模型凭据 / 请求失败 / 置信度低 → 返回 None 或低置信结果，
  由控制器回退图卡，绝不编造识别结果。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional, Tuple

try:
    import cv2
except Exception:  # pragma: no cover - 服务器无 opencv 时禁用识别
    cv2 = None

from camera_service import CameraError, CameraService
from core.items_stage2 import normalize_item_label
from model_client import ModelClient, ModelConfig

ACTION_PROMPT = (
    "你是桌面儿童游戏的视觉动作识别器。图片已经裁剪到桌面游戏区域。"
    "只识别游戏动作和桌面物件状态，不描述人物、脸、身体、表情、情绪、年龄、"
    "身份、专注度或能力。可选动作："
    "point_left（指向画面左边）、point_center（指向中间）、"
    "point_right（指向右边）、place_item（把道具放进托盘/布上）、"
    "pick_up（拿起道具）、raise_hand（举手）、ok_sign（OK 手势）、"
    "thumbs_up（竖大拇指）、open_palm（张开手掌）、none（没有动作）、"
    "uncertain（看不清）。区域：left / center / right / tray / blanket / "
    "table / unknown。物品用简体中文常用名词，最多 8 个汉字；没有物品就留空。"
    '只输出一行 JSON：'
    '{"action":"point_left","region":"left","item":"树叶","confidence":0.0}'
)

ACTIONS = (
    "point_left", "point_center", "point_right", "place_item", "pick_up",
    "raise_hand", "ok_sign", "thumbs_up", "open_palm", "none", "uncertain",
)
ACTION_ALIASES: Dict[str, str] = {
    "指向左": "point_left", "指左": "point_left", "left": "point_left",
    "指向中": "point_center", "指中": "point_center", "middle": "point_center",
    "center": "point_center",
    "指向右": "point_right", "指右": "point_right", "right": "point_right",
    "放入": "place_item", "放进去": "place_item", "放进": "place_item",
    "place": "place_item", "placing": "place_item",
    "拿起": "pick_up", "pick": "pick_up", "picking": "pick_up",
    "举手": "raise_hand", "raise": "raise_hand",
    "ok": "ok_sign", "okay": "ok_sign", "ok手势": "ok_sign",
    "竖大拇指": "thumbs_up", "点赞": "thumbs_up", "thumbsup": "thumbs_up",
    "张开手掌": "open_palm", "张掌": "open_palm", "palm": "open_palm",
    "无": "none", "没有动作": "none", "empty": "none",
    "不确定": "uncertain", "unknown": "uncertain",
}
REGIONS = ("left", "center", "right", "tray", "blanket", "table", "unknown")
REGION_ALIASES: Dict[str, str] = {
    "左": "left", "左边": "left", "左侧": "left",
    "中": "center", "中间": "center", "中央": "center",
    "右": "right", "右边": "right", "右侧": "right",
    "托盘": "tray", "桌垫": "tray",
    "布": "blanket", "野餐布": "blanket",
    "桌面": "table", "桌子": "table",
    "不清楚": "unknown", "": "unknown",
}


def classify_confidence(confidence: float, high: float = 0.80,
                        medium: float = 0.50) -> str:
    if confidence >= high:
        return "high"
    if confidence >= medium:
        return "medium"
    return "low"


@dataclass(frozen=True)
class VisionActionResult:
    action: str
    confidence: float
    region: str = "unknown"
    item: str = ""
    roi: Optional[Tuple[float, float, float, float]] = None
    frame_png: Optional[bytes] = field(default=None, repr=False, compare=False)

    @property
    def bucket(self) -> str:
        return classify_confidence(float(self.confidence))

    @property
    def usable(self) -> bool:
        return self.action not in ("", "none", "uncertain") and self.bucket != "low"

    @property
    def high_confidence(self) -> bool:
        return self.bucket == "high"


def _clean_action(raw: Any) -> str:
    text = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if text in ACTIONS:
        return text
    for alias, action in ACTION_ALIASES.items():
        if alias and alias.lower() == text:
            return action
    return "uncertain"


def _clean_region(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if text in REGIONS:
        return text
    return REGION_ALIASES.get(text, "unknown")


def parse_action_json(text: str) -> Tuple[str, str, str, float]:
    """解析模型 JSON；无法解析时返回 uncertain / unknown / 空 / 0。"""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        return "uncertain", "unknown", "", 0.0
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return "uncertain", "unknown", "", 0.0
    if not isinstance(data, dict):
        return "uncertain", "unknown", "", 0.0
    action = _clean_action(data.get("action") or data.get("gesture")
                           or data.get("intent"))
    region = _clean_region(data.get("region") or data.get("zone"))
    item = normalize_item_label(data.get("item") or data.get("object")
                                or data.get("label") or "")
    try:
        confidence = float(data.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return action, region, item, max(0.0, min(1.0, confidence))


class ActionDebouncer:
    """连续 required 次同结果才输出一次；结果变化重新计数。"""

    def __init__(self, required: int = 2):
        self.required = max(1, int(required))
        self._key: Optional[Tuple[str, str, str]] = None
        self._count = 0
        self._emitted: Optional[Tuple[str, str, str]] = None

    def reset(self) -> None:
        self._key = None
        self._count = 0
        self._emitted = None

    def feed(self, result: Optional[VisionActionResult]) -> Optional[VisionActionResult]:
        if result is None:
            self.reset()
            return None
        key = (result.action, result.region, result.item)
        if key == self._key:
            self._count += 1
        else:
            self._key = key
            self._count = 1
            self._emitted = None
        if self._count < self.required:
            return None
        if self._emitted == key:
            return None
        self._emitted = key
        return result

    @property
    def count(self) -> int:
        return self._count


class VisionActionRecognizer:
    """抓帧→裁剪→模型→结构化动作；无凭据/无摄像头时 available=False。"""

    def __init__(self, config: Optional[dict] = None, events=None,
                 client: Any = None, camera: Any = None):
        cfg = config or {}
        self.cfg = cfg
        self.events = events
        self.enabled = bool(cfg.get("enabled", False))
        self.high = float(cfg.get("high_confidence", 0.80))
        self.medium = float(cfg.get("medium_confidence", 0.50))
        self.roi = self._parse_roi(cfg.get("roi"))
        self.camera = camera or CameraService(
            index=int(cfg.get("camera_index", 0)),
            logger=events,
        )
        if client is not None:
            self.client = client
        else:
            self.client = ModelClient(ModelConfig.from_env(
                timeout_s=float(cfg.get("timeout_s", 20.0))))
        self.failures = 0
        self.disabled = False
        self.last_result: Optional[VisionActionResult] = None
        self.available = bool(self.enabled
                              and getattr(self.client, "available", False)
                              and cv2 is not None)
        if self.enabled and not self.available:
            reason = ("no_credentials"
                      if not getattr(self.client, "available", False)
                      else "no_opencv")
            self._log("vision_action_result", result="unavailable",
                      reason=reason)

    @staticmethod
    def _parse_roi(raw) -> Optional[Tuple[float, float, float, float]]:
        if not raw or len(raw) != 4:
            return None
        try:
            x, y, w, h = (float(value) for value in raw)
        except (TypeError, ValueError):
            return None
        return (x, y, w, h)

    def detect_once(self, png: Optional[bytes] = None) -> Optional[VisionActionResult]:
        """识别一次动作；可复用 HandVisionRuntime 的同一帧。"""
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

    def _recognize(self, cropped: bytes) -> Optional[VisionActionResult]:
        try:
            if cropped[:2] == b"\xff\xd8":
                try:
                    text = self.client.vision(
                        cropped, ACTION_PROMPT,
                        max_tokens=int(self.cfg.get("max_tokens", 100)),
                        mime="image/jpeg")
                except TypeError:
                    text = self.client.vision(
                        cropped, ACTION_PROMPT,
                        max_tokens=int(self.cfg.get("max_tokens", 100)))
            else:
                text = self.client.vision(
                    cropped, ACTION_PROMPT,
                    max_tokens=int(self.cfg.get("max_tokens", 100)))
        except Exception as exc:
            self._fail("model", type(exc).__name__)
            return None

        action, region, item, confidence = parse_action_json(text)
        result = VisionActionResult(
            action=action, confidence=confidence, region=region, item=item,
            roi=self.roi, frame_png=cropped)
        self.last_result = result
        self.failures = 0
        self._log("vision_action_result", result="observed",
                  action=action, region=region, item=item or "",
                  confidence=round(confidence, 2),
                  bucket=classify_confidence(confidence, self.high, self.medium),
                  source="model")
        return result

    def _crop_roi(self, png: bytes) -> bytes:
        if self.roi is None or cv2 is None:
            return png
        import numpy as np  # opencv 已依赖 numpy

        image = cv2.imdecode(np.frombuffer(png, dtype=np.uint8),
                             cv2.IMREAD_COLOR)
        if image is None:
            return png
        height, width = image.shape[:2]
        x, y, w, h = self.roi
        left = max(0, min(width - 1, int(x * width)))
        top = max(0, min(height - 1, int(y * height)))
        right = max(left + 1, min(width, int((x + w) * width)))
        bottom = max(top + 1, min(height, int((y + h) * height)))
        crop = image[top:bottom, left:right]
        ok, buffer = cv2.imencode(".png", crop)
        return buffer.tobytes() if ok else png

    def _fail(self, stage: str, error: str) -> None:
        self.failures += 1
        self._log("vision_action_result", result="unavailable",
                  reason=stage, error=error, failures=self.failures)
        if self.failures >= 3:
            self.disabled = True
            self.available = False
            self._log("vision_action_result", result="disabled",
                      reason="repeated_failures")

    def close(self) -> None:
        self.disabled = True
        self.available = False

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            self.events.log(event, **fields)


def action_region_choice(region: str, regions: Iterable[str]) -> Optional[str]:
    """把视觉区域映射成游戏里的区域图卡 ID；未知返回 None。"""
    alias = REGION_ALIASES.get(str(region or ""), str(region or "unknown"))
    return alias if alias in set(regions) else None

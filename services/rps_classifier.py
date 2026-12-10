"""石头剪刀布规则分类器：21 点手部关键点 → ROCK / PAPER / SCISSORS / UNKNOWN。

设计边界：
- 纯逻辑，不取帧、不连服务、不碰 Qt，可直接用构造坐标单测；
- 只用**归一化几何特征**（指尖/指节到腕部的距离比、手指伸展、指尖间距），
  不依赖绝对像素坐标，因此对尺度、平移和画面内轻微旋转不敏感；
- 左右手共用同一套规则（不推断“是谁”，也不做身份/情绪判断）；
- 手掌朝向不适合、关键点缺失/退化、手不在 ROI、置信度不足时返回 UNKNOWN，
  绝不把“没看清”说成儿童做错；
- 多帧稳定由 `RpsStabilizer` 负责：连续 N 帧 + 停留 dwell 才确认，
  矛盾帧会打断候选，确认后进入冷却。

坐标约定与 `services/hand_landmarker/gestures.py` 一致：
MediaPipe 归一化图像坐标 (x, y)，原点左上，y 向下；z 是相对深度（越小越靠近
镜头）。aspect = 画面宽/高，用于把 x 拉到和 y 同尺度。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Sequence, Tuple

Point = Tuple[float, float, float]

ROCK = "ROCK"
PAPER = "PAPER"
SCISSORS = "SCISSORS"
UNKNOWN = "UNKNOWN"
RPS_GESTURES: Tuple[str, ...] = (ROCK, PAPER, SCISSORS)

GESTURE_NAMES = {ROCK: "石头", PAPER: "布", SCISSORS: "剪刀", UNKNOWN: "没看清"}
# 现有手部手势标签 → 猜拳手势（仅作为可选的交叉校验，不单独决定结果）
LABEL_MAP = {"fist": ROCK, "open_palm": PAPER, "victory": SCISSORS}

# MediaPipe 手部 21 点索引
WRIST = 0
INDEX_MCP, INDEX_PIP, INDEX_DIP, INDEX_TIP = 5, 6, 7, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_DIP, MIDDLE_TIP = 9, 10, 11, 12
RING_MCP, RING_PIP, RING_DIP, RING_TIP = 13, 14, 15, 16
PINKY_MCP, PINKY_PIP, PINKY_DIP, PINKY_TIP = 17, 18, 19, 20

# name -> (mcp, pip, tip)
FINGERS = {
    "index": (INDEX_MCP, INDEX_PIP, INDEX_TIP),
    "middle": (MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP),
    "ring": (RING_MCP, RING_PIP, RING_TIP),
    "pinky": (PINKY_MCP, PINKY_PIP, PINKY_TIP),
}
PALM_JOINTS = (INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RpsConfig:
    """分类器 + 稳定门的全部数值；缺失配置也能跑。"""

    # 几何阈值
    extend_ratio: float = 1.15       # 指尖到腕 / 第二关节到腕，≥ 视为伸直
    fold_ratio: float = 1.02         # ≤ 视为收拢（握拳）
    min_scissors_spread: float = 0.35  # 剪刀两指尖距 / 掌尺度
    min_palm_scale: float = 0.020    # 手太小/关键点挤在一起 → 视为遮挡
    min_confidence: float = 0.60
    min_hand_score: float = 0.60

    # 手部朝向：掌心平面法向量的 z 分量占比；太侧/手背斜对镜头时判 UNKNOWN
    palm_facing_min: float = 0.30
    require_palm_facing: bool = True

    # 采集区域（归一化 x/y/w/h）；默认覆盖画面中下部的大区域
    roi: Tuple[float, float, float, float] = (0.10, 0.10, 0.80, 0.82)
    use_roi: bool = True

    # 画面宽高比（用于把归一化 x 拉到与 y 同尺度）
    aspect: float = 1.0

    # 可选：用现有 gesture 标签做交叉校验（标签与几何冲突时返回 UNKNOWN）
    use_gesture_label: bool = False

    # 多帧稳定
    stability_frames: int = 4
    dwell_ms: int = 500
    cooldown_ms: int = 800


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def build_rps_config(raw: Optional[dict]) -> RpsConfig:
    """把 `reward_games.g01`（或任意 dict）映射成冻结配置。"""
    if not raw:
        return RpsConfig()
    base = RpsConfig()
    values = {}
    for name in base.__dataclass_fields__:
        if name not in raw:
            continue
        default = getattr(base, name)
        value = raw[name]
        try:
            if isinstance(default, tuple):
                if isinstance(value, (list, tuple)) and len(value) == 4:
                    values[name] = tuple(float(item) for item in value)
            elif isinstance(default, bool):
                values[name] = bool(value)
            elif isinstance(default, int):
                values[name] = int(value)
            elif isinstance(default, float):
                values[name] = float(value)
            elif isinstance(default, str):
                values[name] = str(value)
        except (TypeError, ValueError):
            continue
    return RpsConfig(**{**base.__dict__, **values}) if values else base


# ---------------------------------------------------------------------------
# 几何特征
# ---------------------------------------------------------------------------
def _point(landmarks: Sequence[Sequence[float]], index: int,
           aspect: float) -> Point:
    point = landmarks[index]
    z = float(point[2]) if len(point) >= 3 else 0.0
    return float(point[0]) * aspect, float(point[1]), z


def _dist2(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def palm_scale(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> float:
    """掌根到四个掌指关节的平均距离，作为手大小/远近的尺度。"""
    wrist = _point(landmarks, WRIST, aspect)
    return sum(_dist2(wrist, _point(landmarks, i, aspect))
               for i in PALM_JOINTS) / len(PALM_JOINTS)


def palm_center(landmarks: Sequence[Sequence[float]]) -> Tuple[float, float]:
    ids = (WRIST,) + PALM_JOINTS
    xs = [float(landmarks[i][0]) for i in ids]
    ys = [float(landmarks[i][1]) for i in ids]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def finger_ratios(landmarks: Sequence[Sequence[float]],
                  aspect: float = 1.0) -> dict:
    """每根手指：指尖到腕距离 ÷ 第二关节到腕距离（旋转/尺度不变）。"""
    wrist = _point(landmarks, WRIST, aspect)
    ratios = {}
    for name, (_, pip, tip) in FINGERS.items():
        d_pip = _dist2(wrist, _point(landmarks, pip, aspect))
        d_tip = _dist2(wrist, _point(landmarks, tip, aspect))
        ratios[name] = (d_tip / d_pip) if d_pip > 1e-9 else 0.0
    return ratios


def palm_facing_score(landmarks: Sequence[Sequence[float]],
                      aspect: float = 1.0) -> float:
    """掌心平面法向量的 |z| 占比：越接近 1 越正对镜头，越接近 0 越侧。

    2D 关键点（z 全为 0）会得到 1.0，不会误杀；真实 z 噪声大时用较低阈值。
    """
    wrist = _point(landmarks, WRIST, aspect)
    a = _point(landmarks, INDEX_MCP, aspect)
    b = _point(landmarks, PINKY_MCP, aspect)
    v1 = (a[0] - wrist[0], a[1] - wrist[1], a[2] - wrist[2])
    v2 = (b[0] - wrist[0], b[1] - wrist[1], b[2] - wrist[2])
    nx = v1[1] * v2[2] - v1[2] * v2[1]
    ny = v1[2] * v2[0] - v1[0] * v2[2]
    nz = v1[0] * v2[1] - v1[1] * v2[0]
    norm = math.sqrt(nx * nx + ny * ny + nz * nz)
    if norm <= 1e-9:
        return 0.0
    return abs(nz) / norm


def _in_roi(center: Tuple[float, float],
            roi: Tuple[float, float, float, float]) -> bool:
    x, y = float(center[0]), float(center[1])
    left, top, width, height = (float(v) for v in roi)
    return left <= x <= left + width and top <= y <= top + height


def label_gesture(label: Optional[str]) -> Optional[str]:
    if not label:
        return None
    return LABEL_MAP.get(str(label).lower())


# ---------------------------------------------------------------------------
# 结果
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RpsResult:
    gesture: str = UNKNOWN
    confidence: float = 0.0
    reason: str = ""
    ratios: Tuple[float, ...] = ()
    palm: float = 0.0

    @property
    def known(self) -> bool:
        return self.gesture in RPS_GESTURES

    def to_dict(self) -> dict:
        return {
            "gesture": self.gesture,
            "confidence": round(float(self.confidence), 3),
            "reason": self.reason,
        }


def _confidence(ratios: dict, extended: dict, gesture: str,
                spread: float, cfg: RpsConfig) -> float:
    """按“离阈值多远”给 0.5–0.99 的启发式置信度，不冒充概率。"""
    margins = []
    for name, ratio in ratios.items():
        if extended[name]:
            margin = (ratio - cfg.extend_ratio) / 0.30
        else:
            margin = (cfg.fold_ratio - ratio) / 0.30
        margins.append(max(0.0, min(1.0, margin)))
    base = 0.60 + 0.40 * (sum(margins) / len(margins) if margins else 0.0)
    if gesture == SCISSORS:
        spread_factor = (1.0 if cfg.min_scissors_spread <= 0 else
                         min(1.0, spread / (cfg.min_scissors_spread * 1.6)))
        base = min(base, 0.60 + 0.40 * spread_factor)
    return round(max(0.0, min(0.99, base)), 3)


def classify_landmarks(landmarks: Sequence[Sequence[float]],
                       aspect: float = 1.0,
                       config: Optional[RpsConfig] = None,
                       gesture_label: Optional[str] = None,
                       hand_score: float = 1.0,
                       center: Optional[Tuple[float, float]] = None
                       ) -> RpsResult:
    """把一帧 21 点分类成 ROCK / PAPER / SCISSORS / UNKNOWN。

    `gesture_label` 是现有链路给出的 fist/open_palm/victory；默认只做可选
    交叉校验。任何不确定都返回 UNKNOWN，不猜。
    """
    cfg = config or RpsConfig()
    if len(landmarks or ()) < 21:
        return RpsResult(reason="invalid_landmarks")
    try:
        for i in range(21):
            point = landmarks[i]
            if len(point) < 2:
                return RpsResult(reason="invalid_landmarks")
            if not (math.isfinite(float(point[0]))
                    and math.isfinite(float(point[1]))):
                return RpsResult(reason="invalid_landmarks")
        if float(hand_score) < cfg.min_hand_score:
            return RpsResult(reason="low_hand_score")

        scale = palm_scale(landmarks, aspect)
        if scale < cfg.min_palm_scale:
            return RpsResult(reason="occluded")
        cx, cy = center if center is not None else palm_center(landmarks)
        if cfg.use_roi and not _in_roi((cx, cy), cfg.roi):
            return RpsResult(reason="outside_roi")
        if cfg.require_palm_facing:
            facing = palm_facing_score(landmarks, aspect)
            if facing < cfg.palm_facing_min:
                return RpsResult(reason="palm_orientation", palm=round(scale, 4))

        ratios = finger_ratios(landmarks, aspect)
        extended = {name: ratios[name] >= cfg.extend_ratio
                    for name in FINGERS}
        folded = {name: ratios[name] <= cfg.fold_ratio for name in FINGERS}
        count = sum(1 for value in extended.values() if value)
        spread = _dist2(_point(landmarks, INDEX_TIP, aspect),
                        _point(landmarks, MIDDLE_TIP, aspect)) / scale

        reason = "ok"
        if count == 0:
            if all(folded.values()):
                gesture = ROCK
            else:
                gesture = UNKNOWN
                reason = "ambiguous_fingers"
        elif count >= 4:
            gesture = PAPER
        elif (extended["index"] and extended["middle"]
              and folded["ring"] and folded["pinky"]):
            if spread >= cfg.min_scissors_spread:
                gesture = SCISSORS
            else:
                gesture = UNKNOWN
                reason = "fingers_not_spread"
        else:
            gesture = UNKNOWN
            reason = "ambiguous_fingers"

        if gesture != UNKNOWN and cfg.use_gesture_label:
            label = label_gesture(gesture_label)
            if label is not None and label != gesture:
                return RpsResult(UNKNOWN, 0.0, "label_conflict",
                                 tuple(round(ratios[n], 3) for n in FINGERS),
                                 round(scale, 4))

        if gesture == UNKNOWN:
            return RpsResult(UNKNOWN, 0.0, reason,
                             tuple(round(ratios[n], 3) for n in FINGERS),
                             round(scale, 4))

        confidence = _confidence(ratios, extended, gesture, spread, cfg)
        if confidence < cfg.min_confidence:
            return RpsResult(UNKNOWN, confidence, "low_confidence",
                             tuple(round(ratios[n], 3) for n in FINGERS),
                             round(scale, 4))
        return RpsResult(gesture, confidence, "ok",
                         tuple(round(ratios[n], 3) for n in FINGERS),
                         round(scale, 4))
    except (IndexError, TypeError, ValueError, ZeroDivisionError):
        return RpsResult(reason="invalid_landmarks")


def classify_observation(observation, config: Optional[RpsConfig] = None,
                         aspect: Optional[float] = None) -> RpsResult:
    """便捷入口：直接吃 `HandObservation`；没有关键点时返回 UNKNOWN。"""
    cfg = config or RpsConfig()
    landmarks = tuple(getattr(observation, "landmarks", ()) or ())
    if not landmarks:
        return RpsResult(reason="no_landmarks")
    return classify_landmarks(
        landmarks,
        aspect=cfg.aspect if aspect is None else float(aspect),
        config=cfg,
        gesture_label=str(getattr(observation, "gesture", "") or ""),
        hand_score=float(getattr(observation, "score", 0.0) or 0.0),
        center=getattr(observation, "palm_center", None),
    )


# ---------------------------------------------------------------------------
# 多帧稳定
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RpsDecision:
    """一次稳定判定：只有 `stable=True` 才代表可以采信的手势。"""

    gesture: str = UNKNOWN
    stable: bool = False
    confidence: float = 0.0
    reason: str = ""
    candidate: str = UNKNOWN
    frames: int = 0
    ts: float = 0.0


class RpsStabilizer:
    """同一手势连续 N 帧 AND 停留 ≥ dwell_ms 才确认；确认后冷却。

    - 不同手势会重置候选（矛盾帧 → 永远不稳定）；
    - UNKNOWN 立即清空候选，并返回原因；
    - 确认一次后 `emitted=True`，直到 `reset()` 或冷却结束后换手势。
    """

    def __init__(self, config: Optional[RpsConfig] = None):
        cfg = config or RpsConfig()
        self.frames = max(1, int(cfg.stability_frames))
        self.dwell_ms = max(0, int(cfg.dwell_ms))
        self.cooldown_ms = max(0, int(cfg.cooldown_ms))
        self.reset()

    def reset(self, keep_cooldown: bool = True) -> None:
        self._candidate = UNKNOWN
        self._count = 0
        self._since: Optional[float] = None
        self._emitted = False
        if not keep_cooldown:
            self._next_allowed = 0.0

    @property
    def candidate(self) -> str:
        return self._candidate

    @property
    def frames_seen(self) -> int:
        return self._count

    def observe(self, result: RpsResult, now: float) -> RpsDecision:
        now = float(now)
        gesture = result.gesture if result.known else UNKNOWN
        if gesture == UNKNOWN:
            self._candidate = UNKNOWN
            self._count = 0
            self._since = None
            self._emitted = False
            return RpsDecision(UNKNOWN, False, result.confidence,
                               result.reason or "unknown", UNKNOWN, 0, now)

        if gesture != self._candidate:
            self._candidate = gesture
            self._count = 1
            self._since = now
            self._emitted = False
        else:
            self._count += 1

        if self._emitted:
            return RpsDecision(UNKNOWN, False, result.confidence,
                               "cooldown", self._candidate, self._count, now)
        if self._count < self.frames:
            return RpsDecision(UNKNOWN, False, result.confidence,
                               "stabilizing", self._candidate,
                               self._count, now)
        if (self._since is not None
                and (now - self._since) * 1000.0 < self.dwell_ms):
            return RpsDecision(UNKNOWN, False, result.confidence,
                               "dwell", self._candidate, self._count, now)
        if now < getattr(self, "_next_allowed", 0.0):
            return RpsDecision(UNKNOWN, False, result.confidence,
                               "cooldown", self._candidate, self._count, now)
        self._emitted = True
        self._next_allowed = now + self.cooldown_ms / 1000.0
        return RpsDecision(gesture, True, result.confidence, "ok",
                           gesture, self._count, now)

    def feed(self, gesture: str, now: float,
             confidence: float = 1.0) -> RpsDecision:
        """便捷入口：直接喂手势字符串（触摸/测试用）。"""
        if gesture not in RPS_GESTURES:
            return self.observe(RpsResult(UNKNOWN, 0.0, "unknown"), now)
        return self.observe(RpsResult(gesture, confidence, "ok"), now)

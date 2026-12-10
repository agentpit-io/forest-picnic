"""手部关键点判定层：连续帧 → 稳定的「手在哪 / 在做什么 / 靠近还是离开」。

这一层是纯逻辑：不取帧、不连 WebSocket、不碰 Qt、不导入 cv2/mediapipe，
所以可以直接用构造出来的 `HandObservation` 单测。阶段控制器只消费
`HandState` 和边沿触发的 `HandSignal`，不自己写计数/冷却。

硬边界（与 docs/PLAN_STAGE2-6_HANDVISION.md 第 2 章一致）：
- 手部只做提前量/加分，永不单独推进游戏状态；
- 画面里没有手就完全安静，不提示“把手伸出来”；
- 不推断人脸、身份、情绪、注视、能力；
- 只在内存里保留最近的坐标/尺寸，供去抖使用，不写日志。
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, replace
from statistics import median
from typing import Deque, Dict, Iterable, Optional, Sequence, Tuple

from services.hand_vision import HandObservation

# 允许触发手势动作的手势；fist / victory / three / unknown 一律忽略。
ACTION_GESTURES = ("open_palm", "point", "ok", "thumbs_up")
ZONE_NAMES = ("left", "center", "right", "outside", "unknown")


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class HandSignal:
    """一次边沿触发的稳定信号（同一段动作只出现一次）。"""

    kind: str
    gesture: str = "unknown"
    zone: str = "unknown"
    hand: str = "Unknown"
    value: float = 0.0          # 尺寸/位移等，仅内存使用，不写日志
    confidence: float = 0.0
    ts: float = 0.0


@dataclass(frozen=True)
class HandState:
    available: bool = False
    seen: bool = False
    ambiguous: bool = False
    primary: Optional[HandObservation] = None
    zone: str = "unknown"
    motion: str = "unknown"      # unknown / steady / approach / retreat
    proximity: str = "unknown"   # unknown / far / normal / near / very_near
    gesture: str = "unknown"
    palm_size: float = 0.0
    baseline: float = 0.0
    signals: Tuple[HandSignal, ...] = ()
    ts: float = 0.0


@dataclass(frozen=True)
class HandRuleConfig:
    """2.3 表的全部数值；全部带默认值，缺失配置也能跑。"""

    min_hand_score: float = 0.60
    min_action_score: float = 0.70
    min_gesture_confidence: float = 0.60
    point_confidence: float = 0.65
    ok_confidence: float = 0.65
    ambiguous_gap: float = 0.10

    # 看见/无手
    present_frames: int = 2
    present_ms: int = 200
    absent_ms: int = 500

    # 区域
    zone_splits: Tuple[float, float] = (0.38, 0.62)
    zone_hysteresis: float = 0.02
    zone_frames: int = 3
    zone_ms: int = 250
    zone_jitter: float = 0.04
    zone_cooldown_ms: int = 3000

    # 指向
    point_frames: int = 3
    point_ms: int = 250
    point_move: float = 0.06
    point_cooldown_ms: int = 3000

    # 张开手掌
    open_palm_frames: int = 4
    open_palm_ms: int = 400
    open_palm_move: float = 0.03
    open_palm_cooldown_ms: int = 5000

    # OK / 竖大拇指
    ok_frames: int = 4
    ok_ms: int = 400
    ok_cooldown_ms: int = 5000
    ok_max_per_stage: int = 2

    # 挥手
    wave_window_ms: int = 1200
    wave_reversals: int = 3
    wave_amplitude: float = 0.03
    wave_frames: int = 5
    wave_ms: int = 600
    wave_cooldown_ms: int = 8000

    # 篮子
    basket_roi: Tuple[float, float, float, float] = (0.18, 0.45, 0.50, 0.45)
    basket_frames: int = 3
    basket_ms: int = 250
    basket_cooldown_ms: int = 8000
    basket_exit_frames: int = 2
    basket_exit_ms: int = 400

    # 靠近/离开
    approach_window_ms: int = 800
    approach_ratio: float = 0.18
    approach_abs: float = 0.012
    retreat_ratio: float = 0.15
    retreat_abs: float = 0.010
    motion_confirm_frames: int = 2
    motion_cooldown_ms: int = 3000

    # 基线
    baseline_ms: int = 1500
    baseline_move: float = 0.02
    baseline_size_band: float = 0.08
    baseline_alpha: float = 0.10
    baseline_min: float = 0.04
    baseline_max: float = 0.20
    baseline_hold_ms: int = 5000
    recalibrate_ratio: float = 0.30
    recalibrate_ms: int = 10000

    # 远近滞回
    near_enter: float = 1.25
    near_exit: float = 1.15
    very_near_enter: float = 1.45
    very_near_exit: float = 1.30
    far_enter: float = 0.85
    far_exit: float = 0.95

    # 画面边缘 / 贴脸保护
    edge_margin: float = 0.05
    max_palm_size: float = 0.25

    # 无基线时的绝对兜底（640×480/720p 正面摄像头）
    fallback_normal: float = 0.07
    fallback_near: float = 0.11
    fallback_very_near: float = 0.14


def build_rule_config(raw: Optional[dict]) -> HandRuleConfig:
    """把 config.yaml 里的 `hand_vision.rules` 映射成冻结配置。"""
    if not raw:
        return HandRuleConfig()
    base = HandRuleConfig()
    values = {}
    for field_name in base.__dataclass_fields__:
        if field_name not in raw:
            continue
        value = raw[field_name]
        default = getattr(base, field_name)
        try:
            if isinstance(default, tuple):
                if not isinstance(value, (list, tuple)):
                    continue
                values[field_name] = tuple(float(item) for item in value)
            elif isinstance(default, int):
                values[field_name] = int(value)
            elif isinstance(default, float):
                values[field_name] = float(value)
        except (TypeError, ValueError):
            continue
    return replace(base, **values)


# ---------------------------------------------------------------------------
# 通用稳定门
# ---------------------------------------------------------------------------
class StableGate:
    """连续 N 帧 AND 持续 ≥ T ms AND 冷却已过；触发后需重新武装。

    `feed(False)` 负责重新武装（对应 2.3 表“重新武装”一列），
    冷却时间在重新武装后仍然生效，避免手反复进出时连续误触。
    """

    def __init__(self, frames: int, dwell_ms: int, cooldown_ms: int = 0):
        self.frames = max(1, int(frames))
        self.dwell_ms = max(0, int(dwell_ms))
        self.cooldown_ms = max(0, int(cooldown_ms))
        self._count = 0
        self._since: Optional[float] = None
        self._emitted = False
        self._next_allowed = 0.0

    def feed(self, active: bool, now: float) -> bool:
        if not active:
            self._count = 0
            self._since = None
            self._emitted = False
            return False
        if self._since is None:
            self._since = now
            self._count = 1
        else:
            self._count += 1
        if self._emitted:
            return False
        if self._count < self.frames:
            return False
        if (now - self._since) * 1000.0 < self.dwell_ms:
            return False
        if now < self._next_allowed:
            return False
        self._emitted = True
        self._next_allowed = now + self.cooldown_ms / 1000.0
        return True

    def reset(self, keep_cooldown: bool = True) -> None:
        self._count = 0
        self._since = None
        self._emitted = False
        if not keep_cooldown:
            self._next_allowed = 0.0

    @property
    def armed(self) -> bool:
        return not self._emitted


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------
def pick_primary(hands: Sequence[HandObservation],
                 min_score: float = 0.60,
                 ambiguous_gap: float = 0.10
                 ) -> Tuple[Optional[HandObservation], bool]:
    """选分数最高的主手；两人分数接近且区域不同 → ambiguous。

    只用于“这一帧用哪只手的数据”，绝不用于识别“是谁”。
    """
    valid = [hand for hand in (hands or ())
             if float(getattr(hand, "score", 0.0) or 0.0) >= min_score]
    if not valid:
        return None, False
    ranked = sorted(valid, key=lambda hand: float(hand.score), reverse=True)
    primary = ranked[0]
    ambiguous = False
    if len(ranked) >= 2:
        gap = float(ranked[0].score) - float(ranked[1].score)
        zone_a = classify_zone(float(ranked[0].palm_center[0]))
        zone_b = classify_zone(float(ranked[1].palm_center[0]))
        if gap < ambiguous_gap and zone_a != zone_b:
            ambiguous = True
    return primary, ambiguous


def classify_zone(center_x: float,
                  splits: Tuple[float, float] = (0.38, 0.62),
                  hysteresis: float = 0.02,
                  previous: str = "unknown") -> str:
    """按掌心 x 分左/中/右；边界加 0.02 滞回，防止抖动来回跳。"""
    x = float(center_x)
    if x < 0.0 or x > 1.0:
        return "outside"
    left_edge, right_edge = float(splits[0]), float(splits[1])
    band = max(0.0, float(hysteresis))
    # 进入左区 <0.38，退出左区 >0.40；右区对称。
    if previous == "left" and x < left_edge + band:
        return "left"
    if previous == "right" and x > right_edge - band:
        return "right"
    if previous == "center" and left_edge <= x <= right_edge:
        return "center"
    if x < left_edge:
        return "left"
    if x > right_edge:
        return "right"
    return "center"


def in_roi(center: Tuple[float, float],
           roi: Tuple[float, float, float, float]) -> bool:
    """归一化 x/y/w/h 矩形命中判断。"""
    if not roi or len(roi) != 4:
        return False
    x, y = float(center[0]), float(center[1])
    left, top, width, height = (float(value) for value in roi)
    return left <= x <= left + width and top <= y <= top + height


def classify_proximity(palm_size: float,
                       baseline: float,
                       previous: str = "unknown",
                       config: Optional[HandRuleConfig] = None) -> str:
    """近/很远/远，带滞回；没有基线时用 2.4 节的绝对兜底值。"""
    cfg = config or HandRuleConfig()
    size = float(palm_size)
    if size <= 0.0:
        return "unknown"
    if baseline and baseline > 0.0:
        ratio = size / float(baseline)
        if previous == "very_near" and ratio >= cfg.very_near_exit:
            return "very_near"
        if previous == "near" and ratio >= cfg.near_exit:
            return "near"
        if previous == "far" and ratio <= cfg.far_exit:
            return "far"
        if ratio >= cfg.very_near_enter:
            return "very_near"
        if ratio >= cfg.near_enter:
            return "near"
        if ratio <= cfg.far_enter:
            return "far"
        return "normal"
    if previous == "very_near" and size >= cfg.fallback_near:
        return "very_near"
    if previous == "near" and size >= cfg.fallback_normal:
        return "near"
    if size >= cfg.fallback_very_near:
        return "very_near"
    if size >= cfg.fallback_near:
        return "near"
    return "normal"


def detect_motion(samples: Sequence[Tuple[float, float]],
                  now: Optional[float] = None,
                  window_ms: int = 800,
                  approach_ratio: float = 0.18,
                  approach_abs: float = 0.012,
                  retreat_ratio: float = 0.15,
                  retreat_abs: float = 0.010) -> str:
    """按 800 ms 窗口内的掌心尺寸变化判断 approach / retreat / steady。"""
    if not samples:
        return "unknown"
    current_ts = float(now if now is not None else samples[-1][0])
    window = [item for item in samples
              if (current_ts - float(item[0])) * 1000.0 <= window_ms]
    if len(window) < 2:
        return "steady"
    first_size = float(window[0][1])
    last_size = float(window[-1][1])
    if first_size <= 0.0:
        return "unknown"
    if (last_size >= first_size * (1.0 + approach_ratio)
            and last_size - first_size >= approach_abs):
        return "approach"
    if (last_size <= first_size * (1.0 - retreat_ratio)
            and first_size - last_size >= retreat_abs):
        return "retreat"
    return "steady"


def count_direction_reversals(points: Sequence[Tuple[float, float]],
                              amplitude: float = 0.03,
                              noise: float = 0.005) -> int:
    """统计 x 方向反转次数；只有相邻两段位移都 ≥ amplitude 才算。"""
    if len(points) < 3:
        return 0
    runs = []  # [direction, accumulated_abs_move]
    previous_x = float(points[0][1])
    for _, x in points[1:]:
        x = float(x)
        delta = x - previous_x
        previous_x = x
        if abs(delta) < noise:
            continue
        direction = 1 if delta > 0 else -1
        if runs and runs[-1][0] == direction:
            runs[-1][1] += abs(delta)
        else:
            runs.append([direction, abs(delta)])
    reversals = 0
    for index in range(1, len(runs)):
        if (runs[index][0] != runs[index - 1][0]
                and runs[index - 1][1] >= amplitude
                and runs[index][1] >= amplitude):
            reversals += 1
    return reversals


def _is_edge(center: Tuple[float, float], margin: float,
             palm_size: float, max_palm_size: float) -> bool:
    x, y = float(center[0]), float(center[1])
    if x < margin or x > 1.0 - margin or y < margin or y > 1.0 - margin:
        return True
    # 手贴镜头/出画：只算“看见”，不算动作。
    return palm_size > max_palm_size


# ---------------------------------------------------------------------------
# 判定引擎
# ---------------------------------------------------------------------------
class HandRuleEngine:
    """把连续 HandObservation 变成稳定状态 + 边沿信号。

    `update(None)` 表示服务不可用；`update([])` 表示服务可用但画面无手。
    `context` 用来切换每阶段计数（如 "stage5"），判定数值本身不变。
    """

    def __init__(self, config: Optional[HandRuleConfig | dict] = None):
        if isinstance(config, HandRuleConfig):
            self.config = config
        else:
            self.config = build_rule_config(config)
        cfg = self.config
        self._context = ""
        self._available = False
        self._seen = False
        self._ambiguous = False
        self._primary: Optional[HandObservation] = None
        self._zone = "unknown"
        self._motion = "unknown"
        self._proximity = "unknown"
        self._gesture = "unknown"
        self._palm_size = 0.0
        self._baseline = 0.0
        self._last_ts = 0.0
        self._last_hand_ts = 0.0
        self._last_state = HandState()

        self._present_since: Optional[float] = None
        self._present_count = 0
        self._absent_since: Optional[float] = None

        self._zone_gate = StableGate(cfg.zone_frames, cfg.zone_ms,
                                     cfg.zone_cooldown_ms)
        self._zone_candidate = "unknown"
        self._zone_points: Deque[Tuple[float, float]] = deque()

        self._point_gate = StableGate(cfg.point_frames, cfg.point_ms,
                                      cfg.point_cooldown_ms)
        self._point_zone = "unknown"
        self._point_allowed: Dict[str, float] = {}
        self._point_points: Deque[Tuple[float, float]] = deque()

        self._palm_gate = StableGate(cfg.open_palm_frames, cfg.open_palm_ms,
                                     cfg.open_palm_cooldown_ms)
        self._palm_points: Deque[Tuple[float, float, float]] = deque()

        self._ok_gate = StableGate(cfg.ok_frames, cfg.ok_ms,
                                   cfg.ok_cooldown_ms)
        self._thumbs_gate = StableGate(cfg.ok_frames, cfg.ok_ms,
                                       cfg.ok_cooldown_ms)
        self._signal_counts: Dict[str, int] = {}

        self._wave_points: Deque[Tuple[float, float]] = deque()
        self._wave_open_since: Optional[float] = None
        self._wave_open_frames = 0
        self._wave_next_allowed = 0.0

        self._basket_gate = StableGate(cfg.basket_frames, cfg.basket_ms,
                                       cfg.basket_cooldown_ms)
        self._in_basket = False
        self._basket_entered_at = 0.0
        self._basket_size = 0.0
        self._basket_out_count = 0
        self._basket_absent_since: Optional[float] = None

        self._motion_points: Deque[Tuple[float, float]] = deque()
        self._approach_streak = 0
        self._retreat_streak = 0
        self._motion_allowed: Dict[str, float] = {}

        self._near = False
        self._very_near = False
        self._far = False

        self._baseline_points: Deque[Tuple[float, float, float, float]] = deque()
        self._baseline_samples: Deque[float] = deque()
        self._baseline_since: Optional[float] = None

    # ------------------------------------------------------------ 公共接口
    @property
    def context(self) -> str:
        return self._context

    def update(self, hands: Optional[Sequence[HandObservation]],
               now: Optional[float] = None,
               *, context: str = "") -> HandState:
        cfg = self.config
        now = time.monotonic() if now is None else float(now)
        signals = []

        if context and context != self._context:
            self._context = context
            self._signal_counts.clear()

        # 时间跳跃（机器睡眠/掉帧）→ 重置规则，避免用旧时间误触发。
        if self._last_ts and now - self._last_ts > 2.0:
            self.reset(keep_baseline=True, keep_cooldown=False)
        self._last_ts = now

        if hands is None:
            self._available = False
            self._seen = False
            self._ambiguous = False
            self._primary = None
            self._reset_tracking()
            self._last_state = self._build_state(now, ())
            return self._last_state

        self._available = True
        primary, ambiguous = pick_primary(
            hands, min_score=cfg.min_hand_score,
            ambiguous_gap=cfg.ambiguous_gap)
        self._ambiguous = ambiguous

        if primary is None:
            self._primary = None
            self._gesture = "unknown"
            self._palm_size = 0.0
            self._present_since = None
            self._present_count = 0
            # 已进入篮子后手出画 400 ms → 视为“手出篮子”，让控制器安排看一眼。
            if self._in_basket:
                if self._basket_absent_since is None:
                    self._basket_absent_since = now
                if ((now - self._basket_absent_since) * 1000.0
                        >= cfg.basket_exit_ms):
                    self._in_basket = False
                    self._basket_absent_since = None
                    signals.append(HandSignal(
                        kind="basket_exit", zone=self._zone, ts=now))
            self._reset_tracking()
            if self._absent_since is None:
                self._absent_since = now
            if (self._seen
                    and (now - self._absent_since) * 1000.0 >= cfg.absent_ms):
                self._seen = False
                signals.append(HandSignal(
                    kind="absent", zone=self._zone, ts=now))
            if (self._baseline
                    and self._last_hand_ts
                    and (now - self._last_hand_ts) * 1000.0
                    >= cfg.baseline_hold_ms):
                self._baseline = 0.0
                self._baseline_points.clear()
                self._baseline_samples.clear()
                self._baseline_since = None
                self._proximity = "unknown"
            self._last_state = self._build_state(now, signals)
            return self._last_state

        self._absent_since = None
        self._basket_absent_since = None
        self._last_hand_ts = now
        self._primary = primary
        self._gesture = str(primary.gesture or "unknown")
        score = float(primary.score or 0.0)
        confidence = float(primary.gesture_confidence or 0.0)
        x, y = float(primary.palm_center[0]), float(primary.palm_center[1])
        size = float(primary.palm_size or 0.0)
        self._palm_size = size
        edge = _is_edge((x, y), cfg.edge_margin, size, cfg.max_palm_size)

        # 看见手：连续 2 帧 + 200 ms；只在上升沿发一次 present。
        if self._present_since is None:
            self._present_since = now
            self._present_count = 1
        else:
            self._present_count += 1
        if (not self._seen
                and self._present_count >= cfg.present_frames
                and (now - self._present_since) * 1000.0 >= cfg.present_ms):
            self._seen = True
            signals.append(HandSignal(
                kind="present", gesture=self._gesture,
                zone=classify_zone(x, cfg.zone_splits,
                                   cfg.zone_hysteresis, self._zone),
                hand=str(primary.handedness or "Unknown"),
                confidence=round(score, 3), ts=now))

        if ambiguous:
            # 两只手分不清是谁：只记录，不产生任何动作信号。
            self._reset_tracking()
            self._zone = "unknown"
            self._last_state = self._build_state(now, signals)
            return self._last_state

        if edge:
            # 画面边缘/贴脸：只算“看见”，所有动作规则重新武装。
            self._reset_tracking()
            self._last_state = self._build_state(now, signals)
            return self._last_state

        self._update_baseline(now, x, y, size)

        # 区域（3 帧 / 250 ms / 抖动 ≤0.04）。
        candidate = classify_zone(x, cfg.zone_splits,
                                  cfg.zone_hysteresis, self._zone)
        if candidate != self._zone_candidate:
            self._zone_candidate = candidate
            self._zone_gate.reset()
            self._zone_points.clear()
        self._zone_points.append((now, x))
        self._prune(self._zone_points, now, max(cfg.zone_ms, 250))
        zone_stable = (max(item[1] for item in self._zone_points)
                       - min(item[1] for item in self._zone_points)
                       <= cfg.zone_jitter)
        if self._zone_gate.feed(zone_stable, now) and candidate != self._zone:
            self._zone = candidate
            signals.append(HandSignal(
                kind="zone", gesture=self._gesture, zone=self._zone,
                value=round(x, 3), ts=now))

        # 指向（point + 置信度 + 3 帧 / 250 ms + 窗口内 x 移动 ≤0.06）。
        is_point = (self._gesture == "point"
                    and confidence >= cfg.point_confidence
                    and score >= cfg.min_action_score)
        if is_point:
            self._point_points.append((now, x))
        else:
            self._point_points.clear()
        self._prune(self._point_points, now, cfg.point_ms)
        point_stable = bool(self._point_points) and (
            max(item[1] for item in self._point_points)
            - min(item[1] for item in self._point_points) <= cfg.point_move)
        if candidate != self._point_zone:
            self._point_zone = candidate
            self._point_gate.reset()
        if (self._point_gate.feed(is_point and point_stable, now)
                and candidate in ("left", "center", "right")):
            allowed = self._point_allowed.get(candidate, 0.0)
            if now >= allowed:
                self._point_allowed[candidate] = (
                    now + cfg.point_cooldown_ms / 1000.0)
                signals.append(HandSignal(
                    kind="point", gesture="point", zone=candidate,
                    value=round(x, 3), confidence=round(confidence, 3),
                    ts=now))

        # 张开手掌（4 帧 / 400 ms / 移动 ≤0.03）。
        is_palm = (self._gesture == "open_palm"
                   and confidence >= cfg.min_gesture_confidence
                   and score >= cfg.min_action_score)
        if is_palm:
            self._palm_points.append((now, x, y))
        else:
            self._palm_points.clear()
        self._prune(self._palm_points, now, cfg.open_palm_ms)
        palm_stable = bool(self._palm_points) and (
            max(item[1] for item in self._palm_points)
            - min(item[1] for item in self._palm_points) <= cfg.open_palm_move
            and max(item[2] for item in self._palm_points)
            - min(item[2] for item in self._palm_points) <= cfg.open_palm_move)
        if self._palm_gate.feed(is_palm and palm_stable, now):
            signals.append(HandSignal(
                kind="open_palm", gesture="open_palm", zone=candidate,
                value=round(size, 4), confidence=round(confidence, 3),
                ts=now))

        # OK / 竖大拇指：只做提示，不映射心情；每阶段最多 2 次。
        for gesture, gate in (("ok", self._ok_gate),
                              ("thumbs_up", self._thumbs_gate)):
            active = (self._gesture == gesture
                      and confidence >= cfg.ok_confidence
                      and score >= cfg.min_action_score)
            if gate.feed(active, now):
                used = self._signal_counts.get(gesture, 0)
                if used < cfg.ok_max_per_stage:
                    self._signal_counts[gesture] = used + 1
                    signals.append(HandSignal(
                        kind=gesture, gesture=gesture, zone=candidate,
                        confidence=round(confidence, 3), ts=now))

        # 挥手（1.2 s 内 3 次方向反转、幅度 ≥0.03、连续 5 帧 / 600 ms）。
        if is_palm:
            if self._wave_open_since is None:
                self._wave_open_since = now
                self._wave_open_frames = 1
            else:
                self._wave_open_frames += 1
            self._wave_points.append((now, x))
        else:
            self._wave_open_since = None
            self._wave_open_frames = 0
            self._wave_points.clear()
        self._prune(self._wave_points, now, cfg.wave_window_ms)
        reversals = count_direction_reversals(
            list(self._wave_points), amplitude=cfg.wave_amplitude)
        if (reversals >= cfg.wave_reversals
                and self._wave_open_frames >= cfg.wave_frames
                and self._wave_open_since is not None
                and (now - self._wave_open_since) * 1000.0 >= cfg.wave_ms
                and now >= self._wave_next_allowed):
            self._wave_next_allowed = now + cfg.wave_cooldown_ms / 1000.0
            # 触发后清空窗口，避免继续挥手时立刻重复。
            self._wave_points.clear()
            self._wave_open_since = now
            self._wave_open_frames = 0
            signals.append(HandSignal(
                kind="wave", gesture="open_palm", zone=candidate,
                value=float(reversals), confidence=round(confidence, 3),
                ts=now))

        self._update_basket(now, x, y, size, score, signals)
        self._update_motion(now, x, y, size, signals)
        self._update_proximity(now, size, signals)

        self._last_state = self._build_state(now, signals)
        return self._last_state

    def reset(self, keep_baseline: bool = False,
              keep_cooldown: bool = True) -> None:
        """手出画/切换阶段/时间跳跃时清空规则；基线默认保留。"""
        self._reset_tracking(keep_cooldown=keep_cooldown)
        self._present_since = None
        self._present_count = 0
        self._absent_since = None
        self._seen = False
        self._ambiguous = False
        self._primary = None
        self._zone = "unknown"
        self._zone_candidate = "unknown"
        self._motion = "unknown"
        self._gesture = "unknown"
        self._palm_size = 0.0
        # 每阶段次数限额跨“手出画/时间跳跃”保留；只在新 context 时清零。
        self._point_allowed.clear()
        self._motion_allowed.clear()
        self._wave_next_allowed = 0.0 if not keep_cooldown else (
            self._wave_next_allowed)
        if not keep_baseline:
            self._baseline = 0.0
            self._baseline_points.clear()
            self._baseline_samples.clear()
            self._baseline_since = None
            self._proximity = "unknown"
        self._last_state = self._build_state(self._last_ts, ())

    def snapshot(self) -> HandState:
        return self._last_state

    # ------------------------------------------------------------ 内部规则
    def _reset_tracking(self, keep_cooldown: bool = True) -> None:
        for gate in (self._zone_gate, self._point_gate, self._palm_gate,
                     self._ok_gate, self._thumbs_gate, self._basket_gate):
            gate.reset(keep_cooldown=keep_cooldown)
        self._zone_points.clear()
        self._point_points.clear()
        self._palm_points.clear()
        self._wave_points.clear()
        self._wave_open_since = None
        self._wave_open_frames = 0
        self._basket_out_count = 0
        self._basket_absent_since = None
        self._approach_streak = 0
        self._retreat_streak = 0
        self._motion = "unknown"

    @staticmethod
    def _prune(points: Deque, now: float, window_ms: int) -> None:
        while points and (now - points[0][0]) * 1000.0 > window_ms:
            points.popleft()

    def _update_baseline(self, now: float, x: float, y: float,
                         size: float) -> None:
        cfg = self.config
        if size <= 0.0:
            return
        if self._baseline_since is None:
            self._baseline_since = now
        self._baseline_points.append((now, x, y, size))
        self._prune(self._baseline_points, now, cfg.baseline_ms)
        sizes = [item[3] for item in self._baseline_points]
        if not sizes:
            return

        if not self._baseline:
            # 1.5 秒稳定 + 尺寸波动 ≤8% → 取中位数做基线。
            if (now - self._baseline_since) * 1000.0 < cfg.baseline_ms:
                return
            xs = [item[1] for item in self._baseline_points]
            ys = [item[2] for item in self._baseline_points]
            if (max(xs) - min(xs) > cfg.baseline_move
                    or max(ys) - min(ys) > cfg.baseline_move):
                return
            low, high = min(sizes), max(sizes)
            if low <= 0.0 or (high - low) / low > cfg.baseline_size_band:
                return
            candidate = float(median(sizes))
            if cfg.baseline_min <= candidate <= cfg.baseline_max:
                self._baseline = candidate
                self._baseline_samples.clear()
            return

        # 已标定：只接受合理尺寸，缓慢更新；10 秒内变化 >30% → 重新标定。
        if not (cfg.baseline_min <= size <= cfg.baseline_max):
            return
        self._baseline_samples.append((now, size))
        self._prune(self._baseline_samples, now, cfg.recalibrate_ms)
        if (len(self._baseline_samples) >= 2
                and abs(size - self._baseline)
                / self._baseline > cfg.recalibrate_ratio
                and (now - self._baseline_samples[0][0]) * 1000.0
                >= cfg.recalibrate_ms):
            self._baseline = 0.0
            self._baseline_points.clear()
            self._baseline_samples.clear()
            self._baseline_since = None
            return
        self._baseline = (self._baseline * (1.0 - cfg.baseline_alpha)
                          + size * cfg.baseline_alpha)

    def _update_basket(self, now: float, x: float, y: float,
                       size: float, score: float, signals: list) -> None:
        cfg = self.config
        inside = in_roi((x, y), cfg.basket_roi) and score >= cfg.min_action_score
        if inside:
            self._basket_out_count = 0
            if self._basket_gate.feed(True, now):
                self._in_basket = True
                self._basket_entered_at = now
                self._basket_size = size
                signals.append(HandSignal(
                    kind="basket_enter", zone=self._zone,
                    value=round(size, 4), ts=now))
        else:
            self._basket_gate.feed(False, now)
            if self._in_basket:
                self._basket_out_count += 1
                if self._basket_out_count >= cfg.basket_exit_frames:
                    self._in_basket = False
                    self._basket_out_count = 0
                    signals.append(HandSignal(
                        kind="basket_exit", zone=self._zone,
                        value=round(size, 4), ts=now))

    def _update_motion(self, now: float, x: float, y: float,
                       size: float, signals: list) -> None:
        cfg = self.config
        if size <= 0.0:
            return
        self._motion_points.append((now, size))
        self._prune(self._motion_points, now, cfg.approach_window_ms)
        if len(self._motion_points) < 2 or self._baseline <= 0.0:
            self._motion = "steady"
            return
        direction = detect_motion(
            list(self._motion_points), now=now,
            window_ms=cfg.approach_window_ms,
            approach_ratio=cfg.approach_ratio,
            approach_abs=cfg.approach_abs,
            retreat_ratio=cfg.retreat_ratio,
            retreat_abs=cfg.retreat_abs)
        self._approach_streak = (self._approach_streak + 1
                                 if direction == "approach" else 0)
        self._retreat_streak = (self._retreat_streak + 1
                                if direction == "retreat" else 0)
        for kind, streak in (("approach", self._approach_streak),
                             ("retreat", self._retreat_streak)):
            if streak < cfg.motion_confirm_frames:
                continue
            if now < self._motion_allowed.get(kind, 0.0):
                continue
            self._motion_allowed[kind] = now + cfg.motion_cooldown_ms / 1000.0
            self._motion = kind
            signals.append(HandSignal(
                kind=kind, gesture=self._gesture, zone=self._zone,
                value=round(size, 4), ts=now))
            if kind == "approach":
                self._approach_streak = 0
            else:
                self._retreat_streak = 0
        if direction == "steady":
            self._motion = "steady"

    def _update_proximity(self, now: float, size: float, signals: list) -> None:
        cfg = self.config
        previous = self._proximity
        proximity = classify_proximity(size, self._baseline,
                                       previous=previous, config=cfg)
        if proximity != previous and proximity in ("near", "very_near", "far"):
            signals.append(HandSignal(
                kind=proximity, gesture=self._gesture, zone=self._zone,
                value=round(size, 4), ts=now))
        self._proximity = proximity

    def _build_state(self, now: float,
                     signals: Iterable[HandSignal]) -> HandState:
        return HandState(
            available=self._available,
            seen=self._seen,
            ambiguous=self._ambiguous,
            primary=self._primary,
            zone=self._zone,
            motion=self._motion,
            proximity=self._proximity,
            gesture=self._gesture,
            palm_size=round(self._palm_size, 4),
            baseline=round(self._baseline, 4),
            signals=tuple(signals),
            ts=now,
        )

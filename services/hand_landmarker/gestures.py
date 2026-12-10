"""21 点手部关键点 → 手势分类。

只依赖纯 Python，不导入 mediapipe，方便单测，也方便别的进程复用。

坐标约定：MediaPipe 归一化图像坐标 (x, y)，原点在左上角，y 向下，取值 0..1。
aspect = 图像宽度 / 高度；传入后把 x 拉到和 y 同尺度，避免 16:9 画面把横向压扁。
"""
from __future__ import annotations

import math
from typing import Sequence

Point = tuple[float, float]

# MediaPipe 手部 21 点索引
WRIST = 0
THUMB_CMC, THUMB_MCP, THUMB_IP, THUMB_TIP = 1, 2, 3, 4
INDEX_MCP, INDEX_PIP, INDEX_DIP, INDEX_TIP = 5, 6, 7, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_DIP, MIDDLE_TIP = 9, 10, 11, 12
RING_MCP, RING_PIP, RING_DIP, RING_TIP = 13, 14, 15, 16
PINKY_MCP, PINKY_PIP, PINKY_DIP, PINKY_TIP = 17, 18, 19, 20

# 21 点骨架连线（与 MediaPipe HAND_CONNECTIONS 一致，自带常量避免依赖旧 solutions API）
HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),          # 拇指
    (0, 5), (5, 6), (6, 7), (7, 8),          # 食指
    (5, 9), (9, 10), (10, 11), (11, 12),     # 中指
    (9, 13), (13, 14), (14, 15), (15, 16),   # 无名指
    (13, 17), (17, 18), (18, 19), (19, 20),  # 小指
    (0, 17),                                  # 掌根
)

# name -> (mcp, pip, tip)
FINGERS = {
    "index": (INDEX_MCP, INDEX_PIP, INDEX_TIP),
    "middle": (MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP),
    "ring": (RING_MCP, RING_PIP, RING_TIP),
    "pinky": (PINKY_MCP, PINKY_PIP, PINKY_TIP),
}

# 指尖到腕部距离 / 第二关节到腕部距离，超过该比值视为伸直。
EXTEND_RATIO = 1.15


def _xy(landmarks: Sequence[Sequence[float]], index: int, aspect: float) -> Point:
    point = landmarks[index]
    return float(point[0]) * aspect, float(point[1])


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def palm_size(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> float:
    """掌根到四个掌指关节的平均距离，作为手大小/远近的尺度。"""
    wrist = _xy(landmarks, WRIST, aspect)
    joints = (INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)
    return sum(_dist(wrist, _xy(landmarks, i, aspect)) for i in joints) / len(joints)


def palm_center(landmarks: Sequence[Sequence[float]]) -> Point:
    """掌心近似点：腕部 + 四个掌指关节的平均（原始归一化坐标）。"""
    ids = (WRIST, INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)
    xs = [float(landmarks[i][0]) for i in ids]
    ys = [float(landmarks[i][1]) for i in ids]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def finger_ratios(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> dict:
    """每根手指：指尖到腕部距离 ÷ 第二关节到腕部距离。伸直 > 1.15，收拢 < 1。"""
    wrist = _xy(landmarks, WRIST, aspect)
    ratios = {}
    for name, (_, pip, tip) in FINGERS.items():
        d_pip = _dist(wrist, _xy(landmarks, pip, aspect))
        d_tip = _dist(wrist, _xy(landmarks, tip, aspect))
        ratios[name] = (d_tip / d_pip) if d_pip > 1e-6 else 0.0
    return ratios


def finger_states(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> dict:
    return {name: ratio > EXTEND_RATIO for name, ratio in finger_ratios(landmarks, aspect).items()}


def thumb_extended(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> bool:
    """拇指伸直：指尖离小指根明显比拇指第二关节更远。"""
    ref = _xy(landmarks, PINKY_MCP, aspect)
    d_ip = _dist(ref, _xy(landmarks, THUMB_IP, aspect))
    d_tip = _dist(ref, _xy(landmarks, THUMB_TIP, aspect))
    return d_ip > 1e-6 and d_tip > d_ip * 1.12


def pinch_ratio(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> float:
    """拇指尖与食指尖距离 ÷ 掌尺度；越小越接近捏合（OK 手势）。"""
    scale = palm_size(landmarks, aspect)
    if scale <= 1e-6:
        return 99.0
    return _dist(_xy(landmarks, THUMB_TIP, aspect),
                 _xy(landmarks, INDEX_TIP, aspect)) / scale


def _confidence(ratios: dict, pinch: float, gesture: str) -> float:
    """按“离判定阈值多远”给一个 0.5–1.0 的启发式置信度，不冒充概率。"""
    margins = [abs(value - EXTEND_RATIO) for value in ratios.values()]
    clear = sum(1 for margin in margins if margin > 0.20) / len(margins)
    score = 0.55 + 0.45 * clear
    if gesture == "ok":
        # 捏合越紧越确定
        score = max(score, 1.0 - min(0.45, pinch / 1.2))
    return round(max(0.0, min(1.0, score)), 3)


def analyze(landmarks: Sequence[Sequence[float]], aspect: float = 1.0) -> dict:
    """把 21 点换算成手势、手指状态、掌心位置和尺度。"""
    if len(landmarks) < 21:
        raise ValueError(f"需要 21 个关键点，实际 {len(landmarks)}")

    ratios = finger_ratios(landmarks, aspect)
    states = {name: ratio > EXTEND_RATIO for name, ratio in ratios.items()}
    thumb = thumb_extended(landmarks, aspect)
    extended = sum(1 for value in states.values() if value)
    pinch = pinch_ratio(landmarks, aspect)
    scale = palm_size(landmarks, aspect)
    center = palm_center(landmarks)

    # 判定顺序：捏合 → 张开 → 拇指单独 → 握拳 → 单指/双指/三指。
    if pinch < 0.60 and (states["middle"] or states["ring"] or states["pinky"]):
        gesture = "ok"
    elif extended >= 4:
        gesture = "open_palm"
    elif extended == 0 and thumb and _xy(landmarks, THUMB_TIP, aspect)[1] < \
            _xy(landmarks, WRIST, aspect)[1] - 0.5 * scale:
        gesture = "thumbs_up"
    elif extended == 0:
        gesture = "fist"
    elif extended == 1 and states["index"]:
        gesture = "point"
    elif extended == 2 and states["index"] and states["middle"]:
        gesture = "victory"
    elif extended == 3 and states["index"] and states["middle"] and states["ring"]:
        gesture = "three"
    else:
        gesture = "unknown"

    return {
        "gesture": gesture,
        "confidence": _confidence(ratios, pinch, gesture),
        "fingers": states,
        "thumb_extended": thumb,
        "extended_count": extended,
        "open_palm": gesture == "open_palm",
        "fist": gesture == "fist",
        "pinch_ratio": round(pinch, 3),
        "palm_center": [round(center[0], 4), round(center[1], 4)],
        "palm_size": round(scale, 4),
    }

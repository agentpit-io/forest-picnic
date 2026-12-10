"""G01 单元测试用合成手部关键点（仅测试/验收使用，不进入生产路径）。"""
from __future__ import annotations

import math

from services.hand_vision import HandObservation


def _base(kind: str):
    wrist = (0.0, 0.16)
    if kind == "rock":
        thumb = [(-0.08, 0.12), (-0.12, 0.08), (-0.14, 0.05), (-0.15, 0.02)]
    else:
        thumb = [(-0.08, 0.12), (-0.13, 0.07), (-0.18, 0.01), (-0.22, -0.05)]
    fingers = {
        "index": ((-0.10, -0.02), (-0.12, -0.10), (-0.13, -0.16), (-0.14, -0.21)),
        "middle": ((0.00, -0.04), (0.00, -0.12), (0.00, -0.18), (0.00, -0.23)),
        "ring": ((0.09, -0.03), (0.11, -0.11), (0.12, -0.17), (0.13, -0.22)),
        "pinky": ((0.17, 0.00), (0.20, -0.07), (0.22, -0.12), (0.24, -0.17)),
    }
    folded = {
        "index": ((-0.10, -0.02), (-0.12, -0.06), (-0.11, -0.01), (-0.10, 0.04)),
        "middle": ((0.00, -0.04), (0.00, -0.08), (0.00, -0.03), (0.00, 0.03)),
        "ring": ((0.09, -0.03), (0.11, -0.07), (0.10, -0.02), (0.10, 0.04)),
        "pinky": ((0.17, 0.00), (0.20, -0.04), (0.19, 0.01), (0.18, 0.06)),
    }
    if kind == "rock":
        use = folded
    elif kind == "paper":
        use = fingers
    elif kind == "scissors":
        use = {k: (fingers[k] if k in ("index", "middle") else folded[k])
               for k in fingers}
        use["index"] = (fingers["index"][0], fingers["index"][1],
                        (-0.18, -0.14), (-0.23, -0.20))
        use["middle"] = (fingers["middle"][0], fingers["middle"][1],
                         (0.10, -0.15), (0.15, -0.21))
    elif kind == "three":
        use = {k: (fingers[k] if k in ("index", "middle", "ring")
                   else folded[k]) for k in fingers}
    elif kind == "scissors_together":
        # 两指伸直但并在一起：规则应判 UNKNOWN，而不是硬猜剪刀
        use = {k: (fingers[k] if k in ("index", "middle") else folded[k])
               for k in fingers}
        use["index"] = (fingers["index"][0], fingers["index"][1],
                        (-0.02, -0.16), (-0.005, -0.22))
        use["middle"] = (fingers["middle"][0], fingers["middle"][1],
                         (0.01, -0.17), (0.005, -0.23))
    else:
        raise ValueError(kind)
    points = [wrist] + thumb
    for name in ("index", "middle", "ring", "pinky"):
        points += list(use[name])
    return points


def landmarks(kind: str, scale: float = 1.0, angle_deg: float = 0.0,
              mirror: bool = False, cx: float = 0.50,
              cy: float = 0.70, z: float = 0.0):
    """生成 21 点归一化坐标；可缩放/旋转/镜像，用于尺度与左右手测试。"""
    angle = math.radians(angle_deg)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    out = []
    for x, y in _base(kind):
        x *= scale
        y *= scale
        if mirror:
            x = -x
        rx = x * cos_a - y * sin_a + cx
        ry = x * sin_a + y * cos_a + cy
        out.append((round(rx, 6), round(ry, 6), float(z)))
    return out


def observation(kind: str, score: float = 0.95, label: str = "unknown",
                **kwargs) -> HandObservation:
    points = landmarks(kind, **kwargs)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return HandObservation(
        handedness="Right", score=score, gesture=label,
        gesture_confidence=0.9, open_palm=kind == "paper",
        fist=kind == "rock", palm_center=(sum(xs) / 21, sum(ys) / 21),
        palm_size=0.12, landmarks=tuple(points))

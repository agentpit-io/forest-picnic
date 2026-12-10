"""G01「猜拳大挑战」纯逻辑：回合、胜负、话术、事件（不依赖 Qt）。

硬边界（V2 / PRD §6 G01）：
- 只玩 1–3 回合，儿童可随时结束；不扣奖励、不评判对错；
- 每回合都发一颗参与星星，输赢不改变星星数量；
- UNKNOWN 只说“我没看清”，绝不说“你做错了”；
- 机器人出拳在配置的手势池里均匀随机；默认只出机械手能表达的石头/布，
  保证屏幕、语音、机械手三者一致；
- 所有识别/选择/出拳/结果/机械手结果都写结构化事件，不保存任何音视频，
  不做人脸/情绪推断。

界面与计时器在 `stages/reward_g01.py`；这里可以直接单测。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from services.rps_classifier import (
    GESTURE_NAMES,
    PAPER,
    ROCK,
    RPS_GESTURES,
    SCISSORS,
    UNKNOWN,
    RpsConfig,
    build_rps_config,
)

# 阶段
PHASE_INTRO = "INTRO"
PHASE_DEMO = "DEMO"
PHASE_READY = "READY"
PHASE_CAPTURE = "CAPTURE"
PHASE_RESULT = "RESULT"
PHASE_END = "END"
PHASES = (PHASE_INTRO, PHASE_DEMO, PHASE_READY,
          PHASE_CAPTURE, PHASE_RESULT, PHASE_END)

RESULTS = ("win", "tie", "lose")
RESULT_LINES = {
    "win": "你赢啦，好厉害！",
    "tie": "我们一样，真巧！",
    "lose": "我赢啦，再来一次？",
}

INTRO_LINE = "我们来玩猜拳吧。"
READY_LINE = "准备好了吗？我们一起玩。"
WATCHING_LINE = "我正在看你的手势。"
UNKNOWN_LINE = "我没看清，你可以再做一次，也可以点屏幕。"
END_LINE = "谢谢你和我玩猜拳！"
HELP_LINE = "我们轮流出石头、剪刀、布。做手势，或者点屏幕上的大按钮。"

# 默认难度预设：只调整回合数/倒计时/采集窗口/示范时长与提示量，
# 不改评分、不扣奖励，也不改识别阈值（稳定帧数始终走顶层配置）。
DEFAULT_PRESETS: Dict[str, dict] = {
    "gentle": {
        "rounds": 1,
        "countdown_s": 0,
        "capture_window_s": 18,
        "hint_level": "high",
        "demo_ms": 2400,
    },
    "easy": {
        "rounds": 2,
        "countdown_s": 0,
        "capture_window_s": 15,
        "hint_level": "high",
        "demo_ms": 2200,
    },
    "standard": {
        "rounds": 3,
        "countdown_s": 3,
        "capture_window_s": 12,
        "hint_level": "normal",
        "demo_ms": 1800,
    },
}
DEFAULT_ROBOT_POOL: Tuple[str, ...] = (ROCK, PAPER)
DEFAULT_HAND_ACTIONS: Dict[str, str] = {
    ROCK: "H08",       # 收拳归位：机械手没有“握拳亮牌”，用安全收回表达
    PAPER: "H05",      # 张掌
    SCISSORS: "H06",   # 机械手不能摆剪刀：只做共同亮牌动作，并如实记 unavailable
    "celebrate": "H07",
}

BEATS = {ROCK: SCISSORS, SCISSORS: PAPER, PAPER: ROCK}


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _clamp_float(value, low: float, high: float, default: float) -> float:
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class RewardG01Config:
    enabled: bool = False
    rounds: int = 3
    countdown_s: int = 3
    capture_window_s: float = 12.0
    result_hold_ms: int = 2600
    intro_ms: int = 2000
    demo_ms: int = 1800
    ready_ms: int = 1200
    end_hold_ms: int = 1800
    hint_level: str = "normal"
    difficulty: str = "standard"
    robot_gesture_pool: Tuple[str, ...] = DEFAULT_ROBOT_POOL
    hand_actions: Dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_HAND_ACTIONS))
    voice_enabled: bool = True
    sound_enabled: bool = True
    seed: Optional[int] = None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_raw(cls, raw: Optional[dict]) -> "RewardG01Config":
        source = dict(raw or {})
        difficulty = str(source.get("difficulty", "standard") or "standard")
        presets = source.get("difficulties")
        preset = dict(DEFAULT_PRESETS.get(difficulty,
                                          DEFAULT_PRESETS["standard"]))
        if isinstance(presets, dict):
            override = presets.get(difficulty)
            if isinstance(override, dict):
                preset.update(override)
        merged = dict(source)
        # 难度预设负责回合数/倒计时/采集窗口/示范与提示量。
        # 若配置里写的是“标准档的默认值”，视作未自定义，允许切换 difficulty
        # 后直接生效；只有明显不同的显式数值才覆盖预设。
        standard = DEFAULT_PRESETS["standard"]
        for key, value in preset.items():
            if key not in merged or merged[key] == standard.get(key):
                merged[key] = value

        pool_raw = merged.get("robot_gesture_pool")
        if isinstance(pool_raw, (list, tuple)):
            pool = tuple(str(item).upper() for item in pool_raw
                         if str(item).upper() in RPS_GESTURES)
        else:
            pool = DEFAULT_ROBOT_POOL
        if not pool:
            pool = DEFAULT_ROBOT_POOL

        actions = dict(DEFAULT_HAND_ACTIONS)
        custom = merged.get("hand_actions")
        if isinstance(custom, dict):
            for key, value in custom.items():
                if key in (ROCK, PAPER, SCISSORS, "celebrate") and value:
                    actions[key] = str(value)

        return cls(
            enabled=bool(merged.get("enabled", False)),
            rounds=_clamp_int(merged.get("rounds"), 1, 3, 3),
            countdown_s=_clamp_int(merged.get("countdown_s"), 0, 5, 3),
            capture_window_s=_clamp_float(
                merged.get("capture_window_s"), 3.0, 60.0, 12.0),
            result_hold_ms=_clamp_int(
                merged.get("result_hold_ms"), 300, 10000, 2600),
            intro_ms=_clamp_int(merged.get("intro_ms"), 200, 10000, 2000),
            demo_ms=_clamp_int(merged.get("demo_ms"), 200, 10000, 1800),
            ready_ms=_clamp_int(merged.get("ready_ms"), 200, 5000, 1200),
            end_hold_ms=_clamp_int(
                merged.get("end_hold_ms"), 300, 10000, 1800),
            hint_level=str(merged.get("hint_level", "normal") or "normal"),
            difficulty=difficulty,
            robot_gesture_pool=pool,
            hand_actions=actions,
            voice_enabled=bool(merged.get("voice", True)),
            sound_enabled=bool(merged.get("sound", True)),
            seed=(merged.get("seed")
                  if isinstance(merged.get("seed"), int) else None),
            raw=merged,
        )

    @property
    def rps(self) -> RpsConfig:
        rps_raw = dict(self.raw)
        return build_rps_config(rps_raw)


@dataclass(frozen=True)
class RoundOutcome:
    round_no: int
    child: str
    robot: str
    result: str                 # win / tie / lose（儿童视角）
    source: str = "touch"       # camera / touch
    confidence: float = 1.0
    star: bool = True

    @property
    def child_name(self) -> str:
        return GESTURE_NAMES.get(self.child, "没看清")

    @property
    def robot_name(self) -> str:
        return GESTURE_NAMES.get(self.robot, "没看清")

    @property
    def line(self) -> str:
        return RESULT_LINES.get(self.result, "")

    @property
    def subtitle(self) -> str:
        return f"你选了{self.child_name}，{self.line}"


def judge_rps(child: str, robot: str) -> str:
    """儿童视角的胜负：win / tie / lose。"""
    if child not in RPS_GESTURES or robot not in RPS_GESTURES:
        return "tie"
    if child == robot:
        return "tie"
    return "win" if BEATS.get(child) == robot else "lose"


def choice_line(gesture: str) -> str:
    return f"我看到啦，你选了{GESTURE_NAMES.get(gesture, '这个')}！"


class RewardGame:
    """G01 回合状态机；不碰 UI、不启动计时器、不做 I/O。"""

    def __init__(self, raw_config: Optional[dict] = None, events=None,
                 rng: Optional[random.Random] = None):
        self.config = RewardG01Config.from_raw(raw_config)
        self.events = events
        self.rng = rng or random.Random(self.config.seed)
        self.phase = PHASE_INTRO
        self.round_no = 0
        self.outcomes: List[RoundOutcome] = []
        self.star_count = 0
        self.unknown_count = 0
        self.ended = False
        self._started = False

    # ------------------------------------------------------------ 查询
    @property
    def total_rounds(self) -> int:
        return self.config.rounds

    @property
    def rounds_left(self) -> int:
        return max(0, self.total_rounds - self.round_no)

    @property
    def can_continue(self) -> bool:
        return not self.ended and self.round_no < self.total_rounds

    @property
    def last_outcome(self) -> Optional[RoundOutcome]:
        return self.outcomes[-1] if self.outcomes else None

    def gesture_name(self, gesture: str) -> str:
        return GESTURE_NAMES.get(gesture, "没看清")

    # ------------------------------------------------------------ 流程
    def start(self) -> bool:
        if self._started:
            return False
        self._started = True
        self.phase = PHASE_INTRO
        self._log("g01_start", rounds=self.total_rounds,
                  difficulty=self.config.difficulty,
                  robot_pool=list(self.config.robot_gesture_pool),
                  countdown_s=self.config.countdown_s,
                  capture_window_s=self.config.capture_window_s)
        return True

    def begin_demo(self) -> bool:
        if self.ended or self.phase != PHASE_INTRO:
            return False
        self.phase = PHASE_DEMO
        return True

    def begin_round(self) -> bool:
        if self.ended:
            return False
        if self.round_no >= self.total_rounds:
            self.finish("complete")
            return False
        self.round_no += 1
        self.phase = PHASE_READY
        self._log("g01_round_start", round=self.round_no,
                  total_rounds=self.total_rounds)
        return True

    def begin_capture(self) -> bool:
        if self.phase != PHASE_READY:
            return False
        self.phase = PHASE_CAPTURE
        return True

    def child_choice(self, gesture: str, source: str = "touch",
                     stable: bool = True, confidence: float = 1.0,
                     reason: str = "") -> Optional[RoundOutcome]:
        """接受一次儿童选择；不确定/不稳定时记 UNKNOWN 并返回 None。"""
        if self.phase != PHASE_CAPTURE or self.ended:
            return None
        normalized = str(gesture or "").upper()
        if (normalized not in RPS_GESTURES or not stable
                or float(confidence) < self.config.rps.min_confidence):
            self.report_unknown(
                source=source,
                reason=reason or ("not_stable" if not stable else "low_confidence"),
                gesture=normalized if normalized in RPS_GESTURES else UNKNOWN,
                confidence=confidence)
            return None

        robot = self.pick_robot()
        result = judge_rps(normalized, robot)
        outcome = RoundOutcome(
            round_no=self.round_no, child=normalized, robot=robot,
            result=result, source=str(source or "touch"),
            confidence=round(float(confidence), 3), star=True)
        self.outcomes.append(outcome)
        self.star_count += 1
        self.phase = PHASE_RESULT
        self._log("g01_child_choice", round=self.round_no,
                  source=outcome.source, gesture=normalized,
                  stable=bool(stable), confidence=outcome.confidence,
                  reason=str(reason or ""))
        self._log("g01_robot_choice", round=self.round_no, gesture=robot,
                  pool=list(self.config.robot_gesture_pool))
        self._log("g01_round_result", round=self.round_no,
                  child=normalized, robot=robot, result=result,
                  child_name=GESTURE_NAMES[normalized],
                  robot_name=GESTURE_NAMES[robot], star=1,
                  star_total=self.star_count)
        return outcome

    def report_unknown(self, source: str = "camera",
                       reason: str = "unknown",
                       gesture: str = UNKNOWN,
                       confidence: float = 0.0) -> None:
        """记录一次“没看清”；同一回合可以重试，日志照实记录。"""
        self.unknown_count += 1
        self._log("g01_unknown", round=self.round_no,
                  source=str(source or "camera"),
                  gesture=str(gesture or UNKNOWN),
                  reason=str(reason or "unknown"),
                  confidence=round(float(confidence), 3))

    def pick_robot(self) -> str:
        pool = self.config.robot_gesture_pool or DEFAULT_ROBOT_POOL
        return self.rng.choice(list(pool))

    def next_round(self) -> bool:
        if self.ended:
            return False
        if self.round_no >= self.total_rounds:
            self.finish("complete")
            return False
        return self.begin_round()

    def finish(self, reason: str = "complete") -> bool:
        if self.ended:
            return False
        self.ended = True
        self.phase = PHASE_END
        self._log("g01_end", reason=str(reason or "complete"),
                  rounds_played=self.round_no,
                  total_rounds=self.total_rounds,
                  star_total=self.star_count,
                  unknown_count=self.unknown_count)
        return True

    # ------------------------------------------------------------ 机械手事件
    def hand_action_for(self, gesture: str) -> Optional[str]:
        return self.config.hand_actions.get(str(gesture).upper())

    def log_hand_action(self, gesture: str, action_id: str,
                        result: str = "dispatched", **fields) -> None:
        self._log("g01_hand_action", round=self.round_no,
                  gesture=str(gesture or UNKNOWN).upper(),
                  hand_action_id=str(action_id or ""),
                  result=str(result or ""), **fields)

    def log_hand_unavailable(self, gesture: str, reason: str = "",
                             action_id: str = "") -> None:
        self._log("g01_hand_unavailable", round=self.round_no,
                  gesture=str(gesture or UNKNOWN).upper(),
                  hand_action_id=str(action_id or ""),
                  reason=str(reason or "unavailable"))

    # ------------------------------------------------------------ 内部
    def _log(self, event_type: str, **fields) -> None:
        if self.events is None:
            return
        try:
            self.events.log(event_type, stage_id="G01", **fields)
        except Exception:
            pass

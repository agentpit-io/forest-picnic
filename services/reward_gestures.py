"""奖励手势随机化：在“有意义的参与”节点给一次温和的机械手回应。

设计边界（V2 专项 A/C 节）：
- 奖励的是自主选择、放入道具、完成轮流回合、表达需求、与成人共同完成，
  不是“答对”。系统内部不出现失败/答错判定；
- 只从白名单动作里选：H01 挥手、H05 张开邀请、H07 小幅庆祝、
  H08 安全归位、H09/T01 击掌、H10 OK、H11 竖大拇指；
- 同一阶段最多完整邀请一次（默认 max_per_stage=1），避免过度刺激；
- 避免连续两次同一个手势；支持固定 seed，测试可复现；
- 桥接上报不支持某个动作时绝不伪造：记录 reward_gesture_fallback，
  屏幕字幕/动画照常，机械手退回 H07/H05/H08。
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_POOL: Tuple[str, ...] = ("H10", "H11", "H07")

# 语义动作 ID → 桥接动作名（与 services/hand.py / hand_client.py 一致）
BRIDGE_ACTIONS: Dict[str, str] = {
    "H01": "wave",
    "H02": "point_left",
    "H03": "point_center",
    "H04": "point_right",
    "H05": "open_palm",
    "H06": "retract",
    "H07": "celebrate",
    "H08": "rest+stop",
    "H09": "high_five",
    "H10": "ok_sign",
    "H11": "thumbs_up",
    "T01": "high_five",
    "T02": "comfort_touch",
}

# 需要静止触摸流程的动作：先锁止掌心，再等待触觉确认。
TOUCH_ACTIONS = {"H09": "high_five", "T01": "high_five", "T02": "comfort_touch"}

# 屏幕可表达集合：每个奖励手势都有对应字幕提示。
SCREEN_CUES: Dict[str, str] = {
    "H01": "团团挥挥手",
    "H05": "团团张开手掌",
    "H07": "团团拍拍手",
    "H09": "和团团击个掌",
    "T01": "和团团击个掌",
    "H10": "团团比个 OK",
    "H11": "团团竖起大拇指",
}

# 不支持时的降级顺序：优先非接触、动作幅度小的庆祝/邀请/归位。
FALLBACK_CHAIN: Tuple[str, ...] = ("H07", "H05", "H08")

ALLOWED_REWARD_ACTIONS = tuple(BRIDGE_ACTIONS)


@dataclass(frozen=True)
class RewardChoice:
    action_id: str
    bridge_action: str
    fallback_from: Optional[str] = None
    reason: str = ""

    @property
    def is_touch(self) -> bool:
        return self.action_id in TOUCH_ACTIONS

    @property
    def touch_action(self) -> Optional[str]:
        return TOUCH_ACTIONS.get(self.action_id)

    @property
    def cue(self) -> str:
        return SCREEN_CUES.get(self.action_id, "")

    @property
    def fell_back(self) -> bool:
        return self.fallback_from is not None


class RewardGesturePicker:
    """可复现的奖励手势选择器；同一个实例跨阶段记忆“上一次”。"""

    def __init__(self, config: Optional[dict] = None, events=None,
                 rng: Optional[random.Random] = None):
        cfg = config or {}
        self.cfg = cfg
        self.events = events
        self.enabled = bool(cfg.get("enabled", True))
        pool = cfg.get("pool") or list(DEFAULT_POOL)
        self.pool: Tuple[str, ...] = tuple(
            str(action) for action in pool if str(action) in BRIDGE_ACTIONS)
        self.max_per_stage = max(1, int(cfg.get("max_per_stage", 1)))
        self.seed = cfg.get("seed")
        self.rng = rng or random.Random(self.seed)
        self._counts: Dict[str, int] = {}
        self._last_action: Optional[str] = None

    # ------------------------------------------------------------ 选择
    def choose(self, stage_id: str, supported: Optional[Iterable[str]] = None,
               screen_actions: Optional[Iterable[str]] = None,
               reason: str = "") -> Optional[RewardChoice]:
        if not self.enabled:
            self._log("reward_gesture_skipped", stage_id=stage_id,
                      reason="disabled")
            return None
        used = self._counts.get(stage_id, 0)
        if used >= self.max_per_stage:
            self._log("reward_gesture_skipped", stage_id=stage_id,
                      reason="max_per_stage", used=used)
            return None

        supported_set = None if supported is None else {
            str(action) for action in supported}
        screen_set = None if screen_actions is None else {
            str(action) for action in screen_actions}

        candidates = [action for action in self.pool
                      if self._can_express(action, supported_set, screen_set)]
        if len(candidates) > 1 and self._last_action in candidates:
            candidates = [a for a in candidates if a != self._last_action]

        fallback_from = None
        if candidates:
            action = self.rng.choice(candidates)
        else:
            # 首选池全部不被硬件支持：按安全降级链退一个，并如实记录。
            action = ""
            for candidate in FALLBACK_CHAIN:
                if self._can_express(candidate, supported_set, screen_set):
                    action = candidate
                    fallback_from = self.pool[0] if self.pool else "unknown"
                    break
            if not action:
                self._log("reward_gesture_skipped", stage_id=stage_id,
                          reason="unsupported", pool=list(self.pool))
                return None

        choice = RewardChoice(action_id=action,
                              bridge_action=BRIDGE_ACTIONS[action],
                              fallback_from=fallback_from,
                              reason=reason)
        self._counts[stage_id] = used + 1
        self._last_action = action
        if choice.fell_back:
            self._log("reward_gesture_fallback", stage_id=stage_id,
                      hand_action_id=choice.action_id,
                      fallback_from=choice.fallback_from,
                      bridge_action=choice.bridge_action,
                      reason=reason,
                      supported=sorted(supported_set) if supported_set else None)
        self._log("reward_gesture_selected", stage_id=stage_id,
                  hand_action_id=choice.action_id,
                  bridge_action=choice.bridge_action,
                  cue=choice.cue,
                  reason=reason,
                  source="bridge+screen" if supported_set is not None else "screen")
        return choice

    @staticmethod
    def _can_express(action: str, supported: Optional[set],
                     screen: Optional[set]) -> bool:
        if action not in BRIDGE_ACTIONS:
            return False
        if supported is not None and action not in supported:
            return False
        if screen is not None and action not in screen:
            return False
        return True

    # ------------------------------------------------------------ 状态
    def count(self, stage_id: str) -> int:
        return self._counts.get(stage_id, 0)

    def reset(self) -> None:
        self._counts.clear()
        self._last_action = None

    def reset_stage(self, stage_id: str) -> None:
        self._counts.pop(stage_id, None)

    @property
    def last_action(self) -> Optional[str]:
        return self._last_action

    @property
    def last_action_id(self) -> Optional[str]:
        return self._last_action

    def _log(self, event: str, **fields: Any) -> None:
        if self.events is not None:
            try:
                self.events.log(event, **fields)
            except Exception:
                pass


def reward_pool_from_config(cfg: dict) -> List[str]:
    """读配置里的奖励手势池；非法项丢弃，空池回退默认。"""
    raw: Sequence[Any] = (cfg or {}).get("pool") or []
    pool = [str(action) for action in raw if str(action) in BRIDGE_ACTIONS]
    return pool or list(DEFAULT_POOL)

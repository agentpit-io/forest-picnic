"""机械手白名单适配：游戏逻辑只允许语义动作 ID。

底层沿用已验证的 hand_worker/hand_client：
- 后台队列，绝不阻塞界面；
- 动作超时 2 秒、busy 短重试、休息打断重试；
- 桥接断开静默，游戏继续。

白名单（V2 专项 B 节）：
- H01 挥手、H02/H03/H04 指向左/中/右、H05 张开邀请、H06 收回休息、
  H07 小幅庆祝、H08 安全归位、H09/T01 击掌、H10 OK、H11 竖大拇指；
- T02 掌心安慰位，只在阶段五由儿童主动选择后进入。

这一层负责把语义动作 ID 映射成桥接动作名，并把动作 ID / 结果 / 错误写进
结构化日志。桥接上报 supported_actions 时原样暴露给奖励手势选择器；
未上报时返回 None（不假装支持，也不伪造动作）。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

ALLOWED_ACTION_IDS = (
    "H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08",
    "H09", "H10", "H11", "T01", "T02",
)
BRIDGE_ACTIONS = {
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

TOUCH_ACTIONS = {"H09": "high_five", "T01": "high_five", "T02": "comfort_touch"}

# 桥接动作名 → 语义 ID，用于把 supported_actions 归一化。
_BRIDGE_TO_ID = {value: key for key, value in BRIDGE_ACTIONS.items()
                 if value != "rest+stop"}


class Stage1Hand:
    def __init__(self, hand: Any, events=None, enabled: bool = True):
        self._hand = hand
        self.events = events
        self.enabled = bool(enabled)
        self.last_result: Optional[str] = None

    @property
    def available(self) -> bool:
        return bool(self.enabled and getattr(self._hand, "available", False))

    @property
    def supports_touch(self) -> bool:
        return bool(self.enabled
                    and getattr(self._hand, "supports_touch", False))

    @property
    def supported_actions(self) -> Optional[frozenset]:
        """桥接上报的支持动作（归一化为语义 ID）；未上报返回 None。"""
        raw: Optional[Iterable[str]] = getattr(
            self._hand, "supported_actions", None)
        if raw is None:
            return None
        out = set()
        for item in raw:
            text = str(item)
            if text in ALLOWED_ACTION_IDS:
                out.add(text)
            elif text in _BRIDGE_TO_ID:
                out.add(_BRIDGE_TO_ID[text])
        return frozenset(out)

    def perform(self, action_id: str, prompt_id: Optional[str] = None,
                reason: Optional[str] = None) -> bool:
        if action_id not in ALLOWED_ACTION_IDS:
            self._log("hand_rejected", hand_action_id=action_id,
                      prompt_id=prompt_id, reason="not_in_hand_whitelist")
            self.last_result = "rejected"
            return False
        if not self.enabled or self._hand is None:
            self._log("hand_unavailable", hand_action_id=action_id,
                      prompt_id=prompt_id, reason=reason or "disabled")
            self.last_result = "unavailable"
            return False

        if action_id == "H08":
            try:
                self._hand.stop_and_rest()
            except Exception as exc:
                self._log("hand_unavailable", hand_action_id=action_id,
                          prompt_id=prompt_id,
                          error=type(exc).__name__)
                self.last_result = "unavailable"
                return False
            self.last_result = "dispatched"
            self._log("hand_action", hand_action_id="H08",
                      bridge_action=BRIDGE_ACTIONS["H08"],
                      prompt_id=prompt_id, result="dispatched",
                      reason=reason)
            return True

        # 其余动作：下发即返回，结果由后台队列和触觉事件决定。
        bridge_action = BRIDGE_ACTIONS[action_id]
        try:
            ok = bool(self._hand.action(bridge_action))
        except Exception as exc:
            self._log("hand_unavailable", hand_action_id=action_id,
                      prompt_id=prompt_id, error=type(exc).__name__)
            self.last_result = "unavailable"
            return False
        self.last_result = "accepted" if ok else "unavailable"
        self._log("hand_action", hand_action_id=action_id,
                  bridge_action=bridge_action,
                  prompt_id=prompt_id,
                  result=self.last_result)
        return ok

    def safe_rest(self, prompt_id: Optional[str] = None,
                  reason: Optional[str] = None) -> bool:
        return self.perform("H08", prompt_id=prompt_id, reason=reason)

    def close(self) -> None:
        try:
            if self._hand is not None and hasattr(self._hand, "close"):
                self._hand.close()
        except Exception:
            pass

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            self.events.log(event, **fields)

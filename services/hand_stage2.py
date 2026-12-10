"""阶段二机械手白名单：H05 张掌、H08 归位、H09 击掌、H10 OK、H11 碰拳，
以及阶段二补强的 H02/H04 指向（放到道具所在桌面区域）。

- H05 `open_palm`：孩子选择「帮助」时张开手掌，配合屏幕简化图卡；
- H08 `stop` + `rest`：休息、停止、异常（关窗/崩溃恢复）时安全归位；
- H09 `high_five`：成功放入第二件道具后的击掌邀请（张掌等待轻触）；
- H10 `ok_sign`：成功节点的奖励手势之一（非接触）；
- H11 `fist_bump`：孩子选「先不放」时的碰拳邀请（先握软拳再等待轻碰）；
- H02/H04 `point_left/point_right`：选择后指向道具所在桌面区域。

底层沿用 hand_worker/hand_client：后台队列、断连静默、不阻塞界面。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

ALLOWED_ACTION_IDS = ("H02", "H03", "H04", "H05", "H07", "H08", "H09",
                      "H10", "H11", "T01")
BRIDGE_ACTIONS = {
    "H02": "point_left",
    "H03": "point_center",
    "H04": "point_right",
    "H05": "open_palm",
    "H07": "celebrate",
    "H08": "rest+stop",
    "H09": "high_five",
    "H10": "ok_sign",
    "H11": "fist_bump",
    "T01": "high_five",
}
TOUCH_ACTIONS = {"H09": "high_five", "T01": "high_five", "H11": "fist_bump"}
_BRIDGE_TO_ID = {value: key for key, value in BRIDGE_ACTIONS.items()
                 if value != "rest+stop"}


class Stage2Hand:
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
                      prompt_id=prompt_id, reason="not_in_stage2_whitelist")
            self.last_result = "rejected"
            return False
        if not self.enabled or self._hand is None:
            self._log("hand_unavailable", hand_action_id=action_id,
                      prompt_id=prompt_id, reason=reason or "disabled")
            self.last_result = "unavailable"
            return False

        if action_id == "H08":
            # 即使底层暂时显示未连接，也把 stop 入队（后台会自动重连）。
            try:
                self._hand.stop_and_rest()
            except Exception as exc:
                self._log("hand_unavailable", hand_action_id=action_id,
                          prompt_id=prompt_id, error=type(exc).__name__)
                self.last_result = "unavailable"
                return False
            if not self.available:
                self._log("hand_unavailable", hand_action_id=action_id,
                          prompt_id=prompt_id, reason="not_connected")
                self.last_result = "unavailable"
                return False
            self.last_result = "dispatched"
            self._log("hand_action", hand_action_id="H08",
                      bridge_action=BRIDGE_ACTIONS["H08"],
                      prompt_id=prompt_id, result="dispatched", reason=reason)
            return True

        # 不因“尚未连上”而丢弃动作：HandProxy 会把动作放进后台队列，
        # worker 连上桥接后自动补发；NullHand 的 action() 会返回 False。
        bridge_action = BRIDGE_ACTIONS[action_id]
        try:
            ok = bool(self._hand.action(bridge_action))
        except Exception as exc:
            self._log("hand_unavailable", hand_action_id=action_id,
                      prompt_id=prompt_id, error=type(exc).__name__)
            self.last_result = "unavailable"
            return False
        if not ok:
            self.last_result = "unavailable"
            self._log("hand_unavailable", hand_action_id=action_id,
                      prompt_id=prompt_id, reason="dispatch_failed")
            return False
        self.last_result = "accepted"
        self._log("hand_action", hand_action_id=action_id,
                  bridge_action=bridge_action,
                  prompt_id=prompt_id, result=self.last_result)
        return True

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

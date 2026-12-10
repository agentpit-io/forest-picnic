"""摄像头安全区占位（阶段一默认关闭）。

阶段一不识别道具、不做人脸/情绪/注视。这里只保留一个可选开关：
如果成人显式开启，并且外部提供一个“手是否靠近机械手安全区”的判断，
则在判断为真时先暂停机械手动作。没有摄像头/没有判断函数时恒为安全，
不影响任何验收路径。
"""
from __future__ import annotations

from typing import Callable, Optional


class SafetyWatcher:
    def __init__(self, config: Optional[dict] = None, events=None,
                 zone_check: Optional[Callable[[], bool]] = None):
        cfg = config or {}
        self.cfg = cfg
        self.events = events
        self.enabled = bool(cfg.get("enabled", False))
        self._zone_check = zone_check
        self.paused = False
        self.available = bool(self.enabled and zone_check is not None)
        if self.enabled and zone_check is None:
            self._log("safety_unavailable", reason="no_camera_zone_check")

    def is_hand_safe(self) -> bool:
        if not self.enabled or self._zone_check is None:
            return True
        try:
            occupied = bool(self._zone_check())
        except Exception:
            self._log("safety_unavailable", reason="zone_check_error")
            return True
        if occupied and not self.paused:
            self.paused = True
            self._log("safety_pause", reason="hand_near_safe_zone")
        elif not occupied and self.paused:
            self.paused = False
            self._log("safety_resume")
        return not occupied

    def close(self) -> None:
        pass

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            self.events.log(event, **fields)

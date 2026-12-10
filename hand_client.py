"""灵巧手客户端：WebSocket 连接 HeartMuse 手部桥接服务。

- 手部完全可选：连不上时静默跳过，游戏继续；
- 只发送白名单动作（greet / wave / open_palm / rest / high_five /
  ok_sign / fist_bump / stop）；
- 不在游戏代码里直接操作 CAN 或关节。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Optional

try:
    from websockets.sync.client import connect as ws_connect
except Exception:  # websockets 未安装时退化为 NullHand
    ws_connect = None

ALLOWED_ACTIONS = {"greet", "wave", "open_palm", "rest", "high_five",
                   "ok_sign", "fist_bump", "celebrate", "thumbs_up",
                   "point_left", "point_center", "point_right", "retract",
                   "comfort_touch"}


class BaseHand:
    available = False
    supports_touch = False

    def action(self, name: str, **_kwargs) -> bool:
        return False

    def stop_and_rest(self) -> None:
        pass

    def close(self) -> None:
        pass


class NullHand(BaseHand):
    """没有手部服务时的空实现。"""


class MockHand(BaseHand):
    """测试/演示用：记录动作，不连接硬件。"""

    available = True

    def __init__(self, logger=None):
        self.logger = logger
        self.actions = []

    def action(self, name: str, **_kwargs) -> bool:
        if name not in ALLOWED_ACTIONS:
            return False
        self.actions.append(name)
        if self.logger:
            self.logger.log("hand_action", action=name, source="mock")
        return True

    def stop_and_rest(self) -> None:
        self.actions.append("stop")
        if self.logger:
            self.logger.log("hand_stop", source="mock")


class HandClient(BaseHand):
    supports_touch = True

    def __init__(self, url: str, timeout_s: float = 1.5, logger=None):
        self.url = url
        self.timeout_s = timeout_s
        self.logger = logger
        self.available = False
        self._socket = None
        self._lock = threading.Lock()
        self._request_id = 0
        self.last_action_error: Optional[str] = None

    def connect(self) -> bool:
        if ws_connect is None:
            return False
        try:
            # 直接拿连接对象（不走 with），否则关闭时机由本类控制
            self._socket = ws_connect(self.url, open_timeout=self.timeout_s,
                                      close_timeout=0.5, legacy=True)
            self.available = True
            self._log("hand_connected", url=self.url)
            return True
        except Exception as exc:
            self.available = False
            self._log("hand_unavailable", error=type(exc).__name__)
            return False

    def action(self, name: str, wait_done: bool = False,
               timeout_s: Optional[float] = None,
               speed: Optional[int] = None,
               torque: Optional[int] = None) -> bool:
        if name not in ALLOWED_ACTIONS:
            return False
        timeout = self.timeout_s if timeout_s is None else float(timeout_s)
        with self._lock:
            if not self.available and not self.connect():
                return False
            self._request_id += 1
            request_id = f"r{self._request_id}"
            self.last_action_error = None
            payload = {"cmd": "action", "name": name, "request_id": request_id}
            # 检测时要能看见手动：桥接默认档位很轻（20/10），挥手几乎不动。
            if speed is not None:
                payload["speed"] = int(speed)
            if torque is not None:
                payload["torque"] = int(torque)
            try:
                self._socket.send(json.dumps(payload))
                deadline = time.monotonic() + timeout
                got_ack = False
                while time.monotonic() < deadline:
                    message = self._socket.recv(timeout=max(0.05, deadline - time.monotonic()))
                    data = json.loads(message)
                    # 上一条动作的迟到 done 必须忽略，否则会把旧结果算到新动作上
                    rid = data.get("request_id")
                    if rid is not None and rid != request_id:
                        continue
                    kind = data.get("type")
                    if kind == "ack":
                        got_ack = True
                        accepted = bool(data.get("accepted", True))
                        self._log("hand_action", action=name, ack="ack", accepted=accepted)
                        if not accepted:
                            self.last_action_error = str(data.get("error") or "rejected")
                            return False
                        if not wait_done:
                            return True
                    elif kind == "done":
                        ok = bool(data.get("ok", False))
                        self.last_action_error = str(data.get("error") or "") or None
                        self._log("hand_action", action=name, ack="done", ok=ok,
                                  duration_ms=data.get("duration_ms"), error=data.get("error"))
                        return ok
                    elif kind == "state":
                        continue
                # 超时：动作可能已经开始，但没等到 done
                self.last_action_error = "timeout"
                self._log("hand_action_timeout", action=name, got_ack=got_ack)
                return got_ack and not wait_done
            except Exception as exc:
                # recv 超时不是断连：桥接可能只是忙/慢。记一次 hand_action_timeout，
                # 保持连接，让后续「休息/停止」仍能下发。
                if isinstance(exc, TimeoutError) or type(exc).__name__.lower() in (
                        "timeout", "timeouterror"):
                    self.last_action_error = "timeout"
                    self._log("hand_action_timeout", action=name, got_ack=got_ack)
                    return False
                self.available = False
                self.last_action_error = type(exc).__name__
                self._log("hand_action_failed", action=name, error=type(exc).__name__)
                self._close_socket()
                return False

    def ping(self) -> dict:
        with self._lock:
            if not self.available and not self.connect():
                return {"type": "health", "data_healthy": False, "error": "not_connected"}
            try:
                self._socket.send(json.dumps({"cmd": "ping"}))
                # 桥接会异步推送 state 消息（动作开始/结束），必须按 type 过滤，
                # 否则会把残留的 state 当成 health 回复。
                deadline = time.monotonic() + self.timeout_s
                while time.monotonic() < deadline:
                    message = self._socket.recv(timeout=max(0.05, deadline - time.monotonic()))
                    data = json.loads(message)
                    if data.get("type") == "health":
                        return data
                return {"type": "health", "data_healthy": False, "error": "ping_timeout"}
            except Exception as exc:
                self.available = False
                self._close_socket()
                return {"type": "health", "data_healthy": False, "error": type(exc).__name__}

    def recv_message(self, timeout_s: float = 0.1) -> Optional[dict]:
        """读一条桥接主动推送的消息（touch/state/done）；超时返回 None。"""
        with self._lock:
            if not self.available and not self.connect():
                return None
            try:
                raw = self._socket.recv(timeout=timeout_s)
            except Exception as exc:
                if isinstance(exc, TimeoutError) or type(exc).__name__.lower() in (
                        "timeout", "timeouterror"):
                    return None
                self.available = False
                self._close_socket()
                return None
            try:
                return json.loads(raw)
            except Exception:
                return None

    def stop_and_rest(self) -> None:
        with self._lock:
            if not self.available:
                return
            try:
                self._socket.send(json.dumps({"cmd": "stop"}))
                self._log("hand_stop", source="bridge")
            except Exception:
                self.available = False
                self._close_socket()

    def close(self) -> None:
        with self._lock:
            self._close_socket()

    def _close_socket(self) -> None:
        try:
            if self._socket is not None:
                self._socket.close()
        except Exception:
            pass
        self._socket = None
        self.available = False

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(event, **fields)

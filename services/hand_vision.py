"""本地 MediaPipe 手部关键点服务客户端（游戏进程内调用）。

服务端是 `services/hand_landmarker/server.py`（独立 .venv，默认
ws://127.0.0.1:8766/hand）；本模块只用游戏主环境已有的 websockets，
不导入 mediapipe，也不影响主 .venv 的 numpy/opencv 版本。

失败方式与项目其它服务一致：连不上、超时、返回异常都静默返回 None，
游戏照常走图卡/机械手，不因摄像头或手部服务阻塞。
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Optional

try:
    from websockets.sync.client import connect as ws_connect
except Exception:  # websockets 未安装时退化为不可用
    ws_connect = None

DEFAULT_URL = "ws://127.0.0.1:8766/hand"
MAX_FRAME_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class HandObservation:
    handedness: str
    score: float
    gesture: str
    gesture_confidence: float
    open_palm: bool
    fist: bool
    palm_center: tuple[float, float]
    palm_size: float
    landmarks: tuple[tuple[float, float, float], ...] = ()

    @classmethod
    def from_payload(cls, hand: dict) -> "HandObservation":
        center = hand.get("palm_center") or [0.0, 0.0]
        return cls(
            handedness=str(hand.get("handedness") or "Unknown"),
            score=float(hand.get("score") or 0.0),
            gesture=str(hand.get("gesture") or "unknown"),
            gesture_confidence=float(hand.get("gesture_confidence") or 0.0),
            open_palm=bool(hand.get("open_palm")),
            fist=bool(hand.get("fist")),
            palm_center=(float(center[0]), float(center[1])),
            palm_size=float(hand.get("palm_size") or 0.0),
            landmarks=tuple(tuple(float(v) for v in point)
                            for point in (hand.get("landmarks") or [])
                            if len(point) >= 2),
        )


class HandVisionClient:
    def __init__(self, url: str = DEFAULT_URL, timeout_s: float = 1.0,
                 logger=None):
        self.url = url
        self.timeout_s = float(timeout_s)
        self.logger = logger
        self.available = False
        self.last_error: Optional[str] = None
        self._socket = None
        self._lock = threading.RLock()

    # ---- 连接 -------------------------------------------------------------

    def connect(self) -> bool:
        if ws_connect is None:
            self.last_error = "websockets_not_installed"
            return False
        try:
            self._socket = ws_connect(
                self.url, open_timeout=self.timeout_s,
                close_timeout=0.5, max_size=MAX_FRAME_BYTES)
            self.available = True
            self.last_error = None
            self._log("hand_vision_connected", url=self.url)
            return True
        except Exception as exc:
            self.available = False
            self.last_error = type(exc).__name__
            self._log("hand_vision_unavailable", error=self.last_error)
            return False

    def ping(self) -> Optional[dict]:
        with self._lock:
            if not self.available and not self.connect():
                return None
            try:
                self._socket.send(json.dumps({"type": "ping"}))
                message = self._recv_until({"pong"}, self.timeout_s)
                return message
            except Exception as exc:
                self.last_error = type(exc).__name__
                self._close_socket()
                return None

    # ---- 请求/响应：传一帧 PNG/JPEG，取回 21 点 ---------------------------

    def detect_png(self, png: bytes,
                   timeout_s: Optional[float] = None) -> Optional[list[HandObservation]]:
        """发送一帧编码图像，返回手部列表；失败/超时返回 None。"""
        if not png:
            return None
        timeout = self.timeout_s if timeout_s is None else float(timeout_s)
        with self._lock:
            if not self.available and not self.connect():
                return None
            try:
                self._socket.send(png)
                payload = self._recv_until({"hands"}, timeout)
                if payload is None:
                    return None
                hands = [HandObservation.from_payload(hand)
                         for hand in payload.get("hands", [])]
                self._log("hand_vision_result", hands=len(hands),
                          gestures=[hand.gesture for hand in hands])
                return hands
            except TimeoutError:
                self.last_error = "timeout"
                self._log("hand_vision_timeout")
                return None
            except Exception as exc:
                self.last_error = type(exc).__name__
                self._close_socket()
                self._log("hand_vision_failed", error=self.last_error)
                return None

    # ---- 摄像头推送模式：服务主动推，客户端逐条读 -------------------------

    def recv_hands(self, timeout_s: float = 0.5) -> Optional[list[HandObservation]]:
        with self._lock:
            if not self.available and not self.connect():
                return None
            try:
                payload = self._recv_until({"hands"}, timeout_s)
            except TimeoutError:
                return None
            except Exception:
                self._close_socket()
                return None
            if payload is None:
                return None
            return [HandObservation.from_payload(hand)
                    for hand in payload.get("hands", [])]

    # ---- 内部 -------------------------------------------------------------

    def _recv_until(self, kinds: set, timeout_s: float) -> Optional[dict]:
        """读消息直到 type 命中 kinds；hello/pong 等无关消息跳过。"""
        deadline = time.monotonic() + max(0.01, float(timeout_s))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("hand vision timeout")
            raw = self._socket.recv(timeout=remaining)
            try:
                data = json.loads(raw)
            except Exception:
                continue
            kind = data.get("type")
            if kind in kinds:
                return data
            if kind == "error":
                self.last_error = str(data.get("error") or "server_error")
                return None
            # hello / subscribed / 其它推送：继续等目标消息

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
            try:
                self.logger.log(event, **fields)
            except Exception:
                pass

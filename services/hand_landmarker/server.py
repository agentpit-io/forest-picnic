"""本地手部关键点 WebSocket 服务（ws://127.0.0.1:8766/hand）。

两种用法：
1) 请求/响应（默认）：游戏自己取帧，把 PNG/JPEG 字节发过来，服务回 21 点结果。
2) 服务自开摄像头（--camera 0）：服务主动把每帧结果推给所有连接，客户端不用取帧。

协议（文本均为 JSON）：
  → {"type":"ping"}                                   ← {"type":"pong", ...}
  → <二进制 PNG/JPEG>                                  ← {"type":"hands", ...}
  → {"type":"detect","image_base64":"...","format":"png"}  ← {"type":"hands", ...}
  连接建立时服务先发一条 {"type":"hello", ...}。

只绑定 127.0.0.1，不监听公网；不保存任何画面。
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import threading
import time
from typing import Optional

import cv2
from websockets.sync.server import serve

from core import HandLandmarkerDetector, open_camera

LOG = logging.getLogger("hand_landmarker")

MAX_FRAME_BYTES = 8 * 1024 * 1024


class Hub:
    """管理连接并串行化每个连接的发送（摄像头线程和请求线程都可能发）。"""

    def __init__(self) -> None:
        self._clients: dict = {}
        self._lock = threading.Lock()

    def add(self, ws) -> None:
        with self._lock:
            self._clients[ws] = threading.Lock()

    def remove(self, ws) -> None:
        with self._lock:
            self._clients.pop(ws, None)

    def send_to(self, ws, payload: dict) -> bool:
        with self._lock:
            send_lock = self._clients.get(ws)
        if send_lock is None:
            return False
        try:
            text = json.dumps(payload, ensure_ascii=False)
            with send_lock:
                ws.send(text)
            return True
        except Exception:
            self.remove(ws)
            return False

    def broadcast(self, payload: dict) -> int:
        with self._lock:
            clients = list(self._clients)
        return sum(1 for ws in clients if self.send_to(ws, payload))


class App:
    def __init__(self, detector: HandLandmarkerDetector, hub: Hub):
        self.detector = detector
        self.hub = hub
        # MediaPipe 检测器不是线程安全的：摄像头线程和请求线程共用一把锁。
        self._detect_lock = threading.Lock()

    def detect(self, frame, timestamp_ms: Optional[int] = None) -> dict:
        with self._detect_lock:
            return self.detector.detect(frame, timestamp_ms=timestamp_ms)

    def detect_bytes(self, data: bytes) -> dict:
        with self._detect_lock:
            return self.detector.detect_bytes(data)

    def handler(self, ws) -> None:
        self.hub.add(ws)
        self.hub.send_to(ws, self.detector.info())
        try:
            for message in ws:
                try:
                    if isinstance(message, (bytes, bytearray)):
                        self.hub.send_to(ws, self.detect_bytes(bytes(message)))
                    else:
                        self.hub.send_to(ws, self._handle_text(str(message)))
                except Exception as exc:
                    LOG.warning("处理消息失败：%s: %s", type(exc).__name__, exc)
                    self.hub.send_to(ws, {
                        "type": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    })
        except Exception:
            pass
        finally:
            self.hub.remove(ws)

    def _handle_text(self, message: str) -> dict:
        try:
            data = json.loads(message)
        except json.JSONDecodeError as exc:
            raise ValueError(f"无法解析 JSON：{exc}") from exc
        kind = str(data.get("type") or "").lower()
        if kind == "ping":
            # info() 里自带 type="hello"，必须放在前面，避免把 pong 覆盖掉。
            return {**self.detector.info(), "type": "pong",
                    "ts": round(time.time(), 3)}
        if kind in ("detect", "frame"):
            raw = data.get("image_base64") or data.get("image") or ""
            if not raw:
                raise ValueError("缺少 image_base64")
            return self.detect_bytes(base64.b64decode(raw))
        if kind == "subscribe":
            # 摄像头推送模式下订阅即已生效（所有连接都会收到），这里只回执。
            return {"type": "subscribed"}
        raise ValueError(f"未知消息类型：{kind or '(空)'}")


def camera_loop(app: App, hub: Hub, index: int, fps: float,
                mirror: bool, stop: threading.Event) -> None:
    try:
        cap = open_camera(index)
    except Exception as exc:
        LOG.error("摄像头 %s 打开失败：%s；服务继续以请求/响应模式运行", index, exc)
        return
    interval = 1.0 / max(1.0, float(fps))
    LOG.info("摄像头 %s 已打开，按 %.0f fps 推送（mirror=%s）", index, fps, mirror)
    try:
        while not stop.is_set():
            started = time.monotonic()
            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.2)
                continue
            if mirror:
                frame = cv2.flip(frame, 1)
            try:
                payload = app.detect(frame, int(time.monotonic() * 1000))
            except Exception as exc:
                LOG.warning("摄像头帧检测失败：%s", exc)
                time.sleep(0.2)
                continue
            hub.broadcast(payload)
            remaining = interval - (time.monotonic() - started)
            if remaining > 0:
                stop.wait(remaining)
    finally:
        cap.release()
        LOG.info("摄像头已释放")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MediaPipe 手部关键点本地服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--model", default=None, help="hand_landmarker.task 路径")
    parser.add_argument("--num-hands", type=int, default=2)
    parser.add_argument("--mode", choices=("image", "video"), default="image",
                        help="image：每帧独立；video：带时序跟踪（需递增时间戳）")
    parser.add_argument("--camera", type=int, default=-1,
                        help=">=0 时服务自开摄像头并主动推送；默认 -1 关闭")
    parser.add_argument("--fps", type=float, default=15.0)
    parser.add_argument("--mirror", dest="mirror", action="store_true", default=True,
                        help="摄像头模式镜像画面（自拍视角，默认开）")
    parser.add_argument("--no-mirror", dest="mirror", action="store_false")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s")

    detector = HandLandmarkerDetector(
        model_path=args.model, num_hands=args.num_hands,
        running_mode=args.mode, include_world=False)
    hub = Hub()
    app = App(detector, hub)
    stop = threading.Event()
    thread = None

    if args.camera >= 0:
        thread = threading.Thread(
            target=camera_loop,
            args=(app, hub, args.camera, args.fps, args.mirror, stop),
            daemon=True, name="camera-push")
        thread.start()

    LOG.info("监听 ws://%s:%d/hand（mode=%s, camera=%s）",
             args.host, args.port, args.mode,
             args.camera if args.camera >= 0 else "off")
    try:
        with serve(app.handler, args.host, args.port,
                   max_size=MAX_FRAME_BYTES, ping_interval=20) as server:
            server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("收到 Ctrl+C，退出")
    finally:
        stop.set()
        if thread is not None:
            thread.join(timeout=2.0)
        detector.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

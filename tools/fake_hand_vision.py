"""假手部关键点 WebSocket 服务：没有摄像头/MediaPipe 也能自动验收。

协议与 `services/hand_landmarker/server.py` 一致：
- 连接先收到 `{"type":"hello",...}`；
- `{"type":"ping"}` → `{"type":"pong",...}`；
- 二进制帧（PNG/JPEG）或 `{"type":"detect","image_base64":...}` → `{"type":"hands",...}`。

脚本格式（JSON）：

    {"name": "stage2_place", "mode": "per-frame",
     "frames": [{"repeat": 2, "hands": []},
                {"repeat": 3, "hands": [{...}]}]}

`per-frame`：每收到一帧请求前进一帧，`repeat` 控制该步重复几次；
`timeline`：按每步 `duration_ms` 随时间切换，适合手工演示。

用法：
    .venv/bin/python tools/fake_hand_vision.py --port 0 --script ...
    .venv/bin/python tools/fake_hand_vision.py --port 8766 --script ... --mode timeline --loop
"""
from __future__ import annotations

import argparse
import base64
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from websockets.sync.server import serve
except Exception as exc:  # pragma: no cover - 主环境已装 websockets
    serve = None
    _IMPORT_ERROR = exc


DEFAULT_FRAME_MS = 500


def load_script(source: Any) -> dict:
    """接受 dict、JSON 字符串或文件路径，返回脚本 dict。"""
    if isinstance(source, dict):
        return source
    if isinstance(source, (str, Path)) and Path(str(source)).exists():
        return json.loads(Path(str(source)).read_text(encoding="utf-8"))
    if isinstance(source, str):
        return json.loads(source)
    return {"frames": [{"hands": []}]}


class FakeHandVisionServer:
    def __init__(self, script: Optional[dict] = None,
                 mode: str = "per-frame", latency_ms: int = 0,
                 no_response: bool = False, error: bool = False,
                 loop: bool = False, hold_last: bool = True):
        self.script = load_script(script) if script is not None else {
            "frames": [{"hands": []}]}
        self.mode = mode if mode in ("per-frame", "timeline") else "per-frame"
        self.latency_ms = max(0, int(latency_ms))
        self.no_response = bool(no_response)
        self.error = bool(error)
        self.loop = bool(loop)
        self.hold_last = bool(hold_last)
        self.steps = self._expand(self.script.get("frames") or [])
        self._index = 0
        self._started_at = time.monotonic()
        self._frames_received = 0
        self._lock = threading.Lock()
        self.server = None
        self.thread = None
        self.port: Optional[int] = None
        self._clients: List[Any] = []

    # ------------------------------------------------------------ 脚本
    @staticmethod
    def _expand(frames: List[dict]) -> List[dict]:
        steps: List[dict] = []
        for frame in frames:
            repeat = max(1, int(frame.get("repeat", 1)))
            hands = list(frame.get("hands") or [])
            duration = int(frame.get("duration_ms", DEFAULT_FRAME_MS))
            for _ in range(repeat):
                steps.append({"hands": hands, "duration_ms": duration})
        return steps or [{"hands": [], "duration_ms": DEFAULT_FRAME_MS}]

    def _current_step(self) -> dict:
        if self.mode == "timeline":
            elapsed_ms = (time.monotonic() - self._started_at) * 1000.0
            cursor = 0.0
            for step in self.steps:
                cursor += max(1, int(step.get("duration_ms", DEFAULT_FRAME_MS)))
                if elapsed_ms < cursor:
                    return step
            if self.loop:
                self._started_at = time.monotonic()
                return self.steps[0]
            return self.steps[-1]
        index = min(self._index, len(self.steps) - 1)
        return self.steps[index]

    def _advance(self) -> None:
        if self.mode != "per-frame":
            return
        if self._index < len(self.steps) - 1:
            self._index += 1
        elif self.loop:
            self._index = 0
        elif not self.hold_last:
            self._index = len(self.steps) - 1

    # ------------------------------------------------------------ 查询
    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/hand"

    @property
    def frames_received(self) -> int:
        with self._lock:
            return self._frames_received

    def current_hands(self) -> List[dict]:
        with self._lock:
            return list(self._current_step().get("hands") or [])

    def advance(self) -> None:
        with self._lock:
            self._advance()

    # ------------------------------------------------------------ WebSocket
    def _hello(self) -> dict:
        return {"type": "hello", "service": "fake_hand_vision",
                "protocol": 1, "mode": self.mode,
                "steps": len(self.steps)}

    def _hands_payload(self) -> dict:
        with self._lock:
            self._frames_received += 1
            step = self._current_step()
            hands = list(step.get("hands") or [])
            self._advance()
        return {"type": "hands", "hands": hands,
                "hands_count": len(hands),
                "ts": round(time.time(), 3)}

    def _handler(self, ws) -> None:
        with self._lock:
            self._clients.append(ws)
        try:
            ws.send(json.dumps(self._hello(), ensure_ascii=False))
            for message in ws:
                if isinstance(message, (bytes, bytearray)):
                    self._respond(ws, self._frame_payload())
                    continue
                try:
                    data = json.loads(str(message))
                except json.JSONDecodeError:
                    continue
                kind = str(data.get("type") or "").lower()
                if kind == "ping":
                    ws.send(json.dumps({**self._hello(), "type": "pong",
                                        "ts": round(time.time(), 3)},
                                       ensure_ascii=False))
                elif kind in ("detect", "frame"):
                    self._respond(ws, self._frame_payload())
                elif kind == "subscribe":
                    ws.send(json.dumps({"type": "subscribed"}))
                else:
                    ws.send(json.dumps({"type": "error",
                                        "error": f"unknown:{kind}"}))
        except Exception:
            pass
        finally:
            with self._lock:
                if ws in self._clients:
                    self._clients.remove(ws)

    def _frame_payload(self) -> dict:
        # 即使 --no-response 也要计数/推进，便于验收断言“服务确实收到帧”。
        payload = self._hands_payload()
        return payload

    def _respond(self, ws, payload: dict) -> None:
        if self.no_response:
            return
        if self.latency_ms:
            time.sleep(self.latency_ms / 1000.0)
        if self.error:
            ws.send(json.dumps({"type": "error", "error": "fake_error"}))
            return
        ws.send(json.dumps(payload, ensure_ascii=False))

    # ------------------------------------------------------------ 上下文
    def __enter__(self) -> "FakeHandVisionServer":
        if serve is None:  # pragma: no cover
            raise RuntimeError(f"websockets 不可用：{_IMPORT_ERROR}")
        self.server = serve(self._handler, "127.0.0.1", 0, compression=None)
        self.port = self.server.socket.getsockname()[1]
        self._started_at = time.monotonic()
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True, name="fake-hand-vision")
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        if self.server is not None:
            try:
                self.server.shutdown()
            except Exception:
                pass
        if self.thread is not None:
            self.thread.join(timeout=2)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="假手部关键点服务（验收用）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--script", default="", help="脚本 JSON 文件")
    parser.add_argument("--mode", choices=("per-frame", "timeline"),
                        default="per-frame")
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--hold-last", action="store_true", default=True)
    parser.add_argument("--no-hold-last", dest="hold_last",
                        action="store_false")
    parser.add_argument("--no-response", action="store_true",
                        help="不回帧结果，模拟超时")
    parser.add_argument("--error", action="store_true",
                        help="回 error，模拟服务异常")
    parser.add_argument("--latency-ms", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=0,
                        help="0=一直运行；>0 到时自动退出")
    parser.add_argument("--json", action="store_true",
                        help="退出时打印收到帧数/当前手数")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    script = load_script(args.script) if args.script else {"frames": [{"hands": []}]}
    fake = FakeHandVisionServer(
        script, mode=args.mode, latency_ms=args.latency_ms,
        no_response=args.no_response, error=args.error,
        loop=args.loop, hold_last=args.hold_last)
    if serve is None:  # pragma: no cover
        print(f"FAKE_HAND_VISION_ERROR websockets 不可用：{_IMPORT_ERROR}")
        return 2
    fake.server = serve(fake._handler, args.host, args.port, compression=None)
    fake.port = fake.server.socket.getsockname()[1]
    fake._started_at = time.monotonic()
    print(f"FAKE_HAND_VISION ws://{args.host}:{fake.port}/hand", flush=True)
    if args.seconds > 0:
        timer = threading.Timer(args.seconds, fake.server.shutdown)
        timer.daemon = True
        timer.start()
    try:
        fake.server.serve_forever()
    except KeyboardInterrupt:
        pass
    summary = {"frames_received": fake.frames_received,
               "hands": len(fake.current_hands()),
               "steps": len(fake.steps)}
    if args.json:
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    else:
        print(f"FAKE_HAND_VISION_DONE frames={summary['frames_received']}",
              flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

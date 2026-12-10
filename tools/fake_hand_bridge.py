"""本地假手部桥接：开发和验收用，不连接真实机械手。

协议与 HeartMuse 桥接保持一致的最小集合：
- {"cmd":"action","name":"wave|rest","request_id":"r1"} -> ack + done
- {"cmd":"stop"} -> ack
- {"cmd":"ping"} -> health

用法：
    .venv/bin/python tools/fake_hand_bridge.py --port 8765
    .venv/bin/python tools/fake_hand_bridge.py --port 0 --busy-once-wave
    .venv/bin/python tools/fake_hand_bridge.py --port 0 --silent-wave
"""
from __future__ import annotations

import argparse
import json
import threading
import time

from websockets.sync.server import serve


class FakeHandBridge:
    def __init__(self, busy_once_wave: bool = False, silent_actions: bool = False,
                 touch_delay: float = 0.6, touch_timeout: float = 1.0,
                 no_touch: bool = False):
        self.busy_once_wave = busy_once_wave
        self.silent_actions = silent_actions
        self.touch_delay = float(touch_delay)
        self.touch_timeout = float(touch_timeout)
        self.no_touch = bool(no_touch)
        self.busy_sent = False
        self.messages = []
        self.touch_sent = 0
        self.stop_at = None
        self.server = None
        self.thread = None
        self.port = None

    def _handler(self, ws):
        for raw in ws:
            data = json.loads(raw)
            self.messages.append((time.monotonic(), data))
            cmd = data.get("cmd")
            request_id = data.get("request_id")
            if cmd == "action":
                if data.get("name") in ("high_five", "fist_bump", "comfort_touch"):
                    name = data.get("name")
                    ws.send(json.dumps({"type": "ack", "request_id": request_id}))
                    ws.send(json.dumps({"type": "state", "busy": True,
                                        "action": name}))
                    ws.send(json.dumps({"type": "state", "phase": "waiting_touch",
                                        "action": name}))
                    threading.Thread(target=self._touch_action,
                                     args=(ws, request_id, name),
                                     daemon=True).start()
                    continue
                if self.silent_actions and data.get("name") == "wave":
                    # 故意对 wave 不回 ack/done：验证 2 秒超时后静默降级。
                    continue
                if (self.busy_once_wave and data.get("name") == "wave"
                        and not self.busy_sent):
                    self.busy_sent = True
                    ws.send(json.dumps({"type": "done", "request_id": request_id,
                                        "ok": False, "error": "busy"}))
                else:
                    ws.send(json.dumps({"type": "ack", "request_id": request_id}))
                    ws.send(json.dumps({"type": "done", "request_id": request_id,
                                        "ok": True, "duration_ms": 10}))
            elif cmd == "stop":
                self.stop_at = time.monotonic()
                ws.send(json.dumps({"type": "ack", "cmd": "stop"}))
            elif cmd == "ping":
                ws.send(json.dumps({"type": "health", "data_healthy": True}))

    def _touch_action(self, ws, request_id, name):
        """模拟击掌/碰拳：默认 0.6 秒后回传触觉；--no-touch 时超时不接触。"""
        if self.no_touch:
            time.sleep(self.touch_timeout)
            ws.send(json.dumps({"type": "done", "request_id": request_id,
                                "ok": True, "touched": False,
                                "duration_ms": int(self.touch_timeout * 1000)}))
            ws.send(json.dumps({"type": "state", "busy": False,
                                "action": name}))
            return
        time.sleep(self.touch_delay)
        self.touch_sent += 1
        ws.send(json.dumps({"type": "touch", "event": name,
                            "action": name, "fingers": 3, "peak": 128,
                            "duration_ms": int(self.touch_delay * 1000)}))
        time.sleep(0.3)
        ws.send(json.dumps({"type": "done", "request_id": request_id,
                            "ok": True, "touched": True,
                            "duration_ms": int((self.touch_delay + 0.3) * 1000)}))
        ws.send(json.dumps({"type": "state", "busy": False,
                            "action": name}))

    def __enter__(self):
        self.server = serve(self._handler, "127.0.0.1", 0, compression=None)
        self.port = self.server.socket.getsockname()[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.thread.join(timeout=2)

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/hand"

    def actions(self, name=None):
        out = [data for _, data in self.messages if data.get("cmd") == "action"]
        if name is not None:
            out = [data for data in out if data.get("name") == name]
        return out

    def saw_stop(self) -> bool:
        return any(data.get("cmd") == "stop" for _, data in self.messages)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--busy-once-wave", action="store_true")
    parser.add_argument("--silent-wave", action="store_true",
                        help="wave 不回 ack/done，用于验证 2 秒超时")
    parser.add_argument("--touch-delay", type=float, default=0.6,
                        help="击掌后多少秒回传触觉")
    parser.add_argument("--touch-timeout", type=float, default=1.0,
                        help="--no-touch 时的超时秒数")
    parser.add_argument("--no-touch", action="store_true",
                        help="击掌不接触，用于验证 10 秒回退")
    parser.add_argument("--seconds", type=float, default=0,
                        help="0=一直运行；>0 到时间自动退出")
    args = parser.parse_args()

    bridge = FakeHandBridge(busy_once_wave=args.busy_once_wave,
                            silent_actions=args.silent_wave,
                            touch_delay=args.touch_delay,
                            touch_timeout=args.touch_timeout,
                            no_touch=args.no_touch)
    server = serve(bridge._handler, args.host, args.port, compression=None)
    bridge.server = server
    bridge.port = server.socket.getsockname()[1]
    print(f"FAKE_HAND_BRIDGE ws://{args.host}:{bridge.port}/hand", flush=True)
    if args.seconds > 0:
        timer = threading.Timer(args.seconds, server.shutdown)
        timer.daemon = True
        timer.start()
    server.serve_forever()
    print(f"FAKE_HAND_BRIDGE_DONE messages={len(bridge.messages)}", flush=True)


if __name__ == "__main__":
    main()

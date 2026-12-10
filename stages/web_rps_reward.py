"""奖励小游戏：网页版「灵巧手猜拳」。

页面来自 linker-bot/dexterous-hand-rps 的 5.always-win（Apache-2.0），
已本地化并改成儿童友好玩法；本模块负责：

- 用本机静态服务托管 assets/web_rps；
- 用 QWebEngine 嵌入网页；
- 通过 QWebChannel 接收回合结果和结束事件；
- 结束后回到森林小伙伴的总目录。
"""
from __future__ import annotations

import functools
import json
import threading
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from core.config import get as cfg_get, load_config
from core.events import StageEventLog
from core.session import Session
from ui.web_rps_window import WebRpsWindow

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "assets" / "web_rps"


class _QuietHandler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".wasm": "application/wasm",
        ".js": "text/javascript",
        ".data": "application/octet-stream",
        ".binarypb": "application/octet-stream",
        ".tflite": "application/octet-stream",
    }

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path not in ("/api/round", "/api/finished"):
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 65536:
            self.send_error(400)
            return
        body = self.rfile.read(length)
        try:
            text = body.decode("utf-8")
        except Exception:
            text = "{}"
        server = self.server
        if path == "/api/round":
            callback = getattr(server, "on_round", None)
        else:
            callback = getattr(server, "on_finished", None)
        if callback is not None:
            try:
                callback(text)
            except Exception:
                pass
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()


class StaticServer:
    def __init__(self, directory: Path,
                 on_round=None,
                 on_finished=None):
        handler = functools.partial(_QuietHandler, directory=str(directory))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.httpd.on_round = on_round
        self.httpd.on_finished = on_finished
        self.port = int(self.httpd.server_address[1])
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, name="web-rps-static", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


class WebRpsController(QObject):
    round_received = Signal(str)
    finished_received = Signal(str)

    def __init__(self, app: "WebRpsRewardApp", config: dict,
                 on_finished: Optional[Callable[[str], None]] = None):
        super().__init__()
        self.app = app
        self.cfg = config or {}
        self.on_finished = on_finished
        self.window = app.window
        self.events = app.events
        self.started = False
        self.finished = False
        self.server: Optional[StaticServer] = None
        self._watchdog: Optional[QTimer] = None
        self.round_received.connect(self.on_round)
        self.finished_received.connect(self.on_finished_from_page)
        self.window.closed.connect(self._on_window_closed)
        self.window.close_callback = self._on_window_closed

    def start(self) -> bool:
        if self.started:
            return False
        self.started = True
        try:
            self.server = StaticServer(
                WEB_DIR,
                on_round=self.round_received.emit,
                on_finished=self.finished_received.emit,
            )
            self.server.start()
        except Exception as exc:
            self.events.log("web_rps_server_failed", error=type(exc).__name__)
            self._finish("server_failed")
            return False

        hand_url = str(self._game_cfg().get("hand_url")
                       or "http://127.0.0.1:9099")
        url = (f"http://127.0.0.1:{self.server.port}/index.html"
               f"?hand={hand_url}")
        self.window.load(url)

        self._watchdog = QTimer(self.window)
        self._watchdog.setSingleShot(True)
        self._watchdog.setInterval(300_000)
        self._watchdog.timeout.connect(lambda: self._finish("timeout"))
        self._watchdog.start()
        self.events.log("web_rps_start", url=url)
        return True

    def _game_cfg(self) -> dict:
        return ((self.cfg.get("reward_games", {}) or {}).get("web_rps", {}) or {})

    def _now_finished(self) -> bool:
        return self.finished

    def on_round(self, payload: str) -> None:
        try:
            data = json.loads(payload)
        except Exception:
            data = {}
        self.events.log(
            "rps_round",
            round=data.get("round"),
            child=data.get("child"),
            robot=data.get("robot"),
            outcome=data.get("outcome"),
        )

    def on_finished_from_page(self, payload: str) -> None:
        try:
            data = json.loads(payload)
        except Exception:
            data = {}
        reason = str(data.get("reason") or "complete")
        self.events.log(
            "rps_finish",
            reason=reason,
            rounds=data.get("rounds"),
            wins=data.get("wins"),
            ties=data.get("ties"),
            losses=data.get("losses"),
        )
        self._finish(reason)

    def _on_window_closed(self) -> None:
        self._finish("closed")

    def _finish(self, reason: str) -> None:
        if self.finished:
            return
        self.finished = True
        if self._watchdog is not None:
            try:
                self._watchdog.stop()
            except Exception:
                pass
        callback = self.on_finished
        if callback is not None:
            try:
                callback(reason)
            except Exception:
                pass

    def shutdown(self) -> None:
        if self._watchdog is not None:
            try:
                self._watchdog.stop()
            except Exception:
                pass
        if self.server is not None:
            self.server.stop()
            self.server = None


@dataclass
class WebRpsRewardApp:
    window: WebRpsWindow
    controller: WebRpsController
    events: StageEventLog
    config: dict
    _closed: bool = False

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.controller.shutdown()
        except Exception:
            pass
        try:
            self.window.close()
        except Exception:
            pass

    def dispose(self) -> None:
        """彻底释放窗口与网页引擎。

        只 close 不回收时，window → controller.close_callback → controller.app
        会形成循环引用，QWebEngineView/Page 也一直活着；每打开一次就留下
        一个渲染进程（实测累积 7 个，伴随 null texture 报错）。
        """
        self.shutdown()
        controller = self.controller
        window = self.window
        if controller is not None:
            # 断开 controller 与窗口/主流程的互相引用。
            try:
                controller.on_finished = None
                controller.window = None
                controller.app = None
                controller.events = None
                controller.server = None
            except Exception:
                pass
        if window is not None:
            try:
                window.close_callback = None
            except Exception:
                pass
            try:
                window.closed.disconnect()
            except Exception:
                pass
            # 先删 page 再删 view，让 QtWebEngine 释放渲染进程。
            try:
                page = getattr(window, "page", None)
                if page is not None:
                    page.deleteLater()
            except Exception:
                pass
            try:
                view = getattr(window, "view", None)
                if view is not None:
                    view.deleteLater()
            except Exception:
                pass
            try:
                window.deleteLater()
            except Exception:
                pass


def build_reward_web_rps(config_path: Optional[str] = None,
                         config: Optional[dict] = None,
                         mock_hand: bool = False,
                         hand_enabled: Optional[bool] = None,
                         hand_runtime_override: Any = None,
                         session_id: Optional[str] = None,
                         on_finished: Optional[Callable[[str], None]] = None,
                         window_override: Any = None,
                         **_kwargs: Any) -> WebRpsRewardApp:
    cfg = config if config is not None else load_config(
        config_path or (ROOT / "config_full.yaml"))
    session_id = session_id or Session.new().session_id
    log_cfg = cfg.get("logging", {}) or {}
    events = StageEventLog(
        cfg_get(cfg, "logging.path", "logs/events_full.jsonl"),
        session_id=session_id, stage_id="RPS",
        echo=bool(log_cfg.get("echo", False)),
    )

    window = window_override
    if window is None:
        window = WebRpsWindow(cfg)
    app_ctx = WebRpsRewardApp(window=window, controller=None,  # type: ignore[arg-type]
                              events=events, config=cfg)
    controller = WebRpsController(app_ctx, cfg, on_finished=on_finished)
    app_ctx.controller = controller
    return app_ctx

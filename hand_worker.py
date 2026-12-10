"""手部动作后台队列。

界面线程只负责把动作塞进队列，真正的连接和下发都在后台线程里做：
- 桥接连不上时不会卡住界面，也不会弹错误；
- 休息时清空排队动作，先打断当前动作再回安全位。

状态机拿到的是 HandProxy，接口和 HandClient 一致（action / stop_and_rest），
返回值恒为 True（失败静默，游戏继续）。
"""
from __future__ import annotations

import queue
import time
from typing import Optional

from PySide6.QtCore import QThread, Signal

from hand_client import ALLOWED_ACTIONS, HandClient


class HandWorker(QThread):
    """串行执行手部指令。桥接同一时刻只接一个动作。"""

    status_changed = Signal(bool)  # 是否连上桥接
    touch_detected = Signal(dict)  # 击掌/碰拳触觉确认：{"action","fingers","peak","duration_ms"}
    highfive_result = Signal(str)  # 长触觉动作结果：touched / timeout / unavailable / cancelled

    def __init__(self, url: str, timeout_s: float = 1.0, logger=None):
        super().__init__()
        self.url = url
        self.timeout_s = timeout_s
        self.logger = logger
        self._queue: "queue.Queue" = queue.Queue()
        self._running = True
        self._client: Optional[HandClient] = None
        self._last_action_ts = 0.0
        self._cancel_epoch = 0
        self.action_gap_s = 0.5  # 两次动作下发间隔，避免桥接 busy

    # ---------- 给界面线程调 ----------
    def submit(self, name: str) -> None:
        self._queue.put(("action", name))

    def stop_all(self) -> None:
        """丢掉排队动作，立即打断当前动作并回安全位。"""
        self._cancel_epoch += 1  # 让正在进行的 busy 重试立刻放弃
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(("rest_now", ""))

    def shutdown(self) -> None:
        self._running = False
        self._queue.put(None)

    # ---------- 后台线程 ----------
    def run(self) -> None:
        while self._running:
            item = self._queue.get()
            if item is None:
                break
            kind, arg = item
            try:
                if kind == "action":
                    if self._ensure_client():
                        if arg in ("high_five", "fist_bump", "comfort_touch"):
                            self._dispatch_touch_action(arg)
                        else:
                            self._dispatch_action(arg)
                elif kind == "rest_now":
                    self._rest()
            except Exception:
                self._mark_disconnected()
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass

    def _respect_gap(self) -> None:
        if self._last_action_ts:
            wait = self.action_gap_s - (time.monotonic() - self._last_action_ts)
            if wait > 0:
                time.sleep(wait)
        self._last_action_ts = time.monotonic()

    def _dispatch_action(self, name: str) -> None:
        """下发一个动作；桥接报 busy 时短重试一次，休息请求会立刻打断重试。"""
        epoch = self._cancel_epoch
        for attempt in range(2):
            if self._cancel_epoch != epoch:
                return
            if attempt == 0:
                self._respect_gap()
            if self._client.action(name, wait_done=False, timeout_s=2.0):
                return
            if self._cancel_epoch != epoch:
                return
            if not self._client.available or self._client.last_action_error != "busy":
                return
            time.sleep(0.25)

    def _dispatch_touch_action(self, name: str) -> None:
        """击掌/碰拳是长动作：下发后持续读桥接推送，直到 touch/done 或取消。"""
        epoch = self._cancel_epoch
        self._respect_gap()
        if not self._client.action(name, wait_done=False, timeout_s=2.0):
            error = self._client.last_action_error or "dispatch_failed"
            if self.logger is not None:
                self.logger.log("hand_action_failed", action=name, error=error)
            self.highfive_result.emit("unavailable")
            return
        deadline = time.monotonic() + 12.0
        touched = False
        while time.monotonic() < deadline:
            if self._cancel_epoch != epoch:
                self.highfive_result.emit("cancelled")
                return
            if not self._client.available:
                self._mark_disconnected()
                self.highfive_result.emit("unavailable")
                return
            message = self._client.recv_message(timeout_s=0.1)
            if message is None:
                continue
            kind = message.get("type")
            if kind == "touch":
                touched = True
                self.touch_detected.emit(message)
            elif kind == "done":
                if message.get("touched"):
                    touched = True
                if message.get("ok") is False and message.get("error") == "cancelled":
                    return
                self.highfive_result.emit("touched" if touched else "timeout")
                return
        self.highfive_result.emit("timeout")

    def _ensure_client(self) -> bool:
        if self._client is None:
            self._client = HandClient(self.url, timeout_s=self.timeout_s, logger=self.logger)
        if self._client.available:
            return True
        ok = self._client.connect()
        self.status_changed.emit(ok)
        return ok

    def _rest(self) -> None:
        if not self._ensure_client():
            return
        try:
            self._client.stop_and_rest()  # 打断当前动作
            time.sleep(0.15)
        except Exception:
            pass
        # 桥接可能还在收尾，busy 时短暂重试，确保手最后回到张开位
        for _ in range(3):
            if self._client.action("rest", wait_done=True, timeout_s=3.0):
                return
            time.sleep(0.2)

    def _mark_disconnected(self) -> None:
        self.status_changed.emit(False)
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass


class HandProxy:
    """状态机看到的手部门面：所有调用入队即返回，绝不阻塞、绝不抛错。"""

    supports_touch = True

    def __init__(self, worker: HandWorker):
        self._worker = worker
        self.available = False
        worker.status_changed.connect(self._on_status)

    def _on_status(self, ok: bool) -> None:
        self.available = bool(ok)

    def action(self, name: str) -> bool:
        if name not in ALLOWED_ACTIONS:
            return False
        self._worker.submit(name)
        return True

    def stop_and_rest(self) -> None:
        self._worker.stop_all()

    def close(self) -> None:
        self._worker.shutdown()

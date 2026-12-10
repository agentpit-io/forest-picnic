"""每关开始前的灵巧手检测闸门。

真正驱动一次手（挥手 → 回到休息位），拿到手部回执才放行；
不通过就提示拔电源、等 5 秒再插上，然后点【重新测试】。
检测期间不能关窗口、不能按 Esc 绕过——避免手没启动就直接开下一关。
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from core.config import get as cfg_get
from services.hand_self_check import run_self_check

CheckFn = Callable[[], "tuple[bool, list[str]]"]

UNPLUG_HINT = "请把灵巧手的电源拔掉，等 5 秒再插上，然后点【重新测试】。"


def _default_check(config: dict, events: Any = None) -> CheckFn:
    url = str(cfg_get(config, "hand.url", "ws://127.0.0.1:8765/hand"))
    connect_timeout_s = max(2.0, float(cfg_get(config, "hand.timeout_s", 1.0)))
    action_timeout_s = float(
        cfg_get(config, "hand.self_check.action_timeout_s", 6.0))

    def check() -> "tuple[bool, list[str]]":
        return run_self_check(url, events,
                              connect_timeout_s=connect_timeout_s,
                              action_timeout_s=action_timeout_s)

    return check


class HandGateDialog(QDialog):
    """检测弹窗。通过才允许继续，失败留在窗口里反复重测。"""

    def __init__(self, stage_no: int, check: CheckFn,
                 parent: Optional[QWidget] = None, *,
                 auto_continue_ms: int = 2500,
                 poll_ms: int = 200,
                 events: Any = None) -> None:
        super().__init__(parent)
        self.stage_no = int(stage_no)
        self._check = check
        self._events = events
        self._auto_continue_ms = int(auto_continue_ms)
        self._poll_ms = int(poll_ms)
        self._running = False
        self._result: Optional["tuple[bool, list[str]]"] = None
        self._lock = threading.Lock()
        self.passed = False
        # 检测没通过时，用户仍可点【不检测，直接继续】进关：
        # 手部相关的互动会自动降级，但绝不把人锁死在弹窗里。
        self.skipped = False
        # 由外部（自动化测试/验收）设置时，结果出来先截图再继续
        self.shot_after_ms = 0
        self.shot_path = ""

        self.setWindowTitle("灵巧手检测")
        self.setModal(True)
        self.resize(720, 460)

        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._accept_checked)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self._poll_ms)
        self._poll_timer.timeout.connect(self._poll)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 28, 36, 28)
        lay.setSpacing(14)

        if self.stage_no <= 1:
            title_text = "开始前 · 灵巧手检测"
        else:
            title_text = f"第 {self.stage_no} 关开始前 · 灵巧手检测"
        self.title = QLabel(title_text)
        self.title.setStyleSheet("font-size:30px;font-weight:700;")
        self.status = QLabel("准备检测…")
        self.status.setStyleSheet("font-size:24px;font-weight:600;")
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet("font-size:15px;color:#444;")
        self.hint = QLabel("检测时手会先挥一挥，再回到休息位，属于正常动作。")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("font-size:17px;")

        self.retry = QPushButton("重新测试")
        self.retry.setMinimumHeight(54)
        self.retry.setStyleSheet("font-size:19px;")
        self.retry.clicked.connect(self.start_check)
        self.go = QPushButton("继续")
        self.go.setMinimumHeight(54)
        self.go.setStyleSheet("font-size:19px;font-weight:600;")
        self.go.setEnabled(False)
        self.go.clicked.connect(self._accept_checked)

        btns = QHBoxLayout()
        btns.addWidget(self.retry)
        btns.addWidget(self.go)

        lay.addWidget(self.title)
        lay.addWidget(self.status)
        lay.addWidget(self.detail, 1)
        lay.addWidget(self.hint)
        lay.addLayout(btns)

        QTimer.singleShot(350, self.start_check)

    # ----- 检测流程 -------------------------------------------------
    def start_check(self) -> None:
        if self._running:
            return
        self._running = True
        with self._lock:
            self._result = None
        self.passed = False
        self.skipped = False
        self._auto_timer.stop()
        self.retry.setEnabled(False)
        self.go.setText("继续")
        self.go.setEnabled(False)
        self.status.setText("正在检测…")
        self.status.setStyleSheet("font-size:24px;font-weight:600;color:#333;")
        self.detail.setText("大约 6 秒：先挥手，再回到休息位，然后核对手部回执。")
        self.hint.setText("检测时手会先挥一挥，再回到休息位，属于正常动作。")
        threading.Thread(target=self._work, daemon=True).start()
        self._poll_timer.start()
        if self.shot_after_ms:
            QTimer.singleShot(self.shot_after_ms, self._shot)

    def _work(self) -> None:
        try:
            ok, lines = self._check()
        except Exception as exc:  # 兜底，绝不静默
            ok, lines = False, [f"检测异常：{type(exc).__name__}: {exc}"]
        with self._lock:
            self._result = (bool(ok), list(lines))

    def _poll(self) -> None:
        with self._lock:
            result = self._result
        if result is None:
            return
        self._poll_timer.stop()
        self._running = False
        ok, lines = result
        self._apply_result(ok, lines)

    def _apply_result(self, ok: bool, lines: list[str]) -> None:
        self.detail.setText("\n".join(lines))
        self.retry.setEnabled(True)
        if ok:
            self.passed = True
            self.status.setText("检测通过")
            self.status.setStyleSheet(
                "font-size:24px;font-weight:700;color:#1a7f37;")
            self.hint.setText("手已响应，可以开始。")
            self.go.setText("继续")
            self.go.setEnabled(True)
            if self._auto_continue_ms > 0:
                self._auto_timer.start(self._auto_continue_ms)
        else:
            self.passed = False
            self.status.setText("检测未通过")
            self.status.setStyleSheet(
                "font-size:24px;font-weight:700;color:#c62828;")
            self.hint.setText(UNPLUG_HINT + "也可以点下面的按钮先跳过手部检测。")
            # 给一个明确出口：手没回应也能继续玩，只是手部互动降级。
            self.go.setText("不检测，直接继续")
            self.go.setEnabled(True)
        self._log("hand_gate", stage=self.stage_no,
                  result="passed" if ok else "failed",
                  lines=lines[-3:])
        self._shot()

    def _accept_checked(self) -> None:
        if self.passed:
            self.accept()
            return
        # 检测已结束且未通过：这是用户主动选择的跳过。
        if not self._running and self._result is not None:
            self.skipped = True
            self._log("hand_gate_bypass", stage=self.stage_no)
            self.accept()

    # ----- 检测中不让关窗；检测结束后允许退出 -------------------------
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        if self._running:
            event.ignore()
            return
        event.accept()

    def reject(self) -> None:
        if self._running:
            return
        super().reject()

    def _shot(self) -> None:
        if not self.shot_path:
            return
        try:
            ok = self.grab().save(self.shot_path)
            self._log("hand_gate_shot", path=self.shot_path, ok=bool(ok))
        except Exception:
            pass

    def _log(self, event: str, **fields: Any) -> None:
        if self._events is None:
            return
        try:
            self._events.log(event, **fields)
        except Exception:
            pass


def run_hand_gate(stage_no: int, config: Optional[dict] = None,
                  parent: Optional[QWidget] = None, *,
                  check: Optional[CheckFn] = None,
                  events: Any = None,
                  auto_continue_ms: int = 2500) -> bool:
    """跑一次检测闸门，返回是否通过。

    手部关闭（config hand.enabled=false）或检测开关关闭时直接放行，
    保证无手环境（演示、测试）仍能玩。
    """
    config = config or {}
    if not bool(cfg_get(config, "hand.enabled", True)):
        return True
    if not bool(cfg_get(config, "hand.self_check.enabled", True)):
        return True
    if check is None:
        check = _default_check(config, events)
    dlg = HandGateDialog(stage_no, check, parent=parent,
                         auto_continue_ms=auto_continue_ms, events=events)
    dlg.exec()
    return bool(dlg.passed or dlg.skipped)

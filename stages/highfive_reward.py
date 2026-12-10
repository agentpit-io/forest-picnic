"""奖励小游戏：和团团击掌。

每关结束后点「游戏奖励」进入：

1. 先在窗口里真检测一次手（挥手 → 回休息位），不通过就提示拔电源、
   等 5 秒再插上，点【重新检测】；
2. 检测通过后点「跟我击掌！」，下发 H09：团团张开手掌、四指慢慢招呼；
3. 完成判定有两个通道，任一成立就算击掌：
   - 掌上触觉：桥接上报真实触觉（阈值 30 / 至少 2 根手指 / 连续 2 帧）；
   - 摄像头：共享视觉运行时在镜头里连续几帧看到张开的手掌，
     或手明显靠近（near / very_near）。
4. 成功后播 5 秒低音量掌声，然后回到总目录；
5. 10 秒没碰到的，不判失败，只说「没关系，我们也可以点图片」，
   孩子可以点屏幕上的手掌完成虚拟击掌。

手部触觉没通过时，只要摄像头可用仍可走视觉通道；手部整体没接
（演示/测试）时才走屏幕虚拟击掌。日志如实记录，不伪造触觉数据。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMainWindow, QPushButton,
                               QVBoxLayout, QWidget)

from core.config import get as cfg_get, load_config
from core.events import StageEventLog
from core.session import Session
from hand_client import MockHand, NullHand
from hand_worker import HandProxy, HandWorker
from services.applause import ApplausePlayer
from services.hand import Stage1Hand
from services.hand_self_check import run_self_check
from ui.camera_host import CameraPreviewHost, make_runtime_preview_provider
from ui.hand_gate import UNPLUG_HINT

ROOT = Path(__file__).resolve().parent.parent

BG = "#FBF6EA"
INK = "#4A3B2A"
MUTED = "#9A8975"
GOLD = "#E6B96A"
GREEN = "#4A6B4D"


class HighFiveWindow(QMainWindow):
    """只负责显示和发信号，规则都在控制器里。"""

    invite_requested = Signal()
    retest_requested = Signal()
    virtual_requested = Signal()
    end_requested = Signal()
    closed = Signal()

    def __init__(self, config: Optional[dict] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.config = config or {}
        self.close_callback: Optional[Callable[[], None]] = None
        self._closing = False

        self.setWindowTitle("游戏奖励 · 击掌游戏")
        self.setMinimumSize(1000, 720)
        self.setMaximumWidth(1120)
        self.resize(1080, 800)
        self.setStyleSheet(
            f"QMainWindow{{background:{BG};}} QWidget{{background:{BG};}}")
        self._build_ui()

    # ------------------------------------------------------------ 构建
    def _build_ui(self) -> None:
        self.title_label = QLabel("游戏奖励 · 击掌游戏", self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet(
            f"color:{INK};font-size:34px;font-weight:700;")

        self.rules_label = QLabel(
            "把手掌伸到团团的手心前面，轻轻一碰。", self)
        self.rules_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rules_label.setWordWrap(True)
        self.rules_label.setStyleSheet(
            f"color:{MUTED};font-size:18px;font-weight:500;")

        self.status_label = QLabel("准备检测灵巧手…", self)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumHeight(60)
        self._tone_style("info")

        self.detail_label = QLabel("", self)
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet(f"color:{MUTED};font-size:15px;")

        self.palm_btn = QPushButton("点这里击掌", self)
        self.palm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.palm_btn.setMinimumSize(420, 150)
        self.palm_btn.setStyleSheet(
            "QPushButton{background:#FFF9EC;color:#7A5B22;"
            "border:5px dashed #E6B96A;border-radius:30px;"
            "font-size:32px;font-weight:700;}"
            "QPushButton:hover{background:#FFF1C9;}"
            "QPushButton:pressed{background:#FFE6B0;}")
        self.palm_btn.hide()
        self.palm_btn.clicked.connect(self.virtual_requested.emit)

        self.invite_btn = QPushButton("跟我击掌！", self)
        self.invite_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.invite_btn.setMinimumSize(320, 84)
        self.invite_btn.setStyleSheet(
            "QPushButton{background:#EAF3E4;color:#4A6B4D;"
            "border:4px solid #9DBE96;border-radius:26px;"
            "font-size:30px;font-weight:700;padding:10px 26px;}"
            "QPushButton:disabled{background:#F1F1EA;color:#B6B2A8;"
            "border-color:#DDD8CB;}"
            "QPushButton:hover{background:#DFF0D6;}"
            "QPushButton:pressed{background:#D3E8C8;}")
        self.invite_btn.setEnabled(False)
        self.invite_btn.clicked.connect(self.invite_requested.emit)

        self.retest_btn = QPushButton("重新检测", self)
        self.retest_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retest_btn.setMinimumSize(220, 72)
        self.retest_btn.setStyleSheet(
            "QPushButton{background:#FFF6DF;color:#7A5B22;"
            "border:3px solid #E6B96A;border-radius:22px;"
            "font-size:22px;font-weight:600;padding:8px 20px;}"
            "QPushButton:disabled{background:#F1F1EA;color:#B6B2A8;"
            "border-color:#DDD8CB;}"
            "QPushButton:hover{background:#FFEFC7;}")
        self.retest_btn.clicked.connect(self.retest_requested.emit)

        self.end_btn = QPushButton("结束游戏", self)
        self.end_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.end_btn.setMinimumSize(160, 60)
        self.end_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{MUTED};"
            "border:2px solid #D8CBB8;border-radius:18px;"
            "font-size:19px;padding:6px 16px;}"
            "QPushButton:hover{background:#FFF3DB;}")
        self.end_btn.clicked.connect(self.end_requested.emit)

        # 右上角摄像头槽，与六阶段共用同一个运行时。
        self.camera_slot = QWidget(self)
        self.camera_slot.setFixedSize(300, 190)

        top = QHBoxLayout()
        text_col = QVBoxLayout()
        text_col.setSpacing(8)
        text_col.addWidget(self.title_label)
        text_col.addWidget(self.rules_label)
        text_col.addStretch(1)
        top.addLayout(text_col, 1)
        top.addWidget(self.camera_slot)

        buttons = QHBoxLayout()
        buttons.setSpacing(18)
        buttons.addStretch(1)
        buttons.addWidget(self.retest_btn)
        buttons.addWidget(self.invite_btn)
        buttons.addStretch(1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.end_btn)

        root = QVBoxLayout()
        root.setContentsMargins(36, 24, 36, 20)
        root.setSpacing(14)
        root.addLayout(top)
        root.addWidget(self.status_label)
        root.addWidget(self.palm_btn, 1, Qt.AlignmentFlag.AlignCenter)
        root.addStretch(2)
        root.addWidget(self.detail_label)
        root.addLayout(buttons)
        root.addLayout(bottom)
        container = QWidget(self)
        container.setObjectName("hfRoot")
        container.setLayout(root)
        container.setStyleSheet(
            "QWidget#hfRoot{background:qlineargradient("
            "x1:0,y1:0,x2:0,y2:1,stop:0 #F3F7EA,stop:1 #FBF6EA);}")
        self.setCentralWidget(container)
        self.camera_host = CameraPreviewHost(self, self.camera_slot, fill=True)

    # ------------------------------------------------------------ 对外
    def set_status(self, text: str, tone: str = "info") -> None:
        self.status_label.setText(text)
        self._tone_style(tone)

    def set_detail(self, text: str) -> None:
        self.detail_label.setText(text)

    def set_invite_text(self, text: str) -> None:
        self.invite_btn.setText(text)

    def set_invite_enabled(self, enabled: bool) -> None:
        self.invite_btn.setEnabled(bool(enabled))

    def set_retest_enabled(self, enabled: bool) -> None:
        self.retest_btn.setEnabled(bool(enabled))

    def show_palm(self, text: str = "点这里击掌") -> None:
        self.palm_btn.setText(text)
        self.palm_btn.show()
        self.palm_btn.raise_()

    def hide_palm(self) -> None:
        self.palm_btn.hide()

    def set_camera_preview_provider(
            self, provider: Optional[Callable[[], dict]]) -> None:
        self.camera_host.set_provider(provider)

    def screenshot(self, path: str) -> bool:
        try:
            return bool(self.grab().save(path))
        except Exception:
            return False

    def _tone_style(self, tone: str) -> None:
        color = {"ok": "#1A7F37", "warn": "#B26A00",
                 "error": "#C62828"}.get(tone, INK)
        self.status_label.setStyleSheet(
            f"color:{color};font-size:28px;font-weight:700;")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if not self._closing:
            self._closing = True
            self.closed.emit()
            callback = self.close_callback
            if callback is not None:
                try:
                    callback()
                except Exception:
                    pass
        super().closeEvent(event)


class HighFiveController:
    """检测 → 邀请击掌 → 触觉成功/超时回退 → 结束。"""

    def __init__(self, app: "HighFiveRewardApp", config: dict,
                 on_finished: Optional[Callable[[str], None]] = None,
                 hand_runtime_override: Any = None,
                 mock_hand: bool = False,
                 hand_enabled: Optional[bool] = None,
                 check: Optional[Callable[[], "tuple[bool, list[str]]"]] = None
                 ) -> None:
        self.app = app
        self.cfg = config or {}
        self.window = app.window
        self.events = app.events
        self.on_finished = on_finished
        self.hand_runtime = hand_runtime_override
        self.mock_hand = bool(mock_hand)
        self.hand_enabled = (bool(cfg_get(self.cfg, "hand.enabled", True))
                             if hand_enabled is None else bool(hand_enabled))
        self._check_fn = check

        self.worker: Optional[HandWorker] = None
        self.hand: Optional[Stage1Hand] = None
        self.applause = ApplausePlayer(self._applause_cfg(), events=self.events)

        self.started = False
        self.finished = False
        self.invited = False
        self.virtual_mode = False
        self._success_done = False
        self._checking = False
        self._check_result: Optional["tuple[bool, list[str]]"] = None
        self._check_lock = threading.Lock()

        self._poll_timer = QTimer(self.window)
        self._poll_timer.setInterval(200)
        self._poll_timer.timeout.connect(self._poll_check)
        self._invite_timer = QTimer(self.window)
        self._invite_timer.setSingleShot(True)
        self._invite_timer.timeout.connect(self._on_invite_timeout)

        # 视觉通道：只读共享运行时的采样缓存，不自己抓帧、不另起线程。
        self._vision_timer = QTimer(self.window)
        self._vision_timer.setInterval(int(cfg_get(
            self.cfg, "reward_games.high_five.vision_poll_ms", 250)))
        self._vision_timer.timeout.connect(self._poll_vision)
        self._vision_hits = 0
        self._vision_active = False
        # 触觉检测没通过时置真：邀请走视觉判定，不派发 H09、不依赖手部回执。
        self._vision_only = False

        self.window.invite_requested.connect(self.invite)
        self.window.retest_requested.connect(self.start_check)
        self.window.virtual_requested.connect(self.virtual_touch)
        self.window.end_requested.connect(lambda: self.finish("closed"))
        self.window.closed.connect(lambda: self.finish("closed"))

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if self.started:
            return False
        self.started = True
        if self.hand_runtime is not None:
            try:
                self.window.set_camera_preview_provider(
                    make_runtime_preview_provider(self.hand_runtime))
            except Exception:
                pass
        self.events.log("highfive_reward_start",
                        hand_enabled=self.hand_enabled,
                        mock=self.mock_hand)
        if self.mock_hand or not self.hand_enabled:
            reason = "mock_hand" if self.mock_hand else "hand_disabled"
            self._enter_virtual(reason)
        else:
            self.start_check()
        return True

    def start_check(self) -> None:
        if self.finished or self._checking:
            return
        self._checking = True
        self.invited = False
        self._success_done = False
        self._invite_timer.stop()
        self._stop_vision_watch()
        self._vision_only = False
        self.virtual_mode = False
        self.window.hide_palm()
        self.window.set_invite_enabled(False)
        self.window.set_retest_enabled(False)
        self.window.set_invite_text("跟我击掌！")
        self.window.set_status("正在检测灵巧手…")
        self.window.set_detail("大约 6 秒：先挥手，再回到休息位，然后核对手部回执。")
        with self._check_lock:
            self._check_result = None
        self.events.log("hand_gate", stage="REWARD_HIGHFIVE", result="start")
        threading.Thread(target=self._run_check, daemon=True).start()
        self._poll_timer.start()

    def _run_check(self) -> None:
        check = self._check_fn or self._default_check()
        try:
            ok, lines = check()
        except Exception as exc:  # 兜底，绝不静默
            ok, lines = False, [f"检测异常：{type(exc).__name__}: {exc}"]
        with self._check_lock:
            self._check_result = (bool(ok), list(lines))

    def _poll_check(self) -> None:
        with self._check_lock:
            result = self._check_result
        if result is None:
            return
        self._poll_timer.stop()
        self._checking = False
        if self.finished:
            return
        ok, lines = result
        self.events.log("hand_gate", stage="REWARD_HIGHFIVE",
                        result="passed" if ok else "failed",
                        lines=lines[-3:])
        if ok:
            self._start_worker()
            self.window.set_status("检测通过，可以击掌了")
            self.window.set_detail("团团会张开手掌等你，把手掌轻轻放上去。")
            self.window.set_invite_enabled(True)
            self.window.set_retest_enabled(True)
            self.window.hide_palm()
        else:
            self.window.set_status("检测未通过", "error")
            text = "\n".join(lines)
            self.window.set_retest_enabled(True)
            if self._vision_available():
                # 触觉坏了不代表玩不了：摄像头还在就给孩子留视觉通道。
                self._vision_only = True
                text += "\n也可以把手掌伸到右上角镜头前面，团团看到就算击掌。"
                self.window.set_invite_text("把手伸到镜头前试试")
                self.window.set_invite_enabled(True)
            else:
                self.window.set_invite_enabled(False)
            self.window.set_detail(text)
            self.window.show_palm("手还没准备好，也可以点这里击掌")

    # ------------------------------------------------------------ 手部
    def _default_check(self) -> Callable[[], "tuple[bool, list[str]]"]:
        url = str(cfg_get(self.cfg, "hand.url", "ws://127.0.0.1:8765/hand"))
        connect_timeout_s = max(
            2.0, float(cfg_get(self.cfg, "hand.timeout_s", 1.0)))
        action_timeout_s = float(
            cfg_get(self.cfg, "hand.self_check.action_timeout_s", 6.0))
        return lambda: run_self_check(
            url, self.events,
            connect_timeout_s=connect_timeout_s,
            action_timeout_s=action_timeout_s)

    def _start_worker(self) -> None:
        if self.worker is not None:
            return
        hand_cfg = self.cfg.get("hand", {}) or {}
        worker = HandWorker(
            str(hand_cfg.get("url", "ws://127.0.0.1:8765/hand")),
            timeout_s=float(hand_cfg.get("timeout_s", 1.0)),
            logger=self.events)
        worker.touch_detected.connect(self._on_touch)
        worker.highfive_result.connect(self._on_result)
        worker.start()
        self.worker = worker
        self.hand = Stage1Hand(HandProxy(worker), events=self.events,
                               enabled=True)

    def _enter_virtual(self, reason: str) -> None:
        self.virtual_mode = True
        self.events.log("highfive_virtual_mode", reason=reason)
        self.window.set_status("这台电脑没有连机械手，我们用图片击掌")
        self.window.set_detail("点下面的手掌，就算和团团击掌啦。")
        self.window.set_invite_text("点这里击掌")
        self.window.set_invite_enabled(True)
        self.window.set_retest_enabled(False)
        self.window.show_palm("点这里击掌")

    # ------------------------------------------------------------ 击掌
    def invite(self) -> None:
        if self.finished or self.invited:
            return
        if self.virtual_mode:
            self.invited = True
            self.window.show_palm("点这里击掌")
            self.window.set_status("把手掌轻轻碰一下屏幕上的手掌")
            self.window.set_detail("")
            self.events.log("highfive_invite", mode="virtual")
            return
        if self._vision_only:
            # 触觉检测没通过：只靠摄像头判定，不动手、不等手部回执。
            self.invited = True
            self.window.set_invite_enabled(False)
            self.window.set_status("把手掌伸到镜头前面")
            self.window.set_detail("团团在镜头里看着你，看到张开的小手就算击掌。")
            self.events.log("highfive_invite", mode="vision_only")
            self._start_vision_watch()
            if not self._vision_active:
                self._fallback("摄像头没有准备好，我们用图片击掌吧",
                               "highfive_vision_unavailable")
                return
            self._start_invite_timeout()
            return
        if self.worker is None or self.hand is None:
            self._start_worker()
        if self.worker is None or self.hand is None:
            self._enter_virtual("worker_unavailable")
            return
        self.invited = True
        self.window.set_invite_enabled(False)
        self.window.set_status("把手掌伸到团团的手心前面")
        self.window.set_detail("团团张开手掌，慢慢招呼你。")
        ok = self.hand.perform("H09", prompt_id="REWARD_HIGHFIVE",
                               reason="reward_highfive")
        self.events.log("highfive_invite", mode="hardware", dispatched=bool(ok))
        if not ok:
            self._fallback("手暂时没准备好，我们用图片击掌吧",
                           "highfive_dispatch_failed")
            return
        # 两个通道并行：触觉先到算触觉，摄像头先看到算视觉。
        self._start_vision_watch()
        self._start_invite_timeout()

    def _start_invite_timeout(self) -> None:
        timeout_ms = int(cfg_get(
            self.cfg, "reward_games.high_five.invite_timeout_ms", 10000))
        self._invite_timer.start(max(3000, timeout_ms + 3000))

    # ------------------------------------------------------------ 视觉通道
    def _vision_cfg(self) -> dict:
        return ((self.cfg.get("reward_games", {}) or {}).get("high_five", {})
                or {})

    def _vision_available(self) -> bool:
        """共享视觉运行时是否可用来做完成判定（开关 + 摄像头）。"""
        runtime = self.hand_runtime
        if runtime is None:
            return False
        if not bool(self._vision_cfg().get("vision_enabled", True)):
            return False
        return bool(getattr(runtime, "enabled", False))

    def _start_vision_watch(self) -> None:
        if self._vision_active or self.finished:
            return
        if not self._vision_available():
            return
        try:
            # 先关再开，让规则引擎清掉上一阶段的旧手势，避免误判。
            self.hand_runtime.set_stage("REWARD_HIGHFIVE", False)
            self.hand_runtime.set_stage("REWARD_HIGHFIVE", True)
        except Exception:
            return
        self._vision_hits = 0
        self._vision_active = True
        self._vision_timer.start()
        self.events.log(
            "highfive_vision_watch", result="start",
            poll_ms=self._vision_timer.interval(),
            need_frames=max(1, int(self._vision_cfg().get(
                "vision_frames", 3))))

    def _stop_vision_watch(self) -> None:
        self._vision_timer.stop()
        self._vision_hits = 0
        if not self._vision_active:
            return
        self._vision_active = False
        try:
            # 窗口还开着（例如超时后可以点图片），把采样还给目录预览。
            self.hand_runtime.set_stage("PREVIEW", True)
        except Exception:
            pass
        self.events.log("highfive_vision_watch", result="stop")

    def _poll_vision(self) -> None:
        """只读运行时缓存：连续几帧看到张开的手或手明显靠近就算击掌。"""
        if self.finished or self._success_done or not self.invited:
            return
        runtime = self.hand_runtime
        if runtime is None:
            return
        try:
            state = runtime.poll()
        except Exception:
            return
        if state is None or not bool(getattr(state, "available", False)):
            self._vision_hits = 0
            return
        seen = bool(getattr(state, "seen", False))
        gesture = str(getattr(state, "gesture", "") or "unknown")
        proximity = str(getattr(state, "proximity", "") or "unknown")
        near = proximity in ("near", "very_near")
        if not (seen and (gesture == "open_palm" or near)):
            self._vision_hits = 0
            return
        self._vision_hits += 1
        need = max(1, int(self._vision_cfg().get("vision_frames", 3)))
        if self._vision_hits < need:
            return
        self.events.log("highfive_vision_detected", gesture=gesture,
                        proximity=proximity, frames=self._vision_hits)
        self._success({"vision": True, "gesture": gesture,
                       "proximity": proximity})

    def _on_touch(self, payload: Any) -> None:
        if self.finished or not self.invited:
            return
        data = dict(payload or {})
        self.events.log("touch_detected",
                        fingers=data.get("fingers"),
                        peak=data.get("peak"),
                        duration_ms=data.get("duration_ms"),
                        virtual=False)
        self._success(data)

    def _on_result(self, result: str) -> None:
        if self.finished:
            return
        if result == "touched":
            if self.invited:
                self._success({})
            return
        if result == "timeout":
            self._on_invite_timeout()
        elif result == "unavailable":
            self._fallback("手暂时没准备好，我们用图片击掌吧",
                           "highfive_bridge_unavailable")
        # cancelled：窗口关闭/休息打断，无需处理

    def _on_invite_timeout(self) -> None:
        if self.finished or not self.invited:
            return
        self._invite_timer.stop()
        self._stop_vision_watch()
        self.invited = False
        self.events.log("highfive_timeout", stage="REWARD_HIGHFIVE")
        self.window.set_status("没关系，我们也可以点图片")
        self.window.set_detail("也可以点一下【跟我击掌！】再试一次。")
        self.window.set_invite_enabled(True)
        self.window.show_palm("点这里击掌")

    def _fallback(self, text: str, reason: str) -> None:
        self._invite_timer.stop()
        self._stop_vision_watch()
        self.invited = False
        self.events.log(reason, stage="REWARD_HIGHFIVE")
        self.window.set_status(text, "warn")
        self.window.set_detail("也可以点一下【跟我击掌！】再试一次。")
        self.window.set_invite_enabled(True)
        self.window.show_palm("点这里击掌")

    def virtual_touch(self) -> None:
        if self.finished:
            return
        self.invited = True
        self.events.log("touch_detected", virtual=True)
        self._success({"virtual": True})

    def _success(self, payload: dict) -> None:
        if self.finished or self._success_done:
            return
        self._success_done = True
        self._invite_timer.stop()
        self._stop_vision_watch()
        fingers = payload.get("fingers")
        if payload.get("virtual"):
            self.window.set_status("击掌成功！")
        elif payload.get("vision"):
            self.window.set_status("击掌成功！团团看到你的小手啦")
        elif fingers:
            self.window.set_status(f"击掌成功！{fingers} 根手指碰到了团团")
        else:
            self.window.set_status("击掌成功！")
        self.window.set_detail("听，大家在为你鼓掌。")
        self.window.set_invite_enabled(False)
        self.window.set_retest_enabled(False)
        self.window.hide_palm()
        hold_ms = int(cfg_get(self.cfg,
                              "reward_games.high_five.applause_ms", 5000))
        self.applause.play(hold_ms)
        if self.hand is not None:
            try:
                self.hand.safe_rest(prompt_id="REWARD_HIGHFIVE_DONE")
            except Exception:
                pass
        QTimer.singleShot(max(500, hold_ms + 400),
                          lambda: self.finish("highfive"))

    # ------------------------------------------------------------ 收尾
    def _applause_cfg(self) -> dict:
        return {
            "applause_asset": cfg_get(
                self.cfg, "stage1.applause_asset", "assets/audio/applause_5s.wav"),
            "applause_volume": float(cfg_get(
                self.cfg, "reward_games.high_five.applause_volume", 0.25)),
        }

    def finish(self, reason: str) -> None:
        if self.finished:
            return
        self.finished = True
        self._poll_timer.stop()
        self._invite_timer.stop()
        self._stop_vision_watch()
        try:
            self.applause.stop()
        except Exception:
            pass
        if self.hand is not None:
            try:
                self.hand.safe_rest(reason="reward_highfive_finish")
            except Exception:
                pass
        if self.worker is not None:
            try:
                self.worker.shutdown()
            except Exception:
                pass
        self.events.log("highfive_reward_finish", reason=reason)
        callback = self.on_finished
        if callback is not None:
            try:
                callback(reason)
            except Exception:
                pass

    def shutdown(self) -> None:
        self._poll_timer.stop()
        self._invite_timer.stop()
        self._stop_vision_watch()
        try:
            self.applause.close()
        except Exception:
            pass
        if self.worker is not None:
            try:
                self.worker.shutdown()
            except Exception:
                pass
        self.finished = True


@dataclass
class HighFiveRewardApp:
    window: HighFiveWindow
    controller: HighFiveController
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
            self.window.set_camera_preview_provider(None)
        except Exception:
            pass
        try:
            self.window.close()
        except Exception:
            pass


def build_reward_highfive(config_path: Optional[str] = None,
                          config: Optional[dict] = None,
                          mock_hand: bool = False,
                          hand_enabled: Optional[bool] = None,
                          hand_runtime_override: Any = None,
                          session_id: Optional[str] = None,
                          on_finished: Optional[Callable[[str], None]] = None,
                          window_override: Any = None,
                          check: Optional[Callable[[], Any]] = None,
                          **_kwargs: Any) -> HighFiveRewardApp:
    cfg = config if config is not None else load_config(
        config_path or (ROOT / "config_full.yaml"))
    session_id = session_id or Session.new().session_id
    log_cfg = cfg.get("logging", {}) or {}
    events = StageEventLog(
        cfg_get(cfg, "logging.path", "logs/events_full.jsonl"),
        session_id=session_id, stage_id="REWARD_HIGHFIVE",
        echo=bool(log_cfg.get("echo", False)),
    )
    window = window_override or HighFiveWindow(cfg)
    app_ctx = HighFiveRewardApp(window=window, controller=None,  # type: ignore[arg-type]
                                events=events, config=cfg)
    controller = HighFiveController(
        app_ctx, cfg, on_finished=on_finished,
        hand_runtime_override=hand_runtime_override,
        mock_hand=mock_hand, hand_enabled=hand_enabled, check=check)
    app_ctx.controller = controller
    return app_ctx

"""联调演示面板：实时画面 + 操作提醒 + 手部状态。

给人的，不是给孩子的。用来：
- 看到摄像头此刻拍到了什么、模型怎么判断；
- 按节奏提示测试人员「该拿玩具了 / 该放下了」；
- 手动发动作，确认手部链路通不通。

运行：
    set -a && . ./.env && set +a
    .venv/bin/python demo_panel.py
"""
from __future__ import annotations

import argparse
import queue
import sys
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import yaml
from PySide6.QtCore import QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from event_log import EventLog
from hand_client import HandClient
from live_camera import LiveCamera
from model_client import ModelClient, ModelConfig
from vision_grasp import GraspUnderstanding, GraspResult

ROOT = Path(__file__).resolve().parent

BG = "#FBF6EA"
CARD = "#FFF9EC"
INK = "#4A3B2A"
MUTED = "#9A8975"
ACCENT = "#E6B96A"
GOOD = "#4C9A6A"
BAD = "#C25B4E"

STATUS_TEXT = {
    "holding": "手里有东西",
    "empty": "手里是空的",
    "uncertain": "没看清",
}


# ---------------------------------------------------------------- 后台线程
class VisionWorker(QThread):
    """把一帧交给模型判断。网络慢，不能占界面线程。"""

    result = Signal(object)  # GraspResult | None

    def __init__(self, grasp: GraspUnderstanding, png: bytes):
        super().__init__()
        self.grasp = grasp
        self.png = png

    def run(self) -> None:
        try:
            self.result.emit(self.grasp.analyze(self.png))
        except Exception:
            self.result.emit(None)


class HandWorker(QThread):
    """手部指令串行执行：桥接同一时刻只接一个动作。"""

    action_done = Signal(str, bool, int, str)   # 动作, 成功, 毫秒, 错误
    health = Signal(dict)

    def __init__(self, hand: HandClient):
        super().__init__()
        self.hand = hand
        self._queue: "queue.Queue" = queue.Queue()
        self._running = True

    def submit(self, name: str) -> None:
        self._queue.put(("action", name))

    def ping_now(self) -> None:
        self._queue.put(("ping", ""))

    def shutdown(self) -> None:
        self._running = False
        self._queue.put(None)

    def run(self) -> None:
        while self._running:
            item = self._queue.get()
            if item is None:
                break
            kind, arg = item
            if kind == "action":
                started = time.monotonic()
                error = ""
                try:
                    ok = self.hand.action(arg, wait_done=True, timeout_s=12.0)
                except Exception as exc:
                    ok, error = False, f"{type(exc).__name__}: {exc}"
                self.action_done.emit(arg, bool(ok), int((time.monotonic() - started) * 1000), error)
            else:
                try:
                    self.health.emit(self.hand.ping())
                except Exception as exc:
                    self.health.emit({"data_healthy": False, "busy": False,
                                      "error": f"{type(exc).__name__}: {exc}"})


# ---------------------------------------------------------------- 画面
class VideoView(QWidget):
    """摄像头画面，顶部叠一条当前判断结果。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(640, 400)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._image: Optional[QImage] = None
        self._banner = "等待画面…"
        self._banner_color = MUTED

    def set_frame(self, frame: Optional[np.ndarray]) -> None:
        if frame is None:
            self._image = None
            self.update()
            return
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, channels = rgb.shape
        self._image = QImage(rgb.data, w, h, channels * w,
                             QImage.Format.Format_RGB888).copy()
        self.update()

    def set_banner(self, text: str, color: str = MUTED) -> None:
        if text != self._banner or color != self._banner_color:
            self._banner = text
            self._banner_color = color
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#2B2620"))

        if self._image is not None:
            iw, ih = self._image.width(), self._image.height()
            scale = min(self.width() / iw, self.height() / ih)
            dw, dh = iw * scale, ih * scale
            dx = (self.width() - dw) / 2.0
            dy = (self.height() - dh) / 2.0
            painter.drawImage(QRectF(dx, dy, dw, dh), self._image)

        # 顶部横幅
        bar = QRectF(0, 0, self.width(), 56)
        painter.fillRect(bar, QColor(0, 0, 0, 120))
        painter.setPen(QColor(self._banner_color))
        font = QFont()
        font.setPointSize(17)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(bar.adjusted(20, 0, -20, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         self._banner)

        # 取景框虚线，提示把玩具放在框里
        pen = QPen(QColor(255, 255, 255, 60), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        m = 40
        painter.drawRoundedRect(QRectF(m, m + 40, self.width() - 2 * m, self.height() - 2 * m - 40),
                                18, 18)


# ---------------------------------------------------------------- 卡片
def _card(title: str) -> tuple[QWidget, QVBoxLayout]:
    box = QWidget()
    box.setObjectName("card")
    box.setStyleSheet(
        f"QWidget#card{{background:{CARD};border:2px solid #EFE2CC;border-radius:18px;}}"
    )
    layout = QVBoxLayout(box)
    layout.setContentsMargins(18, 14, 18, 16)
    layout.setSpacing(6)
    label = QLabel(title)
    label.setStyleSheet(f"color:{MUTED};font-size:13px;letter-spacing:1px;")
    layout.addWidget(label)
    return box, layout


def _big(text: str, size: int = 26, color: str = INK) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:600;")
    return label


# ---------------------------------------------------------------- 主窗口
class DemoWindow(QMainWindow):
    STAGE_ACTIONS = ("greet", "wave", "vision")

    def __init__(self, config: dict, camera: LiveCamera, hand: Optional[HandClient],
                 grasp: Optional[GraspUnderstanding], logger: EventLog):
        super().__init__()
        self.config = config
        self.camera = camera
        self.hand = hand
        self.grasp = grasp
        self.logger = logger

        self.seconds = int(config.get("demo", {}).get("seconds", 180))
        self.step_s = float(config.get("demo", {}).get("step_s", 15))
        self.vision_every_s = float(config.get("demo", {}).get("vision_every_s", 5))

        self.session_start: Optional[float] = None
        self.phase = 0
        self.next_action_at = 0.0
        self.next_vision_at = 0.0
        self.last_result: Optional[GraspResult] = None
        self.last_result_at = 0.0
        self._vision_worker: Optional[VisionWorker] = None
        self._pending_act = False
        self.camera_ok = False
        self.hand_healthy = False
        self.hand_busy = False
        self.hand_connected = bool(getattr(hand, "available", False))

        self.setWindowTitle("联调演示 · 小宠物")
        self.resize(1280, 820)
        self.setStyleSheet(f"background:{BG};")

        self.video = VideoView(self)

        # 阶段提示
        stage_card, stage_layout = _card("现在请这样做")
        self.stage_title = _big("准备就绪", 30, ACCENT)
        self.stage_hint = _big("点下面的「开始联调」", 17, MUTED)
        self.stage_clock = QLabel("")
        self.stage_clock.setStyleSheet(f"color:{MUTED};font-size:15px;")
        stage_layout.addWidget(self.stage_title)
        stage_layout.addWidget(self.stage_hint)
        stage_layout.addWidget(self.stage_clock)

        # 视觉判断
        vision_card, vision_layout = _card("摄像头看到")
        self.vision_title = _big("—", 26)
        self.vision_detail = QLabel("")
        self.vision_detail.setWordWrap(True)
        self.vision_detail.setStyleSheet(f"color:{MUTED};font-size:14px;")
        vision_layout.addWidget(self.vision_title)
        vision_layout.addWidget(self.vision_detail)

        # 手部
        hand_card, hand_layout = _card("小手状态")
        self.hand_title = _big("检查中…", 20)
        self.hand_detail = QLabel("")
        self.hand_detail.setWordWrap(True)
        self.hand_detail.setStyleSheet(f"color:{MUTED};font-size:14px;")
        hand_layout.addWidget(self.hand_title)
        hand_layout.addWidget(self.hand_detail)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        for name, text in (("greet", "打招呼"), ("wave", "挥挥手"),
                           ("open_palm", "张开手"), ("rest", "复位")):
            button = QPushButton(text)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(
                f"QPushButton{{background:#FFFFFF;color:{INK};border:2px solid {ACCENT};"
                f"border-radius:12px;padding:9px 6px;font-size:14px;}}"
                f"QPushButton:pressed{{background:#FFE7B8;}}"
                f"QPushButton:disabled{{color:#C9BDAA;border-color:#EADFCB;}}"
            )
            button.clicked.connect(lambda _=False, n=name: self.run_action(n, manual=True))
            actions.addWidget(button)
        hand_layout.addLayout(actions)

        # 事件
        log_card, log_layout = _card("最近发生了什么")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(200)
        self.log_view.setStyleSheet(
            f"background:#FFFDF7;color:{INK};border:none;font-size:13px;"
            f"font-family:Menlo,Monaco,monospace;"
        )
        log_layout.addWidget(self.log_view)

        # 主按钮
        self.start_btn = QPushButton("开始联调")
        self.start_btn.setMinimumHeight(60)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setStyleSheet(
            f"QPushButton{{background:{ACCENT};color:#4A3B2A;border:none;border-radius:18px;"
            f"font-size:20px;font-weight:600;}}"
            f"QPushButton:pressed{{background:#D9A85F;}}"
        )
        self.start_btn.clicked.connect(self.toggle_session)

        side = QVBoxLayout()
        side.setSpacing(12)
        side.addWidget(stage_card)
        side.addWidget(vision_card)
        side.addWidget(hand_card)
        side.addWidget(log_card, stretch=1)
        side.addWidget(self.start_btn)

        side_box = QWidget()
        side_box.setLayout(side)
        side_box.setFixedWidth(400)

        root = QHBoxLayout()
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(16)
        root.addWidget(self.video, stretch=1)
        root.addWidget(side_box)
        container = QWidget()
        container.setLayout(root)
        self.setCentralWidget(container)

        # 线程
        self.hand_worker: Optional[HandWorker] = None
        if self.hand is not None:
            self.hand_worker = HandWorker(self.hand)
            self.hand_worker.action_done.connect(self._on_action_done)
            self.hand_worker.health.connect(self._on_health)
            self.hand_worker.start()

        # 计时器
        self._video_timer = QTimer(self)
        self._video_timer.setInterval(33)
        self._video_timer.timeout.connect(self._tick_video)
        self._video_timer.start()

        self._logic_timer = QTimer(self)
        self._logic_timer.setInterval(100)
        self._logic_timer.timeout.connect(self._tick_logic)
        self._logic_timer.start()

        self._health_timer = QTimer(self)
        self._health_timer.setInterval(2000)
        self._health_timer.timeout.connect(self._ping_hand)
        self._health_timer.start()

        self._start_camera()
        self._ping_hand()
        self._log("面板已启动")

    # ---------- 摄像头 ----------
    def _start_camera(self) -> None:
        if self.camera.open():
            self.camera_ok = True
            self._log("摄像头已就绪")
        else:
            self.camera_ok = False
            self._log("摄像头打不开：检查系统权限，或是否被别的程序占用")
            QTimer.singleShot(3000, self._start_camera)

    def _tick_video(self) -> None:
        frame = self.camera.read()
        if frame is not None:
            self.video.set_frame(frame)
            if not self.camera_ok:
                self.camera_ok = True
                self._log("摄像头画面恢复")

    # ---------- 视觉 ----------
    def request_vision(self, act: bool = False) -> None:
        """act=True 表示这次判断要驱动一个动作（联调的判定轮）。

        非判定轮只是刷新画面上的判断结果，不能顺手发动作，否则动作会多出来。
        """
        if self.grasp is None:
            return
        if self._vision_worker is not None and self._vision_worker.isRunning():
            return
        png = self.camera.snapshot_png()
        if png is None:
            return
        self._pending_act = bool(act)
        self._vision_worker = VisionWorker(self.grasp, png)
        self._vision_worker.result.connect(self._on_vision)
        self._vision_worker.start()

    def _on_vision(self, result) -> None:
        self._vision_worker = None
        act = self._pending_act
        self._pending_act = False
        if result is None:
            self.vision_title.setText("判断失败")
            self.vision_detail.setText("模型没有回应，稍后自动重试")
            self.video.set_banner("判断失败", BAD)
            self._log("视觉判断失败")
            return
        self.last_result = result
        self.last_result_at = time.monotonic()
        self._render_vision(result)
        if act and self.session_start is not None:
            # 联调的判定轮：看到手里有东西就挥手，空的就张手
            self.run_action("wave" if result.status == "holding" else "open_palm")

    def _render_vision(self, result: GraspResult) -> None:
        text = STATUS_TEXT.get(result.status, result.status)
        color = GOOD if result.status == "holding" else (INK if result.status == "empty" else MUTED)
        self.vision_title.setText(text)
        self.vision_title.setStyleSheet(f"color:{color};font-size:26px;font-weight:600;")
        self.vision_detail.setText(
            f"物品：{result.object_label or '—'}　把握 {result.confidence:.2f}"
        )
        banner = f"{text}　{result.object_label or ''}".strip()
        self.video.set_banner(banner, color if color != INK else "#F5EFE2")
        self._log(f"视觉判断：{text}（{result.object_label or '无'}，{result.confidence:.2f}）")

    # ---------- 手部 ----------
    def _ping_hand(self) -> None:
        if self.hand_worker is not None:
            self.hand_worker.ping_now()

    def _on_health(self, health: dict) -> None:
        self.hand_healthy = bool(health.get("data_healthy"))
        self.hand_busy = bool(health.get("busy"))
        self.hand_connected = self.hand_healthy or self.hand_connected
        if self.hand is None:
            self.hand_title.setText("未启用")
            self.hand_detail.setText("这次只测画面和判断")
            return
        if self.hand_healthy:
            self.hand_title.setText("小手已连接")
            self.hand_title.setStyleSheet(f"color:{GOOD};font-size:20px;font-weight:600;")
            self.hand_detail.setText("触觉正常" + ("，正在做动作" if self.hand_busy else "，等待指令"))
        else:
            self.hand_title.setText("小手没响应")
            self.hand_title.setStyleSheet(f"color:{BAD};font-size:20px;font-weight:600;")
            self.hand_detail.setText("触觉数据断流或手未上电，检查桥接服务和 CAN")

    def run_action(self, name: str, manual: bool = False) -> None:
        if self.hand_worker is None:
            self._log(f"跳过动作 {name}：没有启用小手")
            return
        if manual:
            self._log(f"手动发动作：{name}")
        self.hand_worker.submit(name)

    def _on_action_done(self, name: str, ok: bool, duration_ms: int, error: str) -> None:
        if ok:
            self._log(f"动作完成：{name}　{duration_ms} 毫秒")
        else:
            detail = f"（{error}）" if error else ""
            self._log(f"动作失败：{name}{detail}")

    # ---------- 联调流程 ----------
    def toggle_session(self) -> None:
        if self.session_start is None:
            self.begin_session()
        else:
            self.end_session("手动停止")

    def begin_session(self) -> None:
        problems = []
        if not self.camera_ok:
            problems.append("摄像头没画面")
        if self.hand is not None and not self.hand_healthy:
            problems.append("小手没响应")
        if self.grasp is None:
            problems.append("没配置语言服务")
        if problems:
            self.stage_title.setText("还不能开始")
            self.stage_hint.setText("先解决：" + "、".join(problems))
            self._log("开始被拦下：" + "、".join(problems))
            return

        self.session_start = time.monotonic()
        self.phase = 0
        self.next_action_at = 0.0
        self.next_vision_at = time.monotonic() + self.vision_every_s
        self.start_btn.setText("停止联调")
        self._log(f"联调开始，共 {self.seconds} 秒")
        self._render_stage(time.monotonic() - self.session_start)

    def end_session(self, reason: str) -> None:
        self.session_start = None
        self.start_btn.setText("开始联调")
        self.stage_title.setText("已结束")
        self.stage_title.setStyleSheet(f"color:{MUTED};font-size:30px;font-weight:600;")
        self.stage_hint.setText("可以点下面的按钮再手动试动作")
        self.stage_clock.setText("")
        self._log(f"联调结束：{reason}")
        self.run_action("rest")

    def _render_stage(self, elapsed: float) -> None:
        half = self.seconds / 2.0
        remain = max(0.0, self.seconds - elapsed)
        if elapsed < half:
            title = "第 1 步：把玩具拿在手里"
            hint = "举在胸前，正对摄像头，不用贴太近"
            color = GOOD
        else:
            title = "第 2 步：把玩具放下"
            hint = "空着手对着摄像头，让我们看看空手的样子"
            color = ACCENT
        self.stage_title.setText(title)
        self.stage_title.setStyleSheet(f"color:{color};font-size:30px;font-weight:600;")
        self.stage_hint.setText(hint)
        self.stage_clock.setText(f"还剩 {int(remain // 60)}:{int(remain % 60):02d}　"
                                 f"（共 {int(self.seconds)} 秒）")

    def _tick_logic(self) -> None:
        now = time.monotonic()
        if self.session_start is None:
            # 空闲时也持续看一眼，方便调摄像头
            if self.grasp is not None and now >= self.next_vision_at:
                self.next_vision_at = now + self.vision_every_s
                self.request_vision()
            return

        elapsed = now - self.session_start
        self._render_stage(elapsed)

        if elapsed >= self.seconds:
            self.end_session("跑完预设时长")
            return

        if now >= self.next_action_at:
            self.next_action_at = now + self.step_s
            if self.phase == 0:
                self.run_action("greet")
            elif self.phase % 2 == 1:
                self.run_action("wave")
            else:
                self.request_vision(act=True)
            self.phase += 1

        if now >= self.next_vision_at:
            self.next_vision_at = now + self.vision_every_s
            # 非动作轮也刷新判断，界面不会停在旧结果上
            if self.phase % 2 != 0:
                self.request_vision()

    # ---------- 杂项 ----------
    def _log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"{stamp}  {text}")

    def screenshot(self, path: str) -> bool:
        return self.grab().save(path)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._video_timer.stop()
        self._logic_timer.stop()
        self._health_timer.stop()
        if self._vision_worker is not None and self._vision_worker.isRunning():
            self._vision_worker.wait(3000)
        if self.hand_worker is not None:
            self.hand_worker.shutdown()
            self.hand_worker.wait(1500)
        if self.hand is not None:
            try:
                self.hand.close()
            except Exception:
                pass
        self.camera.close()
        super().closeEvent(event)


# ---------------------------------------------------------------- 启动
def build_window(config_path: str, no_hand: bool = False) -> DemoWindow:
    config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
    logger = EventLog(str(ROOT / "logs" / "demo_panel.jsonl"), echo=False)

    vision_cfg = config.get("vision", {})
    camera = LiveCamera(
        index=int(vision_cfg.get("camera_index", 0)),
        width=int(vision_cfg.get("capture_width", 1280)),
        height=int(vision_cfg.get("capture_height", 720)),
    )

    grasp: Optional[GraspUnderstanding] = None
    try:
        model_cfg = config.get("model", {})
        client = ModelClient(ModelConfig.from_env(
            base_url=model_cfg.get("base_url"),
            text_model=model_cfg.get("text_model", "gemini-3.8-flash"),
            vision_model=model_cfg.get("vision_model", "gemini-3.8-flash"),
        ))
        if client.available:
            grasp = GraspUnderstanding(
                client, threshold=float(vision_cfg.get("confidence_threshold", 0.6)),
                logger=logger,
            )
    except Exception:
        grasp = None

    hand: Optional[HandClient] = None
    hand_cfg = config.get("hand", {})
    if not no_hand and hand_cfg.get("enabled", True):
        hand = HandClient(
            hand_cfg.get("url", "ws://127.0.0.1:8765/hand"),
            timeout_s=float(hand_cfg.get("timeout_s", 2.0)),
            logger=logger,
        )
        hand.connect()

    return DemoWindow(config, camera, hand, grasp, logger)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--no-hand", action="store_true", help="只测画面，不连手")
    parser.add_argument("--shot", default="", help="截一张图后退出，用于自检")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setApplicationName("联调演示")
    window = build_window(args.config, no_hand=args.no_hand)
    window.show()

    if args.shot:
        def _save() -> None:
            ok = window.screenshot(args.shot)
            print("截图", "成功" if ok else "失败", args.shot)
            app.quit()
        QTimer.singleShot(2500, _save)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()

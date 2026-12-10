"""「你好朋友」最小最小原型：一个宠物、两个按钮、一个休息键。

运行：
    export ONEAPI_API_KEY=...
    ./run.sh

无密钥时自动使用固定模板，游戏照常运行。
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import threading
import time
from pathlib import Path

import yaml

try:
    import cv2
except Exception:  # 没有 opencv 时预览显示占位文字，游戏照常
    cv2 = None

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from event_log import EventLog
from game import GameStateMachine, State
from hand_client import MockHand, NullHand
from hand_worker import HandProxy, HandWorker
from listener import MicrophoneListener, XfyunIAT
from live_camera import LiveCamera
from model_client import ModelClient, ModelConfig
from pet_brain import PetBrain, SPEECH_LINES
from vision_grasp import GraspUnderstanding
from voice import VoiceService

ROOT = Path(__file__).resolve().parent
BG = "#FBF6EA"
INK = "#4A3B2A"
MUTED = "#9A8975"
ACCENT = "#E6B96A"

# 关窗时视觉线程可能还在等模型返回；先断开信号再等 2 秒，
# 仍未结束就把引用留在这里，避免窗口销毁时析构一个运行中的 QThread。
_LINGERING_THREADS = []


# ---------------------------------------------------------------- 宠物
class PetWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.phase = 0.0
        self.happy_started = 0.0
        self.happy_until = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def set_happy(self, duration_ms: int = 1200) -> None:
        now = time.monotonic()
        self.happy_started = now
        self.happy_until = now + duration_ms / 1000.0

    def _tick(self) -> None:
        self.phase += 0.07
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0 + 10
        now = time.monotonic()
        happy = now < self.happy_until
        scale = 1.0 + 0.015 * math.sin(self.phase)
        if happy:
            # 0.6 秒正弦包络：起落连续，不出现瞬间放大
            t = now - self.happy_started
            scale += 0.04 * math.sin(math.pi * min(1.0, t / 0.6))
        painter.translate(cx, cy)
        painter.scale(scale, scale)
        painter.translate(-cx, -cy)

        body = QColor("#F3C77B")
        outline = QColor("#D9A85F")
        dark = QColor(INK)

        # 耳朵
        painter.setBrush(body)
        painter.setPen(QPen(outline, 5))
        painter.drawEllipse(QRectF(cx - 155, cy - 195, 85, 95))
        painter.drawEllipse(QRectF(cx + 70, cy - 195, 85, 95))
        painter.setBrush(QColor("#F7DDA8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - 140, cy - 180, 55, 65))
        painter.drawEllipse(QRectF(cx + 85, cy - 180, 55, 65))

        # 脸
        painter.setBrush(body)
        painter.setPen(QPen(outline, 5))
        painter.drawEllipse(QRectF(cx - 145, cy - 125, 290, 250))

        # 眼睛
        painter.setBrush(dark)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx - 55, cy - 30), 13, 15)
        painter.drawEllipse(QPointF(cx + 55, cy - 30), 13, 15)

        # 腮红
        painter.setBrush(QColor(238, 150, 130, 90))
        painter.drawEllipse(QPointF(cx - 95, cy + 25), 26, 16)
        painter.drawEllipse(QPointF(cx + 95, cy + 25), 26, 16)

        # 嘴巴
        painter.setPen(QPen(dark, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if happy:
            painter.drawArc(QRectF(cx - 55, cy - 8, 110, 75), 200 * 16, 140 * 16)
        else:
            painter.drawArc(QRectF(cx - 38, cy + 5, 76, 50), 200 * 16, 140 * 16)


# ---------------------------------------------------------------- 摄像头预览
class CameraPreview(QWidget):
    """「看看」时的实时画面：能看见镜头里有什么，方便把玩具放进框里。"""

    def __init__(self, camera: LiveCamera, parent=None):
        super().__init__(parent)
        self.camera = camera
        self._frame = None
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)

    def start(self) -> None:
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()

    def _tick(self) -> None:
        frame = self.camera.read()
        if frame is not None:
            self._frame = frame
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#2B2620"))

        if self._frame is not None and cv2 is not None:
            mirrored = cv2.flip(self._frame, 1)  # 像照镜子，抬手往哪个方向一眼可见
            rgb = cv2.cvtColor(mirrored, cv2.COLOR_BGR2RGB)
            h, w, channels = rgb.shape
            image = QImage(rgb.data, w, h, channels * w, QImage.Format.Format_RGB888).copy()
            scale = min(self.width() / w, self.height() / h)
            dw, dh = w * scale, h * scale
            dx = (self.width() - dw) / 2.0
            dy = (self.height() - dh) / 2.0
            painter.drawImage(QRectF(dx, dy, dw, dh), image)

            pen = QPen(QColor(255, 255, 255, 160), 3, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            m = 48
            painter.drawRoundedRect(
                QRectF(m, m + 44, self.width() - 2 * m, self.height() - 2 * m - 44), 20, 20)
        else:
            painter.setPen(QColor("#F5EFE2"))
            font = QFont()
            font.setPointSize(20)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "摄像头没有画面")

        bar = QRectF(0, 0, self.width(), 56)
        painter.fillRect(bar, QColor(0, 0, 0, 130))
        painter.setPen(QColor("#F5EFE2"))
        font = QFont()
        font.setPointSize(18)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(bar.adjusted(20, 0, -20, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         "把玩具放进框里")


# ---------------------------------------------------------------- 视觉抓取
class GraspWorker(QThread):
    result = Signal(str, str, str, str)  # status, label, line, error

    def __init__(self, camera: CameraService, grasp: GraspUnderstanding, brain: PetBrain, logger):
        super().__init__()
        self.camera = camera
        self.grasp = grasp
        self.brain = brain
        self.logger = logger

    def run(self) -> None:
        # 任何异常都必须落回 uncertain，否则状态机会永远卡在 GRASP
        try:
            image = self.camera.snapshot_png()
            if not image:
                raise RuntimeError("camera_no_frame")
            result = self.grasp.analyze(image)
        except Exception as exc:
            self.result.emit("uncertain", "", "没看清", str(exc))
            return
        line = ""
        if result.status == "holding":
            line = self.brain.grasp_line(result.object_label)
        self.result.emit(result.status, result.object_label, line, "")


class SpeechBridge(QObject):
    """麦克风线程到界面线程的桥：识别文本只在这里跨一次线程。"""

    heard = Signal(str)


# ---------------------------------------------------------------- 主窗口
class GameWindow(QMainWindow):
    def __init__(self, sm: GameStateMachine, brain: PetBrain, hand, logger,
                 camera: CameraService, grasp: GraspUnderstanding,
                 hand_required: bool = False,
                 invite_hold_ms: int = 1200, response_hold_ms: int = 2500,
                 soft_timeout_ms: int = 15000, grasp_timeout_ms: int = 20000,
                 worker: "HandWorker | None" = None, voice: "VoiceService | None" = None,
                 listener: "MicrophoneListener | None" = None,
                 hint_delay_ms: int = 8000):
        super().__init__()
        self.sm = sm
        self.brain = brain
        self.hand = hand
        self.logger = logger
        self.camera = camera
        self.grasp = grasp
        self.voice = voice
        self.listener = listener
        self.hint_delay_ms = hint_delay_ms
        self.mic_state = "听" if listener is not None else "关"
        self.hand_required = hand_required
        self.worker = worker
        self.camera_state = "待检"
        self._grasp_worker = None
        self._grasp_token = 0
        self.invite_hold_ms = invite_hold_ms
        self.response_hold_ms = response_hold_ms
        self.soft_timeout_ms = soft_timeout_ms
        self.grasp_timeout_ms = grasp_timeout_ms

        self.setWindowTitle("小宠物 · 你好朋友")
        self.resize(1100, 780)
        self.setStyleSheet(f"background:{BG};")

        self.pet = PetWidget(self)
        self.preview = CameraPreview(camera, self)
        self.center = QStackedWidget(self)
        self.center.addWidget(self.pet)
        self.center.addWidget(self.preview)
        self.line_label = QLabel("", self)
        self.line_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.line_label.setWordWrap(True)
        self.line_label.setStyleSheet(f"color:{INK};font-size:32px;font-weight:600;")

        self.hello_btn = self._make_button("你好")
        self.look_btn = self._make_button("看看")
        self.replay_btn = self._make_button("再玩一次")
        self.replay_btn.hide()
        self.hello_btn.clicked.connect(self.sm.hello)
        self.look_btn.clicked.connect(self.sm.look)
        self.replay_btn.clicked.connect(self.sm.replay)

        choices = QHBoxLayout()
        choices.setSpacing(40)
        choices.addStretch(1)
        choices.addWidget(self.hello_btn)
        choices.addWidget(self.look_btn)
        choices.addStretch(1)

        self.rest_btn = QPushButton("休息", self)
        self.rest_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rest_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{MUTED};border:2px solid #D8C9B5;"
            f"border-radius:18px;font-size:18px;padding:8px 22px;}}"
            f"QPushButton:pressed{{background:#EFE5D2;}}"
        )
        self.rest_btn.clicked.connect(lambda: self.sm.rest("child"))

        self.status = QLabel("", self)
        self.status.setStyleSheet(f"color:{MUTED};font-size:12px;")

        top = QHBoxLayout()
        top.addWidget(self.status)
        top.addStretch(1)
        top.addWidget(self.rest_btn)

        root = QVBoxLayout()
        root.setContentsMargins(28, 18, 28, 18)
        root.setSpacing(8)
        root.addLayout(top)
        root.addWidget(self.center, stretch=5)
        root.addWidget(self.line_label, stretch=1)
        root.addLayout(choices)
        root.addWidget(self.replay_btn, alignment=Qt.AlignmentFlag.AlignCenter)
        container = QWidget(self)
        container.setLayout(root)
        self.setCentralWidget(container)

        shortcut = QShortcut(QKeySequence("Escape"), self)
        shortcut.activated.connect(lambda: self.sm.rest("adult"))

        self._invite_timer = self._single_timer(self._on_invite_done)
        self._hold_timer = self._single_timer(self.sm.response_done)
        self._soft_timer = self._single_timer(self.sm.soft_timeout)
        self._grasp_timer = self._single_timer(self._on_grasp_timeout)
        self._hint_timer = self._single_timer(self._on_hint_timeout)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

        self._brain_timer = QTimer(self)
        self._brain_timer.setInterval(500)
        self._brain_timer.timeout.connect(self._maybe_upgrade_invite)
        self._brain_timer.start()

        self._refresh_status()

    # ---------- 构建 ----------
    def _make_button(self, text: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumSize(230, 130)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        button.setStyleSheet(
            f"QPushButton{{background:#FFF9EC;color:{INK};border:5px solid {ACCENT};"
            f"border-radius:32px;font-size:34px;font-weight:600;padding:14px 40px;}}"
            f"QPushButton:pressed{{background:#FFE7B8;}}"
            f"QPushButton:disabled{{color:#C9BDAA;border-color:#EADFCB;}}"
        )
        return button

    def _single_timer(self, callback) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        return timer

    # ---------- 状态 ----------
    def on_state(self, state: State) -> None:
        for timer in (self._invite_timer, self._hold_timer, self._soft_timer,
                      self._grasp_timer, self._hint_timer):
            timer.stop()
        # 默认看宠物；只有「看看」时才切到摄像头画面
        self.preview.stop()
        self.center.setCurrentWidget(self.pet)
        self.hello_btn.show()
        self.look_btn.show()
        self.replay_btn.hide()
        self.hello_btn.setEnabled(True)
        self.look_btn.setEnabled(True)

        if state is State.INVITE:
            self.hello_btn.hide()
            self.look_btn.hide()
            self._invite_timer.start(self.invite_hold_ms)
        elif state is State.WAIT:
            self._soft_timer.start(self.soft_timeout_ms)
            self._hint_timer.start(self.hint_delay_ms)
        elif state in (State.HELLO, State.LOOK):
            self.hello_btn.hide()
            self.look_btn.hide()
            self.pet.set_happy()
            self._hold_timer.start(self.response_hold_ms)
        elif state is State.GRASP:
            self.hello_btn.hide()
            self.look_btn.hide()
            self.center.setCurrentWidget(self.preview)
            self.preview.start()
            self._start_grasp_worker()
        elif state is State.SOFT_WAIT:
            self.hello_btn.hide()
        elif state is State.REST:
            self.hello_btn.hide()
            self.look_btn.hide()
            self.replay_btn.show()
            if self.voice is not None:
                self.voice.stop()  # 休息立刻静音，不把话说一半
        self._refresh_status()

    def on_line(self, line: str) -> None:
        # 屏幕只负责显示短句；读出来的是完整的口语版，在 on_speak 里播
        self.line_label.setText(line)

    def _on_invite_done(self) -> None:
        self.sm.invite_done()

    def _maybe_upgrade_invite(self) -> None:
        if not self.brain.client.available:
            self._brain_timer.stop()
            return
        if self.sm.state in (State.INVITE, State.WAIT):
            if self.sm.upgrade_current_line("invite"):
                self._brain_timer.stop()

    def _start_grasp_worker(self) -> None:
        if self._grasp_worker is not None and self._grasp_worker.isRunning():
            return
        self._grasp_token += 1
        token = self._grasp_token
        worker = GraspWorker(self.camera, self.grasp, self.brain, self.logger)
        worker.result.connect(
            lambda status, label, line, error: self._on_grasp_result(token, status, label, line, error)
        )
        self._grasp_worker = worker
        worker.start()
        self._grasp_timer.start(self.grasp_timeout_ms)

    def _on_grasp_result(self, token: int, status: str, label: str, line: str, error: str) -> None:
        if token != self._grasp_token:
            return  # 迟到的结果，已经超时处理过，丢弃
        self._grasp_timer.stop()
        self.camera_state = "不可用" if error else "就绪"
        if error:
            self.logger.log("camera_error", error=error)
            line = line or "没看清"
        self.sm.grasp_result(status, label, line)
        self._grasp_worker = None

    def _on_grasp_timeout(self) -> None:
        if self.sm.state is not State.GRASP:
            return
        self._grasp_token += 1  # 让还在跑的结果失效
        self.logger.log("grasp_timeout", timeout_ms=self.grasp_timeout_ms)
        self.sm.grasp_result("uncertain", "", "没看清")

    def on_speech(self, text: str) -> None:
        """麦克风识别到的文本（已在主线程）：交给状态机，认不出就算了。"""
        self.sm.on_speech(text)

    def _on_hint_timeout(self) -> None:
        self.sm.hint()

    def begin(self) -> None:
        """窗口显示后启动游戏：手部在后台连接，绝不阻塞首屏。"""
        if getattr(self, "_begun", False):
            return
        self._begun = True
        if self.worker is not None:
            self.worker.start()
        self.sm.start()

    def _refresh_status(self) -> None:
        hand = "已连接" if getattr(self.hand, "available", False) else "未连接"
        model = "就绪" if (self.brain.ready and self.brain.client.available) else "模板"
        voice = "关"
        if self.voice is not None:
            voice = {"xfyun": "讯飞", "system": "系统语音"}.get(self.voice.provider, "关")
        self.status.setText(
            f"手部 {hand}（可选） · 摄像头 {self.camera_state} · 语言 {model}"
            f" · 配音 {voice} · 麦克风 {self.mic_state}"
        )

    def screenshot(self, path: str) -> bool:
        return self.grab().save(path)

    def closeEvent(self, event) -> None:  # noqa: N802
        for timer in (self._invite_timer, self._hold_timer, self._soft_timer,
                      self._grasp_timer, self._status_timer, self._brain_timer):
            timer.stop()
        if self.worker is not None:
            self.worker.shutdown()
            self.worker.wait(1500)
        if self.voice is not None:
            self.voice.close()
        if self.listener is not None:
            self.listener.stop()
            self.listener.join(timeout=1.5)
        grasp = self._grasp_worker
        if grasp is not None:
            self._grasp_worker = None
            try:
                grasp.result.disconnect()
            except Exception:
                pass
            grasp.blockSignals(True)
            if grasp.isRunning():
                grasp.wait(2000)
                if grasp.isRunning():
                    _LINGERING_THREADS.append(grasp)
        self.preview.stop()
        if self.camera is not None and hasattr(self.camera, "close"):
            try:
                self.camera.close()
            except Exception:
                pass
        super().closeEvent(event)


# ---------------------------------------------------------------- 启动
def build_window(config_path: str, mock_hand: bool = False,
                 camera_override=None, grasp_override=None,
                 voice_override=None) -> GameWindow:
    config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
    log_cfg = config.get("logging", {})
    logger = EventLog(log_cfg.get("path", "logs/events.jsonl"), echo=bool(log_cfg.get("echo", False)))

    model_cfg = config.get("model", {})
    mcfg = ModelConfig.from_env(
        base_url=model_cfg.get("base_url"),
        text_model=model_cfg.get("text_model", "gemini-3.8-flash"),
        vision_model=model_cfg.get("vision_model", "gemini-3.8-flash"),
        timeout_s=float(model_cfg.get("timeout_s", 20)),
        max_tokens=int(model_cfg.get("max_tokens", 96)),
    )
    client = ModelClient(mcfg)
    brain = PetBrain(client, logger)
    brain.warmup()

    hand_cfg = config.get("hand", {})
    worker = None
    if mock_hand:
        hand = MockHand(logger)  # 测试用：同步直通，便于断言动作序列
    elif hand_cfg.get("enabled", True):
        worker = HandWorker(
            hand_cfg.get("url", "ws://127.0.0.1:8765/hand"),
            timeout_s=float(hand_cfg.get("timeout_s", 1.0)),
            logger=logger,
        )
        hand = HandProxy(worker)
    else:
        hand = NullHand()

    vision_cfg = config.get("vision", {})
    camera = camera_override or LiveCamera(
        index=int(vision_cfg.get("camera_index", 0)),
        width=int(vision_cfg.get("capture_width", 1280)),
        height=int(vision_cfg.get("capture_height", 720)),
    )
    if camera_override is None and not camera.open():
        logger.log("camera_error", error="camera_open_failed")
    grasp = grasp_override or GraspUnderstanding(
        client,
        threshold=float(vision_cfg.get("confidence_threshold", 0.6)),
        logger=logger,
    )
    hand_required = bool(hand_cfg.get("required", False))
    vision_enabled = bool(vision_cfg.get("enabled", True))

    voice_cfg = config.get("voice", {})
    voice = voice_override
    if voice is None and voice_cfg.get("enabled", True):
        voice = VoiceService(voice_cfg, logger=logger)
    if voice is not None:
        # 固定台词先合成进缓存；第一次点按钮就不用等在线合成。
        fixed_lines = list(dict.fromkeys(
            list(SPEECH_LINES.values()) + ["没看清", "没看到东西", "手里有东西"]
        ))
        threading.Thread(target=voice.prefetch, args=(fixed_lines,),
                         name="voice-prefetch", daemon=True).start()

    # 麦克风听孩子说话：识别到「你好/看看/休息」就触发对应动作
    vi_cfg = config.get("voice_input", {})
    listener = None
    speech_bridge = None
    if vi_cfg.get("enabled", True):
        iat = XfyunIAT(
            app_id=str(vi_cfg.get("app_id", "") or os.environ.get("XFYUN_APP_ID", "")),
            api_key=str(vi_cfg.get("api_key", "") or os.environ.get("XFYUN_API_KEY", "")),
            api_secret=str(vi_cfg.get("api_secret", "") or os.environ.get("XFYUN_API_SECRET", "")),
            timeout_s=float(vi_cfg.get("timeout_s", 8)),
            logger=logger,
        )
        if iat.configured:
            speech_bridge = SpeechBridge()
            listener = MicrophoneListener(
                iat,
                speech_bridge.heard.emit,
                logger=logger,
                threshold=int(vi_cfg.get("threshold", 800)),
                cooldown_s=float(vi_cfg.get("cooldown_s", 3)),
                busy_check=lambda: voice is not None and voice.is_speaking,
            )

    game_cfg = config.get("game", {})
    holder = {}

    def on_state(state: State) -> None:
        window = holder.get("window")
        if window is not None:
            window.on_state(state)

    def on_line(line: str) -> None:
        window = holder.get("window")
        if window is not None:
            window.on_line(line)

    def on_speak(text: str) -> None:
        if voice is not None:
            voice.speak(text)

    sm = GameStateMachine(hand, brain, logger, on_state=on_state, on_line=on_line,
                          on_speak=on_speak,
                          hand_required=hand_required, vision_enabled=vision_enabled)
    window = GameWindow(
        sm, brain, hand, logger, camera, grasp,
        hand_required=hand_required,
        invite_hold_ms=int(game_cfg.get("invite_hold_ms", 1200)),
        response_hold_ms=int(game_cfg.get("response_hold_ms", 2500)),
        soft_timeout_ms=int(game_cfg.get("soft_timeout_ms", 15000)),
        grasp_timeout_ms=int(game_cfg.get("grasp_timeout_ms", 20000)),
        worker=worker,
        voice=voice,
        listener=listener,
        hint_delay_ms=int(game_cfg.get("hint_delay_ms", 8000)),
    )
    if listener is not None and speech_bridge is not None:
        speech_bridge.heard.connect(window.on_speech)
        window._speech_bridge = speech_bridge  # 保持引用，避免信号源被提前回收
        listener.start()
    app_cfg = config.get("app", {})
    window.setWindowTitle(str(app_cfg.get("title", "小宠物 · 你好朋友")))
    window.start_fullscreen = bool(app_cfg.get("fullscreen", False))
    holder["window"] = window
    return window


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--mock-hand", action="store_true", help="不连接真实手部服务")
    parser.add_argument("--fullscreen", action="store_true")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setApplicationName("小宠物 · 你好朋友")
    window = build_window(args.config, mock_hand=args.mock_hand)
    if args.fullscreen or getattr(window, "start_fullscreen", False):
        window.showFullScreen()
    else:
        window.show()
    # 先出画面，再启动游戏；手部在后台线程连接，不占用首屏
    QTimer.singleShot(0, window.begin)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

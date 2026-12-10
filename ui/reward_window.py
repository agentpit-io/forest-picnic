"""G01 奖励游戏窗口：三张大按钮 + 双方手势卡 + 固定沟通栏。

与六阶段一致的布局与低刺激风格；不强迫语音/眼神/动作，触摸永远可用。
窗口只发信号，不包含游戏规则。
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.reward_game import (
    END_LINE,
    INTRO_LINE,
    READY_LINE,
    UNKNOWN_LINE,
    RoundOutcome,
)
from services.rps_classifier import GESTURE_NAMES, PAPER, ROCK, SCISSORS
from ui.camera_host import CameraPreviewHost
from ui.reward_scene import BG, INK, MUTED, GREEN, RewardScene

GESTURE_BUTTONS = (
    (ROCK, "石头", "✊"),
    (SCISSORS, "剪刀", "✌"),
    (PAPER, "布", "✋"),
)


class RewardWindow(QMainWindow):
    gesture_selected = Signal(str)
    action_requested = Signal(str)
    mute_requested = Signal(bool)
    clear_log_requested = Signal()

    def __init__(self, config: dict, events,
                 close_callback: Optional[Callable] = None,
                 reduce_motion: bool = False):
        super().__init__()
        self.cfg = config or {}
        self.events = events
        self.close_callback = close_callback
        self.reduce_motion = bool(reduce_motion)
        self._muted = False
        self._closed = False
        self._status_provider: Optional[Callable[[], dict]] = None
        self._subtitle_default_style = (
            f"color:{INK};font-size:34px;font-weight:600;")

        app_cfg = self.cfg.get("app", {}) or {}
        self.setWindowTitle(str(app_cfg.get(
            "title", "森林小伙伴 · 彩虹野餐")) + " · 猜拳大挑战")
        self.setMinimumSize(1000, 720)
        self.setMaximumWidth(1100)
        self.resize(1100, 800)
        self.setStyleSheet(
            f"QMainWindow{{background:{BG};}} QWidget{{background:{BG};}}")
        self._build_ui()
        self._build_shortcuts()

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

    # ------------------------------------------------------------ 构建
    def _build_ui(self) -> None:
        self.scene = RewardScene(self)
        self.scene.set_reduce_motion(self.reduce_motion)
        self.camera_host = CameraPreviewHost(self, self.scene)

        self.title_label = QLabel("猜拳大挑战", self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet(
            f"color:{INK};font-size:32px;font-weight:700;")

        self.rules_label = QLabel(
            "石头赢剪刀 · 剪刀赢布 · 布赢石头；每回合都有一颗星。", self)
        self.rules_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rules_label.setWordWrap(True)
        self.rules_label.setStyleSheet(
            f"color:{MUTED};font-size:16px;font-weight:500;")

        self.subtitle_label = QLabel("", self)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setMinimumHeight(54)
        self.subtitle_label.setStyleSheet(self._subtitle_default_style)

        self.input_hint_label = QLabel("", self)
        self.input_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.input_hint_label.setStyleSheet(f"color:{MUTED};font-size:18px;")

        self.gesture_row = QWidget(self)
        row = QHBoxLayout(self.gesture_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)
        row.addStretch(1)
        self.gesture_buttons = {}
        for gesture, text, icon in GESTURE_BUTTONS:
            button = QPushButton(f"{icon}\n{text}", self.gesture_row)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumSize(220, 130)
            button.setStyleSheet(
                "QPushButton{background:#FFF9EC;color:#4A3B2A;"
                "border:5px solid #E6B96A;border-radius:28px;"
                "font-size:34px;font-weight:700;padding:8px 18px;}"
                "QPushButton:hover{background:#FFF1C9;}"
                "QPushButton:pressed{background:#FFE7B8;}"
                "QPushButton:disabled{color:#B9AC98;border-color:#E4D7C4;"
                "background:#F7F1E6;}"
            )
            button.clicked.connect(
                lambda _checked=False, g=gesture: self.gesture_selected.emit(g))
            row.addWidget(button)
            self.gesture_buttons[gesture] = button
        row.addStretch(1)

        self.comm_widget = QWidget(self)
        comm = QHBoxLayout(self.comm_widget)
        comm.setContentsMargins(0, 0, 0, 0)
        comm.setSpacing(14)
        comm.addStretch(1)
        self.help_btn = self._comm_button("帮助", "help")
        self.no_btn = self._comm_button("不要", "no")
        self.rest_btn = self._comm_button("休息", "rest")
        self.stop_btn = self._comm_button("停止", "stop")
        for button in (self.help_btn, self.no_btn, self.rest_btn, self.stop_btn):
            comm.addWidget(button)
        comm.addStretch(1)

        self.status_label = QLabel("", self)
        self.status_label.setStyleSheet(f"color:{MUTED};font-size:12px;")
        self.mute_btn = self._small_button("静音")
        self.mute_btn.clicked.connect(self._on_mute_clicked)
        self.log_btn = self._small_button("日志")
        self.log_btn.clicked.connect(self.show_log_dialog)

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.status_label)
        top.addStretch(1)
        top.addWidget(self.mute_btn)
        top.addWidget(self.log_btn)

        self.start_btn = QPushButton("开始玩", self)
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setMinimumSize(300, 84)
        self.start_btn.setStyleSheet(
            "QPushButton{background:#EAF3E4;color:#4A6B4D;"
            "border:4px solid #9DBE96;border-radius:26px;"
            "font-size:32px;font-weight:700;padding:8px 30px;}"
            "QPushButton:hover{background:#DFF0D6;}"
            "QPushButton:pressed{background:#D3E8C8;}"
        )
        self.start_btn.clicked.connect(
            lambda: self.action_requested.emit("start"))

        self.end_btn = self._tool_button("结束")
        self.end_btn.clicked.connect(lambda: self.action_requested.emit("end"))
        self.planet_btn = self._tool_button("回到星球")
        self.planet_btn.setToolTip("回到总目录，选择第 1-6 关")
        self.planet_btn.clicked.connect(
            lambda: self.action_requested.emit("planet"))
        self.planet_btn.hide()
        self.resume_btn = self._tool_button("继续")
        self.resume_btn.clicked.connect(
            lambda: self.action_requested.emit("resume"))
        self.resume_btn.hide()
        self.end_btn.hide()

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.start_btn)
        bottom.addWidget(self.resume_btn)
        bottom.addWidget(self.end_btn)
        bottom.addWidget(self.planet_btn)
        bottom.addStretch(1)

        root = QVBoxLayout()
        root.setContentsMargins(26, 12, 26, 12)
        root.setSpacing(8)
        root.addLayout(top)
        root.addWidget(self.scene, stretch=6)
        root.addWidget(self.title_label)
        root.addWidget(self.rules_label)
        root.addWidget(self.subtitle_label)
        root.addWidget(self.input_hint_label)
        root.addWidget(self.gesture_row)
        root.addWidget(self.comm_widget)
        root.addLayout(bottom)
        container = QWidget(self)
        container.setLayout(root)
        self.setCentralWidget(container)

        self._set_gesture_enabled(False)
        self._set_comm_enabled(False)

    def _build_shortcuts(self) -> None:
        for key, gesture in (("1", ROCK), ("2", SCISSORS), ("3", PAPER)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(
                lambda g=gesture: self._key_gesture(g))
        help_sc = QShortcut(QKeySequence("H"), self)
        help_sc.activated.connect(
            lambda: self.action_requested.emit("help"))
        stop = QShortcut(QKeySequence("Escape"), self)
        stop.activated.connect(lambda: self.action_requested.emit("stop"))

    def _key_gesture(self, gesture: str) -> None:
        if self.gesture_buttons.get(gesture) is not None \
                and self.gesture_buttons[gesture].isEnabled():
            self.gesture_selected.emit(gesture)

    # ------------------------------------------------------------ 样式
    def _small_button(self, text: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(
            f"QPushButton{{background:transparent;color:{MUTED};"
            "border:1px solid #D8C9B5;border-radius:12px;"
            "font-size:13px;padding:4px 12px;}"
            "QPushButton:hover{background:#F3EADB;}"
            "QPushButton:pressed{background:#EFE5D2;}"
        )
        return button

    def _comm_button(self, text: str, action: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumSize(132, 62)
        button.setStyleSheet(
            "QPushButton{background:#F3F8EE;color:#4A6B4D;"
            "border:3px solid #9DBE96;border-radius:22px;"
            "font-size:24px;font-weight:600;padding:4px 18px;}"
            "QPushButton:hover{background:#EAF3E4;}"
            "QPushButton:pressed{background:#DCEBD2;}"
            "QPushButton:disabled{color:#B7C4B0;border-color:#DCE6D6;"
            "background:#F6F8F3;}"
        )
        button.clicked.connect(
            lambda _checked=False, a=action: self.action_requested.emit(a))
        return button

    def _tool_button(self, text: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(
            f"QPushButton{{background:transparent;color:{MUTED};"
            "border:2px solid #D8C9B5;border-radius:18px;"
            "font-size:18px;padding:7px 20px;}"
            "QPushButton:hover{background:#F3EADB;}"
            "QPushButton:pressed{background:#EFE5D2;}"
        )
        return button

    # ------------------------------------------------------------ 渲染
    def show_intro(self) -> None:
        self.title_label.setText("猜拳大挑战")
        self.title_label.show()
        self.subtitle_label.setText(INTRO_LINE)
        self.subtitle_label.setStyleSheet(self._subtitle_default_style)
        self.input_hint_label.setText("石头、剪刀、布，我们一起玩。")
        self.scene.set_state("INTRO", child=None, show_robot=False,
                             stars=0)
        self._set_gesture_enabled(False)
        self._set_comm_enabled(True)
        self.start_btn.show()
        self.end_btn.hide()
        self.resume_btn.hide()
        self.planet_btn.hide()

    def show_demo(self, gesture: str) -> None:
        self.subtitle_label.setText(
            f"这是{GESTURE_NAMES.get(gesture, '')}。")
        self.scene.set_state("DEMO", child=gesture, show_robot=False,
                             stars=self.scene.stars)
        self._set_gesture_enabled(False)
        self.start_btn.show()

    def show_ready(self, countdown: int, hint: str = "") -> None:
        self.subtitle_label.setText(READY_LINE)
        self.input_hint_label.setText(hint or "准备好了吗？")
        self.scene.set_state("READY", child=None,
                             countdown=countdown if countdown > 0 else None,
                             stars=self.scene.stars)
        self._set_gesture_enabled(False)
        self._set_comm_enabled(True)
        self.start_btn.hide()
        self.end_btn.show()
        self.resume_btn.hide()

    def show_capture(self, camera_mode: bool, hint: str = "") -> None:
        self.subtitle_label.setText("轮到你啦。")
        if camera_mode:
            self.input_hint_label.setText(
                hint or "对着镜头做手势，也可以点下面的按钮。")
        else:
            self.input_hint_label.setText(
                hint or "我们用按钮玩，点一个就好。")
        self.scene.set_state("CAPTURE", child=None, countdown=None,
                             stars=self.scene.stars)
        self._set_gesture_enabled(True)
        self._set_comm_enabled(True)
        self.start_btn.hide()
        self.end_btn.show()
        self.resume_btn.hide()

    def show_watching(self) -> None:
        self.subtitle_label.setText("我正在看你的手势。")

    def show_unknown(self) -> None:
        self.subtitle_label.setText(UNKNOWN_LINE)
        self.scene.set_state("CAPTURE", child=None, countdown=None,
                             stars=self.scene.stars)
        self._set_gesture_enabled(True)

    def show_result(self, outcome: RoundOutcome) -> None:
        self.subtitle_label.setText(outcome.subtitle)
        self.input_hint_label.setText("")
        self.scene.set_state(
            "RESULT", child=outcome.child, robot=outcome.robot,
            result_line=outcome.line, stars=outcome.round_no,
            show_robot=True)
        self._set_gesture_enabled(False)
        self._set_comm_enabled(True)
        self.start_btn.hide()
        self.end_btn.show()
        self.resume_btn.hide()

    def show_rest(self) -> None:
        self.subtitle_label.setText("休息一下，慢慢来。")
        self.input_hint_label.setText("想继续时，点「继续」。")
        self._set_gesture_enabled(False)
        self._set_comm_enabled(True)
        self.start_btn.hide()
        self.end_btn.show()
        self.resume_btn.show()

    def show_help(self, text: str) -> None:
        self.subtitle_label.setText(text)

    def restore_subtitle(self, text: str) -> None:
        if text:
            self.subtitle_label.setText(text)

    def show_end(self) -> None:
        self.subtitle_label.setText(END_LINE)
        self.input_hint_label.setText("谢谢你和我玩。")
        self._set_gesture_enabled(False)
        self._set_comm_enabled(False)
        self.start_btn.hide()
        self.end_btn.hide()
        self.resume_btn.hide()
        self.planet_btn.show()

    def _set_gesture_enabled(self, enabled: bool) -> None:
        for button in self.gesture_buttons.values():
            button.setEnabled(bool(enabled))

    def _set_comm_enabled(self, enabled: bool) -> None:
        for button in (self.help_btn, self.no_btn,
                       self.rest_btn, self.stop_btn):
            button.setEnabled(bool(enabled))

    def refresh_status(self) -> None:
        self._refresh_status()

    # ------------------------------------------------------------ 成人入口
    def set_camera_preview_provider(
            self, provider: Optional[Callable[[], dict]]) -> None:
        """接入右上角实时摄像头预览；传 None 关闭。"""
        self.camera_host.set_provider(provider)

    def set_status_provider(self, provider: Callable[[], dict]) -> None:
        self._status_provider = provider
        self._refresh_status()

    def _refresh_status(self, status: Optional[dict] = None) -> None:
        if status is None and self._status_provider is not None:
            try:
                status = self._status_provider()
            except Exception:
                status = None
        if not status:
            return
        self.status_label.setText(
            f"手部 {status.get('hand', '—')}（可选） · "
            f"配音 {status.get('voice', '—')} · "
            f"摄像头 {status.get('camera', '—')} · "
            f"{status.get('state', '')}"
        )

    def show_log_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("成人 · 事件日志")
        dialog.resize(780, 540)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(dialog)
        text.setReadOnly(True)
        text.setStyleSheet("font-family:monospace;font-size:12px;")
        text.setPlainText(self.events.as_text(300))
        layout.addWidget(text)
        row = QHBoxLayout()
        hint = QLabel("只记录手势/选择/回合结果，不含画面或录音。", dialog)
        hint.setStyleSheet(f"color:{MUTED};font-size:12px;")
        row.addWidget(hint)
        row.addStretch(1)
        clear_btn = QPushButton("清空日志", dialog)
        close_btn = QPushButton("关闭", dialog)
        row.addWidget(clear_btn)
        row.addWidget(close_btn)
        layout.addLayout(row)

        def do_clear():
            answer = QMessageBox.question(
                dialog, "清空日志",
                "清空本机事件日志？截图和配音缓存不会删除。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.clear_log_requested.emit()
                text.setPlainText(self.events.as_text(300))

        clear_btn.clicked.connect(do_clear)
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()

    # ------------------------------------------------------------ 其他
    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.mute_btn.setText("取消静音" if self._muted else "静音")

    def _on_mute_clicked(self) -> None:
        muted = not self._muted
        self.set_muted(muted)
        self.mute_requested.emit(muted)

    def screenshot(self, path: str) -> bool:
        target = self.centralWidget() or self
        return bool(target.grab().save(path))

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._closed:
            self._closed = True
            self._status_timer.stop()
            if self.close_callback is not None:
                try:
                    self.close_callback()
                except Exception:
                    pass
        super().closeEvent(event)

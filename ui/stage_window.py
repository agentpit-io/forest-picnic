"""阶段三~六共用窗口：与第二幕一致的稳定布局。

- 主场景区（森林地图 / 野餐布 / 心情 / 完整野餐）；
- 2–4 张大图卡（≥220×130，文字 32px），帮助态放大主卡；
- 固定沟通栏：帮助 / 不要 / 休息 / 停止，始终底部可达；
- 字幕区、可重播（再说一次）、成人入口（静音、日志、回到开始）。

不新增重型依赖，全部 QPainter 程序绘制。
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

from ui.adventure_scene import AdventureScene
from ui.camera_host import CameraPreviewHost
from ui.cards import ChoicePanel, GAME_ORDER

BG = "#FBF6EA"
INK = "#4A3B2A"
MUTED = "#9A8975"
ACCENT = "#E6B96A"
GREEN = "#5F8A63"


class GameStageWindow(QMainWindow):
    choice_selected = Signal(str)
    action_requested = Signal(str)
    mic_pressed = Signal()
    mic_released = Signal()
    mute_requested = Signal(bool)
    clear_log_requested = Signal()
    asr_ready = Signal(object)
    vision_ready = Signal(object)
    directory_requested = Signal()

    def __init__(self, config: dict, events, stage_id: str = "S3",
                 title: str = "", close_callback: Optional[Callable] = None,
                 reduce_motion: bool = False):
        super().__init__()
        self.cfg = config or {}
        self.events = events
        self.stage_id = stage_id
        self.close_callback = close_callback
        self.reduce_motion = bool(reduce_motion)
        self._muted = False
        self._status_provider: Optional[Callable[[], dict]] = None
        self._closed = False
        self._mic_enabled = False
        self._subtitle_default_style = (
            f"color:{INK};font-size:34px;font-weight:600;")

        app_cfg = self.cfg.get("app", {}) or {}
        self.setWindowTitle(str(title or app_cfg.get(
            "title", "森林小伙伴 · 彩虹野餐")))
        self.setMinimumSize(1000, 720)
        self.setMaximumWidth(1100)
        self.resize(1100, 800)
        self.setStyleSheet(f"QMainWindow{{background:{BG};}} QWidget{{background:{BG};}}")
        self._build_ui(stage_id)
        self._build_shortcuts()

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

    # ------------------------------------------------------------ 构建
    def _build_ui(self, stage_id: str) -> None:
        self.scene = AdventureScene(stage_id, self)
        self.camera_host = CameraPreviewHost(self, self.scene)
        self.scene.set_reduce_motion(self.reduce_motion)

        self.title_label = QLabel("", self)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet(
            f"color:{INK};font-size:32px;font-weight:700;")

        self.subtitle_label = QLabel("", self)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setMinimumHeight(54)
        self.subtitle_label.setStyleSheet(self._subtitle_default_style)

        self.hand_cue_label = QLabel("", self)
        self.hand_cue_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hand_cue_label.setStyleSheet(f"color:{MUTED};font-size:18px;")
        self.hand_cue_label.hide()

        self.choice_panel = ChoicePanel(self, order=GAME_ORDER)
        self.choice_panel.choice.connect(self.choice_selected.emit)

        self.comm_widget = QWidget(self)
        comm = QHBoxLayout(self.comm_widget)
        comm.setContentsMargins(0, 0, 0, 0)
        comm.setSpacing(16)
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
        self.menu_btn = self._small_button("目录")
        self.menu_btn.clicked.connect(self.directory_requested.emit)
        self.log_btn = self._small_button("日志")
        self.log_btn.clicked.connect(self.show_log_dialog)

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.status_label)
        top.addStretch(1)
        top.addWidget(self.menu_btn)
        top.addWidget(self.mute_btn)
        top.addWidget(self.log_btn)

        self.mic_btn = self._tool_button("按住说话", mic=True)
        self.mic_btn.pressed.connect(self.mic_pressed.emit)
        self.mic_btn.released.connect(self.mic_released.emit)
        self.mic_btn.setEnabled(False)
        self.listening_label = QLabel("", self)
        self.listening_label.setStyleSheet(
            f"color:{GREEN};font-size:18px;font-weight:600;")
        self.listening_label.hide()

        self.replay_btn = self._tool_button("再说一次")
        self.replay_btn.clicked.connect(
            lambda: self.action_requested.emit("repeat"))
        self.restart_btn = self._tool_button("回到本关开始")
        self.restart_btn.clicked.connect(
            lambda: self.action_requested.emit("restart"))
        self.restart_btn.hide()
        self.planet_btn = self._tool_button("回到星球")
        self.planet_btn.setToolTip("回到总目录，选择第 1-6 关")
        self.planet_btn.setStyleSheet(
            "QPushButton{background:#EAF3E4;color:#4A6B4D;"
            "border:2px solid #9DBE96;border-radius:18px;"
            "font-size:18px;padding:7px 18px;}"
            "QPushButton:hover{background:#DFF0D6;}"
            "QPushButton:pressed{background:#D3E8C8;}"
        )
        self.planet_btn.clicked.connect(self.directory_requested.emit)
        self.planet_btn.hide()

        bottom = QHBoxLayout()
        bottom.setSpacing(14)
        bottom.addStretch(1)
        bottom.addWidget(self.mic_btn)
        bottom.addWidget(self.listening_label)
        bottom.addWidget(self.replay_btn)
        bottom.addStretch(1)
        bottom.addWidget(self.restart_btn)
        bottom.addWidget(self.planet_btn)

        root = QVBoxLayout()
        root.setContentsMargins(26, 12, 26, 12)
        root.setSpacing(8)
        root.addLayout(top)
        root.addWidget(self.scene, stretch=5)
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)
        root.addWidget(self.hand_cue_label)
        root.addWidget(self.choice_panel)
        root.addWidget(self.comm_widget)
        root.addLayout(bottom)
        container = QWidget(self)
        container.setLayout(root)
        self.setCentralWidget(container)

    def _build_shortcuts(self) -> None:
        stop = QShortcut(QKeySequence("Escape"), self)
        stop.activated.connect(lambda: self.choice_selected.emit("stop"))
        repeat = QShortcut(QKeySequence("R"), self)
        repeat.activated.connect(lambda: self.action_requested.emit("repeat"))
        help_sc = QShortcut(QKeySequence("H"), self)
        help_sc.activated.connect(lambda: self.choice_selected.emit("help"))

    def _small_button(self, text: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(
            f"QPushButton{{background:transparent;color:{MUTED};"
            f"border:1px solid #D8C9B5;border-radius:12px;"
            f"font-size:13px;padding:4px 12px;}}"
            f"QPushButton:hover{{background:#F3EADB;}}"
            f"QPushButton:pressed{{background:#EFE5D2;}}"
        )
        return button

    def _comm_button(self, text: str, choice_id: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumSize(150, 68)
        button.setStyleSheet(
            "QPushButton{background:#F3F8EE;color:#4A6B4D;"
            "border:3px solid #9DBE96;border-radius:22px;"
            "font-size:26px;font-weight:600;padding:6px 20px;}"
            "QPushButton:hover{background:#EAF3E4;}"
            "QPushButton:pressed{background:#DCEBD2;}"
            "QPushButton:disabled{color:#B7C4B0;border-color:#DCE6D6;"
            "background:#F6F8F3;}"
        )
        button.clicked.connect(lambda _checked=False, c=choice_id:
                               self.choice_selected.emit(c))
        return button

    def _tool_button(self, text: str, mic: bool = False) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if mic:
            style = (
                "QPushButton{background:#EAF3E4;color:#4A6B4D;"
                "border:2px solid #9DBE96;border-radius:20px;"
                "font-size:18px;padding:8px 24px;}"
                "QPushButton:pressed{background:#D8EACF;}"
                "QPushButton:disabled{color:#B7C4B0;border-color:#DCE6D6;"
                "background:#F4F7F1;}"
            )
        else:
            style = (
                f"QPushButton{{background:transparent;color:{MUTED};"
                "border:2px solid #D8C9B5;border-radius:18px;"
                "font-size:18px;padding:7px 20px;}"
                "QPushButton:hover{background:#F3EADB;}"
                "QPushButton:pressed{background:#EFE5D2;}"
            )
        button.setStyleSheet(style)
        return button

    # ------------------------------------------------------------ 渲染
    def render(self, view) -> None:
        stage_id = getattr(view, "stage_id", self.stage_id) or self.stage_id
        self.stage_id = stage_id
        self.scene.set_stage(stage_id)
        self.scene.set_data(getattr(view, "items", ()),
                            getattr(view, "placed", ()))
        self.scene.set_mode(getattr(view, "animation", ""))
        self.scene.set_highlight(getattr(view, "highlight", "") or "")
        self.scene.set_extension(getattr(view, "extension", None))
        self.scene.set_calm(bool(getattr(view, "calm", False)))

        self.title_label.setText(view.title or "")
        self.title_label.setVisible(bool(view.title))
        self.subtitle_label.setText(view.subtitle)
        self.choice_panel.set_choices(view.choices, view.state)

        if getattr(view, "simplified", False):
            for card in self.choice_panel._cards.values():
                if not card.isHidden():
                    card.set_emphasized(True)
                    break

        self.comm_widget.setVisible(bool(getattr(view, "show_comm_bar", True)))
        self.help_btn.setVisible(bool(getattr(view, "show_help", False)))
        self.no_btn.setVisible(bool(getattr(view, "show_no", False)))
        self.rest_btn.setVisible(bool(getattr(view, "show_rest", False)))
        self.stop_btn.setVisible(bool(getattr(view, "show_stop", False)))
        self.restart_btn.setVisible(bool(getattr(view, "show_restart", False)))
        self.replay_btn.setVisible(bool(getattr(view, "show_replay", True)))

        paused = view.state.endswith("PAUSE") or view.state.endswith("END")
        mic_visible = not paused
        self.mic_btn.setVisible(mic_visible)
        self._mic_enabled = bool(getattr(view, "asr_available", False)) and mic_visible
        self.mic_btn.setEnabled(self._mic_enabled)
        self.mic_btn.setText("按住说话" if self._mic_enabled else "麦克风")
        self.listening_label.setText(getattr(view, "listening", "") or "")
        self.listening_label.setVisible(bool(getattr(view, "listening", "")))
        self.hand_cue_label.setText(getattr(view, "hand_cue", "") or "")
        self.hand_cue_label.setVisible(bool(getattr(view, "hand_cue", "")))

        self.set_muted(bool(getattr(view, "muted", False)))
        if getattr(view, "highlight", None):
            self.choice_panel.highlight(view.highlight)
        else:
            self.choice_panel.clear_highlight()
        self._refresh_status(getattr(view, "status", None))

    def flash_subtitle(self) -> None:
        self.subtitle_label.setStyleSheet(
            f"color:{ACCENT};font-size:34px;font-weight:700;")
        QTimer.singleShot(320, self._restore_subtitle_style)

    def _restore_subtitle_style(self) -> None:
        self.subtitle_label.setStyleSheet(self._subtitle_default_style)

    def show_hand_cue(self, text: str) -> None:
        self.hand_cue_label.setText(text or "")
        self.hand_cue_label.setVisible(bool(text))

    def clear_hand_cue(self) -> None:
        self.hand_cue_label.setText("")
        self.hand_cue_label.hide()

    def set_listening(self, text: str) -> None:
        self.listening_label.setText(text or "")
        self.listening_label.setVisible(bool(text))
        if text == "我在听":
            self.mic_btn.setText("我在听…")
        elif text.startswith("我在想"):
            self.mic_btn.setText("我在想…")
        else:
            self.mic_btn.setText("按住说话" if self._mic_enabled else "麦克风")

    def highlight_choice(self, choice_id: str) -> None:
        self.choice_panel.highlight(choice_id)

    def clear_highlight(self) -> None:
        self.choice_panel.clear_highlight()

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.mute_btn.setText("取消静音" if self._muted else "静音")

    def _on_mute_clicked(self) -> None:
        muted = not self._muted
        self.set_muted(muted)
        self.mute_requested.emit(muted)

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
            f"麦克风 {status.get('mic', '—')} · "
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
        hint = QLabel("只记录选择/prompt/手部/识别类别，不含画面或录音。", dialog)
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

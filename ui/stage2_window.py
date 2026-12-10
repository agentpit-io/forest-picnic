"""第二幕窗口：野餐篮 + 团团 + 主图卡 + 固定沟通栏。

布局固定，低刺激：
- 主图卡 ≥ 220×130、文字 32px；帮助态「放好啦」放大到 300×180、42px；
- 固定沟通栏「帮助 / 不要 / 休息 / 停止」始终在底部可达；
- 右上角只留成人入口（静音、日志），不打扰孩子。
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

from ui.camera_preview import CameraPreview
from ui.cards import ChoicePanel, STAGE2_ORDER
from ui.stage2_scene import PicnicScene

BG = "#FBF6EA"
INK = "#4A3B2A"
MUTED = "#9A8975"
ACCENT = "#E6B96A"
GREEN = "#5F8A63"


class Stage2Window(QMainWindow):
    choice_selected = Signal(str)
    action_requested = Signal(str)
    mic_pressed = Signal()
    mic_released = Signal()
    mute_requested = Signal(bool)
    clear_log_requested = Signal()
    asr_ready = Signal(object)
    vision_ready = Signal(object)
    directory_requested = Signal()

    def __init__(self, config: dict, events, close_callback: Optional[Callable] = None,
                 reduce_motion: bool = False):
        super().__init__()
        self.cfg = config or {}
        self.events = events
        self.close_callback = close_callback
        self.reduce_motion = bool(reduce_motion)
        self._muted = False
        self._status_provider: Optional[Callable[[], dict]] = None
        self._closed = False
        self._mic_enabled = False
        self._subtitle_default_style = (
            f"color:{INK};font-size:34px;font-weight:600;")

        app_cfg = self.cfg.get("app", {}) or {}
        self.setWindowTitle(str(app_cfg.get("title", "森林小伙伴 · 彩虹野餐 · 第二幕")))
        self.setMinimumSize(1000, 720)
        self.setMaximumWidth(1100)
        self.resize(1100, 800)
        self.setStyleSheet(f"QMainWindow{{background:{BG};}} QWidget{{background:{BG};}}")
        self._build_ui()
        self._build_shortcuts()

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

        # 摄像头预览：只读 runtime 缓存，200 ms 刷新一次。
        self._camera_preview_provider: Optional[Callable[[], dict]] = None
        self._camera_preview_timer = QTimer(self)
        self._camera_preview_timer.setInterval(200)
        self._camera_preview_timer.timeout.connect(self._refresh_camera_preview)

    # ------------------------------------------------------------ 构建
    def _build_ui(self) -> None:
        self.scene = PicnicScene(self)
        self.scene.set_reduce_motion(self.reduce_motion)

        # 右上角实时预览：显示摄像头画面和本次识别区域（ROI）。
        self.camera_preview = CameraPreview(self.scene)
        self.camera_preview.hide()

        self.title_label = QLabel("野餐篮放什么？", self)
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

        self.choice_panel = ChoicePanel(self, order=STAGE2_ORDER)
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
        self.restart_btn = self._tool_button("回到本关开始")
        self.restart_btn.clicked.connect(lambda: self.action_requested.emit("restart"))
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

    # ------------------------------------------------------------ 摄像头预览
    def set_camera_preview_provider(
            self, provider: Optional[Callable[[], dict]]) -> None:
        """接入实时画面来源；传 None 则关闭预览。

        provider 返回 {"jpeg": bytes|None, "roi": [x,y,w,h],
                       "available": bool, "reason": str}。
        """
        self._camera_preview_provider = provider
        if provider is None:
            self._camera_preview_timer.stop()
            self.camera_preview.hide()
            return
        self.camera_preview.show()
        self.camera_preview.raise_()
        self._place_camera_preview()
        self._refresh_camera_preview()
        if self.isVisible():
            self._camera_preview_timer.start()

    def _refresh_camera_preview(self) -> None:
        provider = self._camera_preview_provider
        if provider is None:
            return
        try:
            snapshot = provider() or {}
        except Exception:
            snapshot = {}
        self.camera_preview.set_snapshot(
            snapshot.get("jpeg"),
            snapshot.get("roi") or (),
            bool(snapshot.get("available", False)),
            str(snapshot.get("reason") or ""))

    def _place_camera_preview(self) -> None:
        if not hasattr(self, "camera_preview") or not self.camera_preview:
            return
        scene_w = self.scene.width()
        scene_h = self.scene.height()
        if scene_w <= 0 or scene_h <= 0:
            return
        width = max(280, min(460, int(scene_w * 0.40)))
        height = max(170, min(int(scene_h * 0.58), int(width * 0.62)))
        x = max(6, scene_w - width - 14)
        y = 12
        self.camera_preview.setGeometry(x, y, width, height)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        self._place_camera_preview()
        if self._camera_preview_provider is not None:
            self._camera_preview_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        self._camera_preview_timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        # 布局完成后再定位，拿到的是 scene 的最终尺寸。
        QTimer.singleShot(0, self._place_camera_preview)

    def _build_shortcuts(self) -> None:
        # 键盘是开发/无障碍备用，不是儿童必须使用的通道。
        for key, choice in (("1", "ready"), ("2", "none"),
                            ("3", "enough"), ("4", "continue")):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(
                lambda c=choice: self.choice_selected.emit(c))
        help_sc = QShortcut(QKeySequence("H"), self)
        help_sc.activated.connect(lambda: self.choice_selected.emit("help"))
        stop = QShortcut(QKeySequence("Escape"), self)
        stop.activated.connect(lambda: self.choice_selected.emit("stop"))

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
        self.scene.set_items(getattr(view, "items", ()))
        self.scene.set_mode(view.animation)
        self.title_label.setText(view.title or "")
        self.title_label.setVisible(bool(view.title))
        self.subtitle_label.setText(view.subtitle)
        self.choice_panel.set_choices(view.choices, view.state)

        if getattr(view, "simplified", False):
            card = self.choice_panel._cards.get("ready")
            if card is not None and not card.isHidden():
                card.set_emphasized(True)

        self.comm_widget.setVisible(bool(getattr(view, "show_comm_bar", True)))
        self.help_btn.setVisible(bool(getattr(view, "show_help", False)))
        self.no_btn.setVisible(bool(getattr(view, "show_no", False)))
        self.rest_btn.setVisible(bool(getattr(view, "show_rest", False)))
        self.stop_btn.setVisible(bool(getattr(view, "show_stop", False)))
        self.restart_btn.setVisible(bool(getattr(view, "show_restart", False)))

        mic_visible = view.state not in ("S2_END", "S2_PAUSE")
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
        dialog.setWindowTitle("成人 · 第二幕事件日志")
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

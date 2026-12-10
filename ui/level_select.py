"""总目录：六关入口 + 过关后的「继续下一关 / 回目录」。

- 启动时先到这里，孩子/成人选第 1–6 关；
- 任何一关里点右上角「目录」都能回到这里；
- 一关结束后回到这里，顶部提示「第 N 关完成」，并给出「继续第 N+1 关」。

只依赖 Qt，不碰游戏逻辑。选择结果用 stage_selected(int) 交给 app_full。
"""
from __future__ import annotations

from typing import Callable, Dict, Optional, Set

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.full_game import STAGE_NAMES
from ui.camera_host import CameraPreviewHost
from ui.level_art import PlanetBadge, StageArt

BG = "#FBF6EA"
INK = "#4A3B2A"
MUTED = "#9A8975"
ACCENT = "#E6B96A"
GREEN = "#5F8A63"

# 每关一句短说明（图片为主，文字只做提示）。
STAGE_HINTS = {
    1: "和团团打个招呼",
    2: "把喜欢的放进篮子",
    3: "在森林里找到野餐布",
    4: "你一样，我一样",
    5: "说说今天的心情",
    6: "彩虹下的野餐",
}


class LevelCard(QPushButton):
    """一张关卡卡：上面大图，下面一行关名 + 一句提示。"""

    def __init__(self, stage_no: int, parent=None):
        super().__init__(parent)
        self.stage_no = int(stage_no)
        self.setObjectName("levelCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(280, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self._visited = False
        self._completed = False

        self.art = StageArt(stage_no, self)
        self.name_label = QLabel(self)
        self.name_label.setStyleSheet(
            f"background:transparent;color:{INK};font-size:21px;"
            "font-weight:700;")
        self.hint_label = QLabel(self)
        self.hint_label.setStyleSheet(
            f"background:transparent;color:{MUTED};font-size:14px;")
        for child in (self.art, self.name_label, self.hint_label):
            child.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        box = QVBoxLayout(self)
        box.setContentsMargins(10, 10, 10, 10)
        box.setSpacing(6)
        box.addWidget(self.art, 1)
        box.addWidget(self.name_label)
        box.addWidget(self.hint_label)

        self._apply_text()
        self._apply_style()

    def set_progress(self, visited: bool, completed: bool) -> None:
        self._visited = bool(visited)
        self._completed = bool(completed)
        self.art.set_progress(self._visited, self._completed)
        self._apply_text()
        self._apply_style()

    def _apply_text(self) -> None:
        name = STAGE_NAMES.get(self.stage_no, "")
        hint = STAGE_HINTS.get(self.stage_no, "")
        mark = ""
        if self._completed:
            mark = " · 已完成"
        elif self._visited:
            mark = " · 玩过"
        self.name_label.setText(f"第 {self.stage_no} 关 · {name}{mark}")
        self.hint_label.setText(hint)

    def _apply_style(self) -> None:
        if self._completed:
            border, width, bg = "#9DBE96", 4, "#FFFDF4"
        elif self._visited:
            border, width, bg = ACCENT, 4, "#FFFBF0"
        else:
            border, width, bg = "#E3D3BC", 2, "#FFFDF7"
        self.setStyleSheet(
            f"QPushButton#levelCard{{background:{bg};"
            f"border:{width}px solid {border};border-radius:22px;"
            "text-align:left;padding:0px;}"
            "QPushButton#levelCard:hover{background:#FFF6E0;"
            "border-color:#E6B96A;}"
            "QPushButton#levelCard:pressed{background:#FFEDC6;}"
        )


class LevelSelectWindow(QMainWindow):
    stage_selected = Signal(int)
    reward_requested = Signal()
    rps_requested = Signal()

    def set_camera_preview_provider(
            self, provider: Optional[Callable[[], dict]]) -> None:
        """接入右上角实时摄像头预览；传 None 关闭。"""
        self.camera_host.set_provider(provider)

    def set_reward_enabled(self, enabled: bool, label: str = "") -> None:
        """过关后是否显示奖励按钮；label 非空时直接写出游戏名。"""
        self._reward_enabled = bool(enabled)
        self.reward_btn.setText(
            f"游戏奖励：{label}" if label else "游戏奖励")
        self._sync_reward_buttons()

    def set_rps_enabled(self, enabled: bool) -> None:
        """是否显示「灵巧手猜拳」入口（与击掌奖励并列）。"""
        self._rps_enabled = bool(enabled)
        self._sync_reward_buttons()

    def _sync_reward_buttons(self) -> None:
        # 只要玩过一关（不论成功失败）就常驻两个奖励入口
        shown = self._reward_stage is not None
        self.reward_btn.setVisible(shown and self._reward_enabled)
        self.rps_btn.setVisible(shown and self._rps_enabled)

    def __init__(self, config: Optional[dict] = None,
                 title: str = "", parent=None):
        super().__init__(parent)
        cfg = config or {}
        app_cfg = cfg.get("app", {}) or {}
        self.setWindowTitle(str(title or app_cfg.get(
            "title", "森林小伙伴 · 彩虹野餐")))
        self.setMinimumSize(1000, 760)
        self.setMaximumWidth(1180)
        self.resize(1120, 860)
        self.setStyleSheet(
            f"QMainWindow{{background:{BG};}} QWidget{{background:{BG};}}")
        self._cards: Dict[int, LevelCard] = {}
        self._build_ui()

    # ------------------------------------------------------------ 构建
    def _build_ui(self) -> None:
        self.planet_badge = PlanetBadge(self)

        self.title_label = QLabel(
            str(self.windowTitle() or "森林小伙伴 · 彩虹野餐"), self)
        self.title_label.setStyleSheet(
            f"background:transparent;color:{INK};font-size:32px;"
            "font-weight:700;")
        self.subtitle_label = QLabel("π星球 · 六关小岛", self)
        self.subtitle_label.setStyleSheet(
            f"background:transparent;color:{MUTED};font-size:16px;")

        title_box = QVBoxLayout()
        title_box.setSpacing(4)
        title_box.addStretch(1)
        title_box.addWidget(self.title_label)
        title_box.addWidget(self.subtitle_label)
        title_box.addStretch(1)

        hero = QHBoxLayout()
        hero.setSpacing(18)
        hero.addWidget(self.planet_badge)
        hero.addLayout(title_box, 1)
        # 右上角专用摄像头槽：实时预览不遮挡关卡卡片。
        self.camera_slot = QWidget(self)
        self.camera_slot.setFixedSize(300, 190)
        hero.addWidget(self.camera_slot)

        self.banner_label = QLabel("", self)
        self.banner_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.banner_label.setWordWrap(True)
        self.banner_label.setStyleSheet(
            f"color:{GREEN};font-size:28px;font-weight:600;")
        self.banner_label.hide()

        self.next_btn = QPushButton("继续下一关", self)
        self.next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_btn.setMinimumSize(360, 84)
        self.next_btn.setStyleSheet(
            "QPushButton{background:#EAF3E4;color:#4A6B4D;"
            "border:4px solid #9DBE96;border-radius:26px;"
            "font-size:32px;font-weight:700;padding:10px 30px;}"
            "QPushButton:hover{background:#DFF0D6;}"
            "QPushButton:pressed{background:#D3E8C8;}"
        )
        self.next_btn.hide()
        self._next_stage: Optional[int] = None
        self.next_btn.clicked.connect(self._on_next_clicked)

        # 每关结束后：游戏奖励（默认进击掌游戏）+ 灵巧手猜拳。
        self._reward_enabled = False
        self._rps_enabled = False
        self._completed_stage: Optional[int] = None
        # 玩过一关就记住关号：成功、失败、手动回目录都保留奖励入口
        self._reward_stage: Optional[int] = None
        self.reward_btn = QPushButton("游戏奖励", self)
        self.reward_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reward_btn.setMinimumSize(300, 84)
        self.reward_btn.setStyleSheet(
            "QPushButton{background:#FFF6DF;color:#7A5B22;"
            "border:4px solid #E6B96A;border-radius:26px;"
            "font-size:30px;font-weight:700;padding:10px 26px;}"
            "QPushButton:hover{background:#FFEFC7;}"
            "QPushButton:pressed{background:#FFE6B0;}"
        )
        self.reward_btn.hide()
        self.reward_btn.clicked.connect(self.reward_requested.emit)

        self.rps_btn = QPushButton("灵巧手猜拳", self)
        self.rps_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rps_btn.setMinimumSize(300, 84)
        self.rps_btn.setStyleSheet(
            "QPushButton{background:#E7F0FA;color:#2F5A7E;"
            "border:4px solid #86A8C6;border-radius:26px;"
            "font-size:30px;font-weight:700;padding:10px 26px;}"
            "QPushButton:hover{background:#DCEBF8;}"
            "QPushButton:pressed{background:#CFE2F4;}"
        )
        self.rps_btn.hide()
        self.rps_btn.clicked.connect(self.rps_requested.emit)

        grid = QGridLayout()
        grid.setSpacing(18)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(16)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        for row in range(2):
            grid.setRowStretch(row, 1)
        for index in range(1, 7):
            card = LevelCard(index, self)
            card.clicked.connect(
                lambda _checked=False, n=index: self.stage_selected.emit(n))
            self._cards[index] = card
            row, col = divmod(index - 1, 3)
            grid.addWidget(card, row, col)

        hint = QLabel("点一张图就能开始；每关结束（成功或失败）都能点"
                      "「游戏奖励」和团团击掌，或玩「灵巧手猜拳」。"
                      "游戏中点「回到星球」随时回来。", self)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{MUTED};font-size:16px;")

        next_row = QHBoxLayout()
        next_row.setSpacing(18)
        next_row.addStretch(1)
        next_row.addWidget(self.reward_btn)
        next_row.addWidget(self.rps_btn)
        next_row.addWidget(self.next_btn)
        next_row.addStretch(1)

        root = QVBoxLayout()
        root.setContentsMargins(30, 18, 30, 18)
        root.setSpacing(10)
        root.addLayout(hero)
        root.addWidget(self.banner_label)
        root.addLayout(grid, stretch=1)
        root.addLayout(next_row)
        root.addWidget(hint)
        container = QWidget(self)
        container.setObjectName("menuRoot")
        container.setLayout(root)
        container.setStyleSheet(
            "QWidget#menuRoot{background:qlineargradient("
            "x1:0,y1:0,x2:0,y2:1,stop:0 #F3F7EA,stop:1 #FBF6EA);}")
        self.setCentralWidget(container)
        # 总目录也显示摄像头实时预览，方便观察识别画面。
        self.camera_host = CameraPreviewHost(self, self.camera_slot, fill=True)

    # ------------------------------------------------------------ 对外状态
    def update_progress(self, visited: Set[int], completed: Set[int]) -> None:
        visited = set(visited or ())
        completed = set(completed or ())
        for stage_no, card in self._cards.items():
            card.set_progress(stage_no in visited, stage_no in completed)

    def show_home(self, played_stage: Optional[int] = None) -> None:
        """首次进入 / 手动回目录。

        played_stage 非空表示刚从某一关回来（可能没通关）：奖励入口照样给。
        """
        self._next_stage = None
        self._completed_stage = None
        self._reward_stage = (
            None if played_stage is None else int(played_stage))
        self.next_btn.hide()
        self._sync_reward_buttons()
        if played_stage is None:
            self.banner_label.setText("选一座小岛，开始今天的野餐吧")
        else:
            self.banner_label.setText(
                f"第 {played_stage} 关先到这里，奖励游戏随时可以点")
        self.banner_label.show()

    def show_completed(self, finished_stage: int,
                       next_stage: Optional[int]) -> None:
        """一关结束后回目录：说明刚完成哪一关，并给出奖励与继续入口。"""
        self._next_stage = next_stage
        self._completed_stage = int(finished_stage)
        self._reward_stage = int(finished_stage)
        if next_stage is None:
            self.banner_label.setText(
                f"第 {finished_stage} 关完成，六关都玩过啦")
            self.next_btn.hide()
        else:
            self.banner_label.setText(f"第 {finished_stage} 关完成！")
            self.next_btn.setText(f"继续第 {next_stage} 关")
            self.next_btn.show()
        self._sync_reward_buttons()
        self.banner_label.show()

    def _on_next_clicked(self) -> None:
        if self._next_stage is None:
            return
        stage_no = self._next_stage
        self._next_stage = None
        self.next_btn.hide()
        self.stage_selected.emit(stage_no)

    # ------------------------------------------------------------ 其他
    def screenshot(self, path: str) -> bool:
        target = self.centralWidget() or self
        return bool(target.grab().save(path))

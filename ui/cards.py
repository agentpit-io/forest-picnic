"""四个大图卡 + 继续/结束卡：尺寸大、文字短、按下有柔和反馈。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

INK = "#4A3B2A"
ACCENT = "#E6B96A"

LABELS = {
    "hello": "你好",
    "highfive": "击掌",
    "skip": "跳过",
    "rest": "休息",
    "continue": "继续看",
    "end": "今天到这里",
    # 阶段二
    "ready": "放好啦",
    "apple": "苹果",
    "banana": "香蕉",
    "none": "先不放",
    "enough": "够了",
    "change": "换一个",
    "yes": "是",
    "no": "不要",
    # 阶段三
    "found": "我找到了",
    "hint": "给我提示",
    "cloth": "野餐布",
    "leaf": "树叶",
    "rabbit": "小兔子",
    "next": "去野餐",
    # 阶段四
    "me": "轮到我",
    "you": "轮到团团",
    "together": "一起做",
    "done": "已经很好",
    # 阶段五
    "m_continue": "我想继续",
    "m_rest": "我想休息",
    "m_help": "我需要帮助",
    "m_change": "我想换一个",
    "m_no": "我不喜欢",
    "m_unknown": "我现在还不知道",
    "comfort": "摸摸手",
    "story": "听故事",
    "look": "看图片",
    # 阶段六
    "kindergarten": "幼儿园",
    "home": "家里",
    "friends": "和朋友",
    "today_end": "今天结束",
    "unknown": "还不知道",
    "repeat": "再说一次",
}

ORDER = ("hello", "highfive", "skip", "rest", "continue", "end")

# 阶段二一屏最多 6 个（帮助态为 3 个主选项 + 固定沟通栏在外部）。
STAGE2_ORDER = ("ready", "none", "continue", "enough", "yes",
                "change", "skip", "end")

# 阶段三~六共用的大图卡池；每屏只显示 2–4 张。
STAGE3_ORDER = ("found", "hint", "change", "next", "cloth", "leaf", "rabbit",
                "continue", "yes", "end")
STAGE4_ORDER = ("ready", "me", "you", "together", "done", "continue", "yes",
                "change", "end")
STAGE5_ORDER = ("m_continue", "m_rest", "m_help", "m_change", "m_no",
                "m_unknown", "comfort", "story", "look", "continue",
                "end")
STAGE6_ORDER = ("kindergarten", "home", "friends", "today_end", "continue",
                "end", "repeat")
GAME_ORDER = tuple(dict.fromkeys(
    STAGE3_ORDER + STAGE4_ORDER + STAGE5_ORDER + STAGE6_ORDER + ("skip",)))


class ChoiceCard(QPushButton):
    def __init__(self, choice_id: str, parent=None):
        super().__init__(LABELS.get(choice_id, choice_id), parent)
        self.choice_id = choice_id
        self._highlighted = False
        self._emphasized = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(220, 130)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._apply_style()

    def set_highlighted(self, highlighted: bool) -> None:
        self._highlighted = bool(highlighted)
        self._apply_style()

    def set_emphasized(self, emphasized: bool) -> None:
        """阶段二「帮助」时把苹果/香蕉放大，降低选择负担。"""
        self._emphasized = bool(emphasized)
        if self._emphasized:
            self.setMinimumSize(300, 180)
        else:
            self.setMinimumSize(220, 130)
        self._apply_style()

    @property
    def emphasized(self) -> bool:
        return self._emphasized

    def _apply_style(self) -> None:
        if self._highlighted:
            background, border, width = "#FFF1C9", "#7FA980", 6
        else:
            background, border, width = "#FFF9EC", ACCENT, 5
        font_size = 42 if self._emphasized else 32
        pad = "18px 42px" if self._emphasized else "12px 30px"
        self.setStyleSheet(
            f"QPushButton{{background:{background};color:{INK};"
            f"border:{width}px solid {border};border-radius:30px;"
            f"font-size:{font_size}px;font-weight:600;padding:{pad};}}"
            f"QPushButton:pressed{{background:#FFE7B8;}}"
            f"QPushButton:disabled{{color:#C9BDAA;border-color:#EADFCB;}}"
        )


class ChoicePanel(QWidget):
    choice = Signal(str)

    def __init__(self, parent=None, order=ORDER):
        super().__init__(parent)
        self.order = tuple(order)
        self._cards = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)
        layout.addStretch(1)
        for choice_id in self.order:
            card = ChoiceCard(choice_id, self)
            card.clicked.connect(lambda _checked=False, c=choice_id: self.choice.emit(c))
            card.hide()
            layout.addWidget(card)
            self._cards[choice_id] = card
        layout.addStretch(1)
        self.set_choices(())

    def set_choices(self, choices, state: str = "") -> None:
        choices = tuple(choices or ())
        for choice_id, card in self._cards.items():
            visible = choice_id in choices
            if choice_id == "continue":
                if state.endswith("PAUSE"):
                    card.setText("继续")
                elif state.startswith("S2"):
                    card.setText("继续选")
                elif state.startswith(("S3", "S4", "S5", "S6")):
                    card.setText("继续")
                else:
                    card.setText("继续看")
            else:
                card.setText(LABELS.get(choice_id, choice_id))
            card.set_emphasized(False)
            if visible:
                # 恢复固定尺寸；隐藏时把最小尺寸归零，避免六张卡的
                # 尺寸提示把窗口撑宽（阶段一同时最多显示 4 张主卡）。
                card.setMinimumSize(220, 130)
                card.setMaximumSize(16777215, 16777215)
                card.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            else:
                card.setMinimumSize(0, 0)
                card.setMaximumSize(0, 0)
                card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            card.setVisible(visible)
            card.setEnabled(visible)
        self.clear_highlight()

    def highlight(self, choice_id: str) -> None:
        for cid, card in self._cards.items():
            card.set_highlighted(cid == choice_id and card.isVisible())

    def clear_highlight(self) -> None:
        for card in self._cards.values():
            if card._highlighted:
                card.set_highlighted(False)

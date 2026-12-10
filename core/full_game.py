"""六阶段连续流程的纯逻辑部分（不依赖 Qt）。

- 阶段顺序 1→2→3→4→5→6；
- 每阶段结束后把故事状态收进同一个 Session（食物/找到的物品/布置/心情/跳过）；
- 暂停、停止、跳过、重玩单阶段都只是改变当前阶段索引与 Session 记录。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

STAGE_ORDER: Tuple[int, ...] = (1, 2, 3, 4, 5, 6)
STAGE_IDS = {1: "S1", 2: "S2", 3: "S3", 4: "S4", 5: "S5", 6: "S6"}
STAGE_NAMES = {
    1: "认识朋友",
    2: "表达自己",
    3: "一起探索",
    4: "轮流合作",
    5: "我的心情",
    6: "走进生活",
}

# 每个阶段进入下一阶段的机器状态。
STAGE_DONE_STATES = {
    1: {"S2_STUB"},
    2: {"S2_NEXT"},
    3: {"S3_NEXT"},
    4: {"S4_NEXT"},
    5: {"S5_NEXT"},
    6: {"S6_END"},
}


class FullGamePlan:
    def __init__(self, start_stage: int = 1):
        if start_stage not in STAGE_ORDER:
            start_stage = 1
        self.index = STAGE_ORDER.index(start_stage)
        self.ended = False
        self.end_reason = ""
        self.visited: List[int] = []

    @property
    def stage_no(self) -> int:
        return STAGE_ORDER[min(self.index, len(STAGE_ORDER) - 1)]

    @property
    def stage_id(self) -> str:
        return STAGE_IDS[self.stage_no]

    @property
    def is_last(self) -> bool:
        return self.stage_no == STAGE_ORDER[-1]

    def mark_entered(self) -> int:
        stage = self.stage_no
        if stage not in self.visited:
            self.visited.append(stage)
        return stage

    def is_complete(self, state_value: str) -> bool:
        return state_value in STAGE_DONE_STATES.get(self.stage_no, set())

    def advance(self) -> Optional[int]:
        if self.is_last:
            self.ended = True
            self.end_reason = self.end_reason or "complete"
            return None
        self.index += 1
        return self.stage_no

    def skip(self, session, reason: str = "skip") -> Optional[int]:
        session.record_skip(self.stage_id)
        if self.is_last:
            self.ended = True
            self.end_reason = reason
            return None
        self.index += 1
        return self.stage_no

    def stop(self, session, reason: str = "child_stop") -> None:
        session.record_skip(self.stage_id)
        self.ended = True
        self.end_reason = reason

    def replay(self, stage_no: int) -> int:
        if stage_no in STAGE_ORDER:
            self.index = STAGE_ORDER.index(stage_no)
        self.ended = False
        self.end_reason = ""
        return self.stage_no


def harvest_stage(session, stage_no: int, machine: Any) -> None:
    """阶段结束时把可记录的故事状态收进 Session；不记录任何媒体/推断。"""
    if stage_no == 2:
        for item in list(getattr(machine, "items", []) or []):
            session.record_food(str(item))
    elif stage_no == 3:
        for item in list(getattr(machine, "found_items", []) or []):
            session.record_found(str(item))
        target = getattr(machine, "target", None)
        if target:
            session.game.setdefault("stage3_target", target)
    elif stage_no == 4:
        # 阶段四控制器已在回合完成时逐条记录；这里只补漏。
        recorded = len(session.game.get("layout") or [])
        placed = list(getattr(machine, "placed", []) or [])
        for entry in placed[recorded:]:
            session.record_layout(str(entry.get("item") or ""),
                                  str(entry.get("source") or ""))
    elif stage_no == 5:
        mood = getattr(machine, "mood", None)
        if mood:
            session.record_mood(str(mood),
                                str(getattr(machine, "mood_detail", "") or ""))
    elif stage_no == 6:
        key = getattr(machine, "extension", None)
        if key and not session.game.get("extension"):
            session.record_extension(str(key))


def summary_lines(session) -> List[str]:
    game = session.game_summary()
    lines = []
    if game.get("foods"):
        lines.append("篮子：" + "、".join(str(x) for x in game["foods"]))
    if game.get("found_items"):
        lines.append("找到：" + "、".join(str(x) for x in game["found_items"]))
    if game.get("layout_count"):
        lines.append(f"布置：{game['layout_count']} 样")
    if game.get("mood"):
        lines.append("心情：" + str(game["mood"]))
    if game.get("extension"):
        lines.append("延伸：" + str(game["extension"].get("label")) )
    if game.get("skipped"):
        lines.append("跳过：" + "、".join(
            str(entry.get("stage_id")) for entry in game["skipped"]))
    return lines

"""会话与进度：本地、最小化、可删除。

只保存“这个 session 选过哪些图卡、停在哪一步”，不保存任何原始媒体或
个人推断。进度文件默认 logs/progress.json。
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")
_ID_LOCK = threading.Lock()
_LAST_BASE = ""
_ID_SEQ = 0


def now_iso() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec="milliseconds")


def new_session_id(now: Optional[datetime] = None) -> str:
    """local-YYYYMMDD-HHMMSS；同一秒内重复创建时加 -2/-3 避免撞号。"""
    global _LAST_BASE, _ID_SEQ
    now = now or datetime.now(SHANGHAI)
    base = "local-" + now.strftime("%Y%m%d-%H%M%S")
    with _ID_LOCK:
        if base == _LAST_BASE:
            _ID_SEQ += 1
            return f"{base}-{_ID_SEQ}"
        _LAST_BASE = base
        _ID_SEQ = 1
        return base


@dataclass
class Session:
    session_id: str
    started_at: str = field(default_factory=now_iso)
    ended_at: Optional[str] = None
    ended_reason: Optional[str] = None
    last_stage: str = "S1"
    choices: List[Dict[str, Any]] = field(default_factory=list)
    prompt_count: int = 0
    hint_count: int = 0
    # 六阶段连续流程携带的故事状态；只放游戏选择，不放推断/媒体。
    game: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def new(cls, session_id: Optional[str] = None) -> "Session":
        session = cls(session_id=session_id or new_session_id())
        session.game = {
            "foods": [],
            "found_items": [],
            "layout": [],
            "mood": None,
            "extension": None,
            "skipped": [],
            "highfive": [],
            "comfort": [],
        }
        return session

    # ------------------------------------------------------------ 故事状态
    def _game(self) -> Dict[str, Any]:
        if not isinstance(self.game, dict):
            self.game = {}
        self.game.setdefault("foods", [])
        self.game.setdefault("found_items", [])
        self.game.setdefault("layout", [])
        self.game.setdefault("mood", None)
        self.game.setdefault("extension", None)
        self.game.setdefault("skipped", [])
        self.game.setdefault("highfive", [])
        self.game.setdefault("comfort", [])
        return self.game

    def record_food(self, item: str) -> None:
        game = self._game()
        if item and item not in game["foods"]:
            game["foods"].append(item)

    def record_found(self, item: str) -> None:
        game = self._game()
        if item and item not in game["found_items"]:
            game["found_items"].append(item)

    def record_layout(self, item: str, source: str = "") -> None:
        game = self._game()
        game["layout"].append({"item": item, "source": source, "ts": now_iso()})

    def record_mood(self, mood: str, detail: str = "") -> None:
        game = self._game()
        game["mood"] = mood
        if detail:
            game["mood_detail"] = detail

    def record_extension(self, key: str, label: str = "",
                         suggestion: str = "") -> None:
        game = self._game()
        game["extension"] = {
            "key": key,
            "label": label,
            "suggestion": suggestion,
            "ts": now_iso(),
        }

    def record_skip(self, stage_id: str) -> None:
        game = self._game()
        game["skipped"].append({"stage_id": stage_id, "ts": now_iso()})

    def record_highfive(self, stage_id: str) -> None:
        game = self._game()
        game["highfive"].append({"stage_id": stage_id, "ts": now_iso()})

    def record_comfort(self, stage_id: str) -> None:
        game = self._game()
        game["comfort"].append({"stage_id": stage_id, "ts": now_iso()})

    def game_summary(self) -> Dict[str, Any]:
        game = self._game()
        return {
            "foods": list(game["foods"]),
            "found_items": list(game["found_items"]),
            "layout_count": len(game["layout"]),
            "layout": list(game["layout"]),
            "mood": game["mood"],
            "extension": game["extension"],
            "skipped": list(game["skipped"]),
        }

    def record_choice(self, choice_id: str, input_channel: str,
                      prompt_id: Optional[str] = None) -> None:
        self.choices.append({
            "choice_id": choice_id,
            "input_channel": input_channel,
            "prompt_id": prompt_id,
            "ts": now_iso(),
        })

    def record_prompt(self) -> None:
        self.prompt_count += 1

    def record_hint(self) -> None:
        self.hint_count += 1

    def finish(self, reason: str, last_stage: str = "S1") -> None:
        self.ended_at = now_iso()
        self.ended_reason = reason
        self.last_stage = last_stage

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "ended_reason": self.ended_reason,
            "last_stage": self.last_stage,
            "choices": list(self.choices),
            "prompt_count": self.prompt_count,
            "hint_count": self.hint_count,
            "game": self.game_summary() if self.game else {},
        }

    def save(self, path: str | os.PathLike) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(target)
        return target


def load_progress(path: str | os.PathLike) -> Optional[Dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

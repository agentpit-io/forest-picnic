"""结构化事件日志：一条事件一行 JSONL。

隐私边界（硬约束）：
- 不写原始摄像头画面、原始麦克风音频；
- 不写人脸/声纹/情绪/注视/能力评分；
- 只写游戏需要的结构化字段（选了哪个图卡、哪个 prompt、手部动作 ID、结果）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from event_log import EventLog

# 这些字段一旦出现，说明有人把原始媒体或个人推断写进日志了。
FORBIDDEN_FIELDS = {
    "audio", "pcm", "wav", "mp3", "raw_audio", "audio_bytes",
    "video", "frame", "frames", "image", "images", "img", "png", "jpeg", "jpg",
    "screenshot", "camera_frame", "face", "face_id", "voiceprint",
    "emotion", "gaze", "attention", "focus", "score", "ability", "iq",
    # 手部关键点原始数据：只在内存去抖，绝不落日志。
    "landmarks", "hand_landmarks", "palm_center", "coordinates", "coords",
}

# 事件类型白名单（开发期用；新增事件先在这里登记）
EVENT_TYPES = {
    "session_start", "session_end", "stage_start", "stage_end",
    "state_change", "prompt_shown", "prompt_repeated", "hint_shown",
    "choice_selected", "pause", "resume", "stop", "restart",
    "hand_action", "hand_stop", "hand_timeout", "hand_unavailable",
    "hand_rejected", "hand_cue",
    "voice_request", "voice_play", "voice_stop", "voice_suppressed",
    "voice_muted", "voice_unmuted", "tts_ok", "tts_error", "tts_fallback",
    "voice_silent", "voice_error", "voice_play_failed",
    "asr_started", "asr_recorded", "asr_result", "asr_low_confidence",
    "asr_medium_confidence", "asr_unavailable", "asr_no_speech",
    "asr_failed", "asr_skipped_busy",
    "safety_pause", "safety_resume", "safety_unavailable",
    "progress_saved", "log_viewed", "log_cleared",
    "config_summary", "app_start", "app_close",
    # 阶段二「表达自己：野餐篮里放什么」
    "stage2_start", "stage2_prompt", "stage2_choice",
    "stage2_basket_added", "stage2_basket_removed",
    "stage2_confirmation", "stage2_confirm_result",
    "stage2_help", "stage2_pause", "stage2_resume",
    "stage2_stop", "stage2_transition", "stage2_end",
    "stage2_vision_result", "stage2_vision_fallback",
    "stage2_target_unavailable", "stage2_state",
    # 本地手部关键点（只写手势/区域/动作/远近，不写画面或坐标）
    "hand_vision_signal", "hand_vision_unavailable", "hand_vision_backoff",
    "hand_vision_scan_triggered", "hand_ready_cue", "hand_confirm_bonus",
    "highfive_visual_approach", "hand_wave_greeting",
    "adult_confirmed_real_highfive", "hand_vision_started",
    "hand_vision_stage", "hand_vision_closed", "hand_vision_camera_opened",
    "stage2_hand_signal", "stage3_hand_signal", "stage4_hand_signal",
    "stage5_hand_signal", "stage6_hand_signal", "stage1_hand_signal",
    # G01 奖励小游戏「猜拳大挑战」（不含画面/音频/坐标）
    "g01_start", "g01_round_start", "g01_child_choice", "g01_unknown",
    "g01_robot_choice", "g01_round_result", "g01_hand_action",
    "g01_hand_unavailable", "g01_end", "g01_rest", "g01_resume",
}


class StageEventLog(EventLog):
    """在通用 EventLog 上加 session_id / stage_id / event_type 三个字段。"""

    def __init__(self, path: str | Path, session_id: str, stage_id: str = "S1",
                 echo: bool = False):
        super().__init__(str(path), echo=echo)
        self.session_id = session_id
        self.stage_id = stage_id
        self.privacy_blocked = 0

    def log(self, event_type: str, **fields: Any) -> None:
        payload: Dict[str, Any] = {
            "event_type": event_type,
            "session_id": self.session_id,
            "stage_id": self.stage_id,
        }
        for key, value in fields.items():
            if key.lower() in FORBIDDEN_FIELDS:
                self.privacy_blocked += 1
                continue
            payload[key] = value
        # 旧工具读 event 字段；保留别名，最终 schema 以 event_type 为准。
        super().log(event_type, **payload)

    # ---------- 成人查看/清空 ----------
    def tail(self, limit: int = 200) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        rows: List[Dict[str, Any]] = []
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        for line in lines[-max(1, int(limit)):]:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def as_text(self, limit: int = 200) -> str:
        rows = self.tail(limit)
        return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)

    def clear(self) -> int:
        """清空日志，返回清空前的行数。只清事件，不碰其他文件。"""
        with self._lock:
            count = 0
            if self.path.exists():
                count = len(self.path.read_text(encoding="utf-8").splitlines())
                self.path.write_text("", encoding="utf-8")
        return count

    def count(self) -> int:
        if not self.path.exists():
            return 0
        with self._lock:
            return len(self.path.read_text(encoding="utf-8").splitlines())


def has_forbidden_field(rows: Iterable[Dict[str, Any]]) -> Optional[str]:
    """审计用：返回第一个违规字段名，没有则 None。"""
    for row in rows:
        for key in row:
            if key.lower() in FORBIDDEN_FIELDS:
                return key
    return None

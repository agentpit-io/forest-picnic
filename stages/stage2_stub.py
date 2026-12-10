"""阶段二占位：只显示“野餐篮还空着”，不做阶段二完整内容。

真正的阶段二会实现 stages.base.Stage 协议：start/stop，并由
状态机在 S1_TRANSITION 之后接管。当前只是一个可渲染的占位说明。
"""
from __future__ import annotations

from core.prompts import S2_STUB_01


class Stage2Stub:
    stage_id = "S2_STUB"
    prompt_id = S2_STUB_01
    is_placeholder = True
    title = "野餐篮"
    subtitle = "野餐篮还空着"

    def start(self) -> None:
        return None

    def stop(self, reason: str = "") -> None:
        return None

    def describe(self) -> dict:
        return {
            "stage_id": self.stage_id,
            "prompt_id": self.prompt_id,
            "placeholder": True,
            "title": self.title,
            "subtitle": self.subtitle,
        }

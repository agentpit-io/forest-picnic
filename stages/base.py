"""阶段接口占位：后续阶段实现同一组方法即可接入。

阶段一由 Stage1Machine + Stage1Controller 组成；
阶段二当前只有 Stage2Stub，用于转场占位。
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class Stage(Protocol):
    stage_id: str

    def start(self) -> None:
        ...

    def stop(self, reason: str = "") -> None:
        ...

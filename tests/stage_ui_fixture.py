"""阶段三~六 UI smoke 共用夹具：无头启动、截图、断言基本布局。"""
from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.config import DEFAULTS  # noqa: E402
from app_stages import build_stage  # noqa: E402


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def smoke_config(tmp: Path) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    cfg["voice"].update({"enabled": False, "mode": "silent"})
    cfg["voice_input"]["enabled"] = False
    cfg["hand"]["enabled"] = False
    cfg["camera"]["enabled"] = False
    for key in ("stage3", "stage4", "stage5", "stage6"):
        cfg[key].setdefault("vision_actions", {})["enabled"] = False
    cfg["ui"]["reduce_motion"] = True
    cfg["logging"]["path"] = str(tmp / "events.jsonl")
    cfg["logging"]["progress_path"] = str(tmp / "progress.json")
    cfg["reward_gestures"]["enabled"] = False
    return cfg


def run_smoke(testcase, stage_no: int, prompt_id: str, title: str,
              choices, screenshot_name: str):
    qapp = app()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        cfg = smoke_config(tmp)
        ctx = build_stage(stage_no, config=cfg)
        try:
            ctx.window.show()
            qapp.processEvents()
            ctx.controller.start()
            qapp.processEvents()
            QTest.qWait(30)
            testcase.assertEqual(
                ctx.controller.machine.last_normal_prompt_id, prompt_id)
            testcase.assertEqual(ctx.window.title_label.text(), title)
            visible = tuple(
                choice_id for choice_id, card
                in ctx.window.choice_panel._cards.items()
                if not card.isHidden())
            testcase.assertEqual(visible, tuple(choices))
            testcase.assertTrue(ctx.window.stop_btn.isVisible()
                                or not ctx.window.comm_widget.isHidden())
            testcase.assertTrue(ctx.window.choice_panel.height() >= 0)
            out = tmp / screenshot_name
            testcase.assertTrue(ctx.window.screenshot(str(out)))
            testcase.assertTrue(out.exists() and out.stat().st_size > 0)
            # 固定沟通栏按钮存在（可见性由状态控制）
            for button in (ctx.window.help_btn, ctx.window.no_btn,
                           ctx.window.rest_btn, ctx.window.stop_btn):
                testcase.assertIsNotNone(button)
            testcase.assertTrue(ctx.window.subtitle_label.text())
        finally:
            ctx.window.close()
            ctx.shutdown()

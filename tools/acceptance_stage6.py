"""阶段六无头验收：完整野餐→汇总→现实延伸→成人建议→击掌→今天结束。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage6.py --runs 1
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

from acceptance_common import (
    Checks, ROOT, audit_common, base_config, click_card, copy_events, rows,
    take_screenshot, visible_cards, wait_for, write_json,
)
from app_stages import build_stage
from core.session import Session
from core.state_machine_stage6 import Stage6State
from fake_hand_bridge import FakeHandBridge


def run_once(app, base: dict, run_no: int, stamp: str) -> dict:
    tmp = tempfile.TemporaryDirectory()
    from core.config import _deep_merge
    cfg = _deep_merge(base_config(), base)
    cfg["voice"].update({"enabled": True, "mode": "silent"})
    cfg["voice_input"]["enabled"] = False
    cfg["camera"]["enabled"] = False
    cfg["ui"]["reduce_motion"] = True
    cfg["stage6"].update({"summary_ms": 250, "summary_hold_ms": 300,
                          "scene_ms": 900, "hand_cue_ms": 40})
    cfg["reward_gestures"] = {"enabled": True, "pool": ["H07"],
                              "seed": 1, "max_per_stage": 1}
    cfg["hand"].update({"enabled": True, "timeout_s": 0.5})
    cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
    checks = Checks()

    with FakeHandBridge(touch_delay=0.2) as bridge:
        cfg["hand"]["url"] = bridge.url
        ctx = build_stage(6, config=cfg)
        # 携带前面阶段的选择：食物、找到的物品、布置进度、心情。
        session = Session.new()
        session.record_food("苹果")
        session.record_food("积木")
        session.record_found("cloth")
        session.record_layout("blanket", "child")
        session.record_layout("basket", "vision_high")
        session.record_mood("m_continue")
        ctx.controller.session = session
        ctx.events.session_id = session.session_id
        window = ctx.window
        window.show()
        app.processEvents()
        started = time.monotonic()
        ctx.controller.start()
        checks.add("启动后出现完整野餐场景",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage6State.S6_PICNIC, 2.0))
        checks.add("启动时随机庆祝手势一次（H07）",
                   wait_for(app, lambda: bool(rows(ctx, "reward_gesture_selected")), 2.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "celebrate"
                       for action in bridge.actions()), 2.0))
        checks.add("自动汇总前面阶段的选择",
                   wait_for(app, lambda: any(
                       row.get("prompt_id") == "S6_SUMMARY_01"
                       for row in rows(ctx, "stage6_prompt")), 2.0))
        checks.add("进入现实延伸选择",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage6State.S6_CHOOSE, 3.0))
        checks.add("图卡：幼儿园/家里/和朋友/今天结束",
                   visible_cards(window) == ["kindergarten", "home",
                                             "friends", "today_end"],
                   str(visible_cards(window)))
        checks.add("标题与辅助文字正确",
                   window.title_label.text() == "下一次，我们在哪里一起玩？"
                   and window.subtitle_label.text() == "下次在哪里？")
        take_screenshot(window, ROOT / "logs" / "stage6_acceptance.png")

        click_card(window, "home")
        checks.add("选择家里后出现家庭场景台词",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage6State.S6_SCENE, 1.0)
                   and window.subtitle_label.text() == "和家人准备野餐")
        checks.add("记录成人可执行的延伸建议",
                   bool(rows(ctx, "stage6_adult_suggestion"))
                   and "水果" in rows(ctx, "stage6_adult_suggestion")[-1]["suggestion"])
        checks.add("延伸场景可选击掌（H09）",
                   wait_for(app, lambda: any(
                       action.get("name") == "high_five"
                       for action in bridge.actions()), 2.0))
        checks.add("场景卡片显示延伸标签",
                   (window.scene.extension or {}).get("label") == "和家人准备野餐")

        checks.add("进入简短致谢",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage6State.S6_THANKS, 2.5)
                   and window.subtitle_label.text() == "谢谢你一起玩")
        click_card(window, "today_end")
        checks.add("今天结束是完整有效结果",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage6State.S6_END, 1.5)
                   and window.subtitle_label.text() == "今天结束")
        checks.add("结束执行 H08 安全归位",
                   wait_for(app, lambda: bridge.saw_stop(), 1.5))
        checks.add("结束保存故事进度",
                   any(row.get("ended") is True and row.get("game")
                       for row in rows(ctx, "progress_saved")))
        summary = ctx.controller.session.game_summary()
        checks.add("汇总携带食物/找到/布置/心情",
                   summary["foods"] == ["苹果", "积木"]
                   and summary["found_items"] == ["cloth"]
                   and summary["layout_count"] == 2
                   and summary["mood"] == "m_continue"
                   and summary["extension"]["key"] == "home")
        checks.add("不要求上传照片/视频",
                   not any(key in str(row) for row in rows(ctx)
                           for key in ("image", "photo", "video", "frame")))

        audit_common(checks, ctx, {"H05", "H07", "H08", "H09"}, bridge=bridge)
        events = copy_events(cfg, f"{stamp}_run{run_no}", "stage6")
        result = checks.as_dict()
        result.update({"run": run_no, "events": events,
                       "elapsed_s": round(time.monotonic() - started, 2)})
        window.close()
        ctx.shutdown()
    tmp.cleanup()
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config_full.yaml"))
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args(argv)
    from PySide6.QtWidgets import QApplication
    from core.config import load_config
    app = QApplication.instance() or QApplication([])
    base = load_config(args.config)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    results = []
    for index in range(1, max(1, args.runs) + 1):
        result = run_once(app, base, index, stamp)
        results.append(result)
        passed = sum(1 for check in result["checks"] if check["ok"])
        print(f"\n=== 阶段六第 {index} 轮 ===")
        for check in result["checks"]:
            print(f"{'✅' if check['ok'] else '❌'} {check['name']}"
                  f"{('（' + check['detail'] + '）') if check['detail'] else ''}")
        print(f"结果：{passed}/{len(result['checks'])} · "
              f"{'PASS' if result['ok'] else 'FAIL'}")
    out = write_json(ROOT / "logs" / f"acceptance_stage6_{stamp}.json", results)
    failed = [r for r in results if not r["ok"]]
    print(f"汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

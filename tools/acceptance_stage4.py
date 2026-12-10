"""阶段四无头验收：团团先来→轮到你→三个回合→击掌→转场→休息/停止。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage4.py --runs 1
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

from acceptance_common import (
    Checks, FakeVisionActions, ROOT, audit_common, base_config, click_card,
    copy_events, rows, take_screenshot, visible_cards, wait_for, write_json,
)
from app_stages import build_stage
from core.state_machine_stage4 import Stage4State
from fake_hand_bridge import FakeHandBridge
from services.vision_actions import VisionActionResult


def run_once(app, base: dict, run_no: int, stamp: str) -> dict:
    tmp = tempfile.TemporaryDirectory()
    from core.config import _deep_merge
    cfg = _deep_merge(base_config(), base)
    cfg["voice"].update({"enabled": True, "mode": "silent"})
    cfg["voice_input"]["enabled"] = False
    cfg["camera"]["enabled"] = False
    cfg["ui"]["reduce_motion"] = True
    cfg["stage4"].update({"intro_ms": 200, "tt_turn_ms": 250,
                          "placed_ms": 300, "transition_ms": 200,
                          "asr_retry_ms": 150, "hand_cue_ms": 40})
    cfg["stage4"]["vision_actions"].update({"enabled": True,
                                            "interval_ms": 0,
                                            "conflict_window_s": 0.05})
    cfg["reward_gestures"] = {"enabled": True, "pool": ["H07"],
                              "seed": 1, "max_per_stage": 1}
    cfg["hand"].update({"enabled": True, "timeout_s": 0.5})
    cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
    checks = Checks()

    with FakeHandBridge(touch_delay=0.2) as bridge:
        cfg["hand"]["url"] = bridge.url
        vision = FakeVisionActions([VisionActionResult(
            "place_item", 0.93, "blanket", "篮子")])
        ctx = build_stage(4, config=cfg, vision_override=vision)
        window = ctx.window
        window.show()
        app.processEvents()
        started = time.monotonic()
        ctx.controller.start()
        checks.add("启动后出现团团先来",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_INTRO, 2.0))
        checks.add("首屏图卡：轮到我/轮到团团/一起做",
                   "me" in visible_cards(window)
                   and "you" in visible_cards(window)
                   and "together" in visible_cards(window),
                   str(visible_cards(window)))
        checks.add("固定沟通栏可见",
                   all(not btn.isHidden() for btn in
                       (window.help_btn, window.no_btn,
                        window.rest_btn, window.stop_btn)))
        checks.add("团团回合指向摆放位置（H02）",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_TURN_TT, 2.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "point_left"
                       for action in bridge.actions()), 2.0))
        checks.add("自动轮到孩子并张开手掌（H05）",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_TURN_CHILD, 2.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "open_palm"
                       for action in bridge.actions()), 2.0))
        checks.add("轮到你时高亮可放区域",
                   window.subtitle_label.text() == "轮到你"
                   and visible_cards(window)[0] == "ready",
                   str(visible_cards(window)))
        take_screenshot(window, ROOT / "logs" / "stage4_acceptance.png")

        # 回合 1：触摸“放好啦”
        click_card(window, "ready")
        checks.add("第一回合完成并触发奖励手势",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_PLACED, 1.0)
                   and wait_for(app, lambda: bool(rows(ctx, "reward_gesture_selected")), 2.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "celebrate"
                       for action in bridge.actions()), 2.0))

        # 回合 2：摄像头确认物件在野餐布 ROI（不推断是谁放的）
        checks.add("第二回合重新轮到孩子",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_TURN_CHILD, 2.5))
        result = vision.detect_once()
        ctx.controller.on_vision_action(result)
        ctx.controller.on_vision_action(vision.detect_once())
        checks.add("视觉确认物件已放置（不推断操作人）",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_PLACED, 2.0)
                   and len(ctx.controller.machine.placed) == 2
                   and rows(ctx, "stage4_round_completed")[-1]["source"]
                   == "vision_high")
        checks.add("视觉事件只记录物件/区域，不记录身份",
                   all("identity" not in str(row) and "person" not in str(row)
                       for row in rows(ctx, "stage4_round_completed")))

        # 回合 3：成人共同完成，全部完成后击掌邀请
        checks.add("第三回合开始",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_TURN_CHILD, 2.5))
        click_card(window, "together")
        checks.add("三个回合全部完成",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_PLACED, 1.5)
                   and ctx.controller.machine.all_done
                   and len(ctx.controller.machine.placed) == 3)
        checks.add("全部完成后击掌邀请（H09）",
                   wait_for(app, lambda: any(
                       action.get("name") == "high_five"
                       for action in bridge.actions()), 2.0))
        checks.add("击掌触觉确认并播放 5 秒掌声",
                   wait_for(app, lambda: bool(rows(ctx, "stage4_highfive_success")), 3.0)
                   and bool(rows(ctx, "applause_played")
                            or rows(ctx, "applause_unavailable")))
        checks.add("儿童三个回合均被记录为已放置",
                   len(ctx.controller.session.game_summary()["layout"]) == 3)

        click_card(window, "continue")
        checks.add("进入转场并到心情阶段入口",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_TRANSITION, 1.0)
                   and wait_for(app, lambda: ctx.controller.machine.state
                                is Stage4State.S4_NEXT, 2.0))

        # 安全区：儿童手进入安全区立即暂停机械手
        ctx.controller.on_safety_event(True, detail="child_hand_in_zone")
        checks.add("儿童手进入安全区立即 H08",
                   wait_for(app, lambda: bridge.saw_stop(), 1.0)
                   and bool(rows(ctx, "safety_pause")))
        window.rest_btn.click()
        checks.add("休息进入安静页", wait_for(
            app, lambda: ctx.controller.machine.state
            is Stage4State.S4_PAUSE, 1.0))
        window.stop_btn.click()
        checks.add("停止平静结束并保存进度",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage4State.S4_END, 1.0)
                   and bool(rows(ctx, "session_end")))

        audit_common(checks, ctx,
                     {"H01", "H02", "H03", "H04", "H05", "H06", "H07",
                      "H08", "H09", "H10", "H11", "T01", "T02"},
                     bridge=bridge)
        events = copy_events(cfg, f"{stamp}_run{run_no}", "stage4")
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
        print(f"\n=== 阶段四第 {index} 轮 ===")
        for check in result["checks"]:
            print(f"{'✅' if check['ok'] else '❌'} {check['name']}"
                  f"{('（' + check['detail'] + '）') if check['detail'] else ''}")
        print(f"结果：{passed}/{len(result['checks'])} · "
              f"{'PASS' if result['ok'] else 'FAIL'}")
    out = write_json(ROOT / "logs" / f"acceptance_stage4_{stamp}.json", results)
    failed = [r for r in results if not r["ok"]]
    print(f"汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""阶段三无头验收：地图→提示→触摸探索→视觉找到→奖励手势→转场→休息/停止。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage3.py --runs 1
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
from core.state_machine_stage3 import Stage3State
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
    cfg["stage3"].update({"transition_ms": 200, "asr_retry_ms": 150,
                          "hand_cue_ms": 40, "explore_ms": 600000})
    cfg["stage3"]["vision_actions"].update({"enabled": True,
                                            "conflict_window_s": 0.05,
                                            "interval_ms": 0})
    cfg["reward_gestures"] = {"enabled": True, "pool": ["H07"],
                              "seed": 1, "max_per_stage": 1}
    cfg["hand"].update({"enabled": True, "timeout_s": 0.5})
    cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
    checks = Checks()

    with FakeHandBridge(touch_delay=0.2) as bridge:
        cfg["hand"]["url"] = bridge.url
        vision = FakeVisionActions([VisionActionResult(
            "point_center", 0.92, "center", "野餐布")])
        ctx = build_stage(3, config=cfg, vision_override=vision)
        window = ctx.window
        window.show()
        app.processEvents()
        started = time.monotonic()
        ctx.controller.start()
        checks.add("启动 3 秒内出现森林地图",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage3State.S3_EXPLORE, 3.0)
                   and time.monotonic() - started < 3.0)
        checks.add("首屏图卡：我找到了/给我提示/换一个",
                   visible_cards(window) == ["found", "hint", "change"],
                   str(visible_cards(window)))
        checks.add("标题与字幕正确",
                   window.title_label.text() == "一起找一找"
                   and window.subtitle_label.text() == "一起找野餐布")
        checks.add("固定沟通栏可见",
                   all(not btn.isHidden() for btn in
                       (window.help_btn, window.no_btn,
                        window.rest_btn, window.stop_btn)))
        take_screenshot(window, ROOT / "logs" / f"stage3_acceptance_{stamp}.png")
        # 交付要求的固定文件名
        take_screenshot(window, ROOT / "logs" / "stage3_acceptance.png")

        click_card(window, "hint")
        checks.add("提示出现并指向中间区域（H03）",
                   wait_for(app, lambda: ctx.controller.machine.last_prompt_id
                            == "S3_HINT_01", 1.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "point_center"
                       for action in bridge.actions()), 2.0))
        checks.add("提示文案温和", window.subtitle_label.text() == "看看中间")
        wait_for(app, lambda: False, 0.15)

        # 触摸地图上的非目标物品：中性命名，不判错。
        checks.add("触摸树叶被接纳", ctx.controller.choose("leaf", channel="touch"))
        checks.add("非目标探索用中性语言",
                   wait_for(app, lambda: window.subtitle_label.text()
                            == "你发现了树叶", 1.0)
                   and not any(word in window.subtitle_label.text()
                               for word in ("错误", "失败", "答错")))
        checks.add("非目标探索写入事件并标记 is_target=False",
                   bool(rows(ctx, "stage3_found"))
                   and rows(ctx, "stage3_found")[-1]["is_target"] is False)
        click_card(window, "continue")
        wait_for(app, lambda: ctx.controller.machine.state
                 is Stage3State.S3_EXPLORE, 1.0)
        wait_for(app, lambda: False, 0.12)

        # 摄像头动作：连续两次同结果才应用，找到目标。
        click_card(window, "found")
        wait_for(app, lambda: bool(rows(ctx, "stage3_scan_requested")), 1.0)
        wait_for(app, lambda: False, 0.12)
        click_card(window, "found")
        checks.add("视觉去抖后找到目标野餐布",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage3State.S3_FOUND, 2.0)
                   and "cloth" in ctx.controller.machine.found_items,
                   str(ctx.controller.machine.found_items))
        checks.add("目标反馈为“找到了！”",
                   window.subtitle_label.text() == "找到了！")
        checks.add("视觉结果不使用低置信度/伪造",
                   any(row.get("result") == "applied"
                       for row in rows(ctx, "stage3_vision_result")))
        checks.add("找到后触发一次奖励手势（H07）",
                   wait_for(app, lambda: bool(rows(ctx, "reward_gesture_selected")), 2.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "celebrate"
                       for action in bridge.actions()), 2.0))
        checks.add("同一阶段奖励手势只出现一次",
                   len(rows(ctx, "reward_gesture_selected")) == 1)
        take_screenshot(window, ROOT / "logs" / f"stage3_found_{stamp}.png")

        click_card(window, "next")
        checks.add("去野餐进入转场",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage3State.S3_TRANSITION, 1.0))
        checks.add("进入阶段四入口页",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage3State.S3_NEXT, 2.0))

        window.rest_btn.click()
        checks.add("休息立即进入安静页并 H08",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage3State.S3_PAUSE, 1.0)
                   and wait_for(app, lambda: bridge.saw_stop(), 1.5))
        window.stop_btn.click()
        checks.add("停止平静结束并保存进度",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage3State.S3_END, 1.0)
                   and bool(rows(ctx, "session_end")))

        audit_common(checks, ctx,
                     {"H01", "H02", "H03", "H04", "H05", "H06", "H07",
                      "H08", "H09", "H10", "H11", "T01", "T02"},
                     bridge=bridge)
        events = copy_events(cfg, f"{stamp}_run{run_no}", "stage3")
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
    app = QApplication.instance() or QApplication([])
    from core.config import load_config
    base = load_config(args.config)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    results = []
    for index in range(1, max(1, args.runs) + 1):
        result = run_once(app, base, index, stamp)
        results.append(result)
        passed = sum(1 for check in result["checks"] if check["ok"])
        print(f"\n=== 阶段三第 {index} 轮 ===")
        for check in result["checks"]:
            print(f"{'✅' if check['ok'] else '❌'} {check['name']}"
                  f"{('（' + check['detail'] + '）') if check['detail'] else ''}")
        print(f"结果：{passed}/{len(result['checks'])} · "
              f"{'PASS' if result['ok'] else 'FAIL'}")
    out = write_json(ROOT / "logs" / f"acceptance_stage3_{stamp}.json", results)
    failed = [r for r in results if not r["ok"]]
    print(f"汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

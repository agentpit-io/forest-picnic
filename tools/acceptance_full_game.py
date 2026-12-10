"""六阶段连续验收：阶段 1→6 一次跑通。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_full_game.py --runs 1

- 阶段一：你好 → 转场；
- 阶段二：放好啦 → 假视觉识别小汽车 → 确认 → 够了；
- 阶段三：触摸树叶 → 去野餐；
- 阶段四：两个回合 → 跳过；
- 阶段五：我想继续；
- 阶段六：今天结束，汇总前面阶段的选择。
任一检查失败，退出码非 0。
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

from acceptance_common import (
    Checks, FakeVision, FakeVisionActions, ROOT, base_config, click_card,
    rows, take_screenshot, wait_for, write_json,
)
from app_full import build_full_game
from fake_hand_bridge import FakeHandBridge
from services.vision_actions import VisionActionResult


def run_once(app, base: dict, run_no: int, stamp: str) -> dict:
    tmp = tempfile.TemporaryDirectory()
    from core.config import _deep_merge
    fast = {
        "app": {"stage_gap_ms": 200},
        "stage1": {"appear_ms": 200, "response_hold_ms": 200,
                   "look_ms": 2000, "hint_ms": 2000, "help_ms": 500,
                   "transition_ms": 200, "asr_retry_ms": 150,
                   "hand_cue_ms": 40},
        "stage2": {"transition_ms": 200, "asr_retry_ms": 150,
                   "hand_cue_ms": 40},
        "stage3": {"transition_ms": 200, "asr_retry_ms": 150,
                   "hand_cue_ms": 40, "explore_ms": 600000},
        "stage4": {"intro_ms": 120, "tt_turn_ms": 150, "placed_ms": 200,
                   "transition_ms": 200, "asr_retry_ms": 150,
                   "hand_cue_ms": 40},
        "stage5": {"done_ms": 200, "transition_ms": 200,
                   "asr_retry_ms": 150, "hand_cue_ms": 40},
        "stage6": {"summary_ms": 200, "summary_hold_ms": 250,
                   "scene_ms": 400, "hand_cue_ms": 40},
        "reward_gestures": {"enabled": True, "pool": ["H07"],
                            "seed": 1, "max_per_stage": 1},
        "hand": {"enabled": True, "timeout_s": 0.5},
        "ui": {"reduce_motion": True},
    }
    cfg = _deep_merge(base_config(), base)
    for key, value in fast.items():
        cfg[key] = _deep_merge(cfg.get(key, {}) or {}, value)
    cfg["voice"].update({"enabled": True, "mode": "silent"})
    cfg["voice_input"]["enabled"] = False
    cfg["camera"]["enabled"] = False
    cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
    checks = Checks()

    def vision_factory(stage_no):
        if stage_no == 2:
            return FakeVision(["小汽车"])
        if stage_no == 3:
            return FakeVisionActions([VisionActionResult(
                "point_center", 0.92, "center", "野餐布")])
        if stage_no == 4:
            return FakeVisionActions([VisionActionResult(
                "place_item", 0.92, "blanket", "野餐布")])
        return None

    with FakeHandBridge(touch_delay=0.2) as bridge:
        cfg["hand"]["url"] = bridge.url
        game = build_full_game(config=cfg, vision_factory=vision_factory,
                               start_stage=1)
        started = time.monotonic()
        try:
            ctx = game.current_ctx
            checks.add("阶段一启动并出现邀请",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S1_INVITE", 3.0))
            click_card(ctx.window, "hello")
            checks.add("阶段一「你好」进入转场",
                       wait_for(app, lambda: game.plan.stage_no == 2, 6.0))

            ctx = game.current_ctx
            checks.add("阶段二出现野餐篮",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S2_BASKET", 3.0))
            take_screenshot(ctx.window, ROOT / "logs" / "full_game_stage2.png")
            click_card(ctx.window, "ready")
            checks.add("阶段二假视觉识别并出确认卡",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S2_CONFIRM", 3.0))
            click_card(ctx.window, "yes")
            checks.add("阶段二确认后放入篮子",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S2_AFTER_ADD", 2.0)
                       and ctx.controller.machine.items == ["小汽车"])
            click_card(ctx.window, "enough")
            checks.add("阶段二进入下一阶段",
                       wait_for(app, lambda: game.plan.stage_no == 3, 5.0))

            ctx = game.current_ctx
            checks.add("阶段三出现森林地图",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S3_EXPLORE", 3.0))
            checks.add("阶段三触摸树叶被中性接纳",
                       ctx.controller.choose("leaf", channel="touch")
                       and wait_for(app, lambda: ctx.controller.machine.state.value
                                    == "S3_FOUND", 1.0))
            take_screenshot(ctx.window, ROOT / "logs" / "full_game_stage3.png")
            click_card(ctx.window, "next")
            checks.add("阶段三进入下一阶段",
                       wait_for(app, lambda: game.plan.stage_no == 4, 5.0))

            ctx = game.current_ctx
            checks.add("阶段四自动轮到孩子",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S4_TURN_CHILD", 4.0))
            click_card(ctx.window, "ready")
            checks.add("阶段四第一回合完成",
                       wait_for(app, lambda: len(ctx.controller.machine.placed) == 1, 2.0))
            checks.add("阶段四第二回合重新开始",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S4_TURN_CHILD", 3.0))
            take_screenshot(ctx.window, ROOT / "logs" / "full_game_stage4.png")
            click_card(ctx.window, "ready")
            checks.add("阶段四至少两个回合",
                       wait_for(app, lambda: len(ctx.controller.machine.placed) >= 2, 2.0))
            checks.add("阶段四允许跳过并进入下一阶段",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S4_TURN_CHILD", 3.0)
                       and click_card(ctx.window, "skip")
                       and wait_for(app, lambda: game.plan.stage_no == 5, 5.0))

            ctx = game.current_ctx
            checks.add("阶段五六张状态卡可用",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S5_ASK", 3.0))
            take_screenshot(ctx.window, ROOT / "logs" / "full_game_stage5.png")
            click_card(ctx.window, "m_continue")
            checks.add("阶段五继续进入下一阶段",
                       wait_for(app, lambda: game.plan.stage_no == 6, 5.0))

            ctx = game.current_ctx
            checks.add("阶段六完整野餐并邀请现实延伸",
                       wait_for(app, lambda: ctx.controller.machine.state.value
                                == "S6_CHOOSE", 4.0))
            take_screenshot(ctx.window, ROOT / "logs" / "full_game_stage6.png")
            click_card(ctx.window, "today_end")
            checks.add("阶段六今天结束并完成全流程",
                       wait_for(app, lambda: game.finished, 4.0))
            summary = game.session.game_summary()
            checks.add("会话携带食物/找到/布置/心情",
                       summary["foods"] == ["小汽车"]
                       and "leaf" in summary["found_items"]
                       and summary["layout_count"] >= 2
                       and summary["mood"] == "m_continue",
                       str(summary))
            checks.add("六阶段全部访问",
                       game.plan.visited == [1, 2, 3, 4, 5, 6],
                       str(game.plan.visited))
            checks.add("进度文件已保存",
                       (Path(cfg["logging"]["progress_path"])).exists())
        finally:
            game.shutdown()
    result = checks.as_dict()
    result.update({"run": run_no,
                   "elapsed_s": round(time.monotonic() - started, 2)})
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
        print(f"\n=== 六阶段连续第 {index} 轮 ===")
        for check in result["checks"]:
            print(f"{'✅' if check['ok'] else '❌'} {check['name']}"
                  f"{('（' + check['detail'] + '）') if check['detail'] else ''}")
        passed = sum(1 for check in result["checks"] if check["ok"])
        print(f"结果：{passed}/{len(result['checks'])} · "
              f"{'PASS' if result['ok'] else 'FAIL'}")
    out = write_json(ROOT / "logs" / f"acceptance_full_game_{stamp}.json", results)
    failed = [r for r in results if not r["ok"]]
    print(f"汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

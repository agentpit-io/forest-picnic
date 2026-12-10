"""阶段五无头验收：六张状态卡→不知道→休息→帮助/摸摸手→换一个→转场→停止。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage5.py --runs 1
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
from core.state_machine_stage5 import Stage5State
from fake_hand_bridge import FakeHandBridge


def run_once(app, base: dict, run_no: int, stamp: str) -> dict:
    tmp = tempfile.TemporaryDirectory()
    from core.config import _deep_merge
    cfg = _deep_merge(base_config(), base)
    cfg["voice"].update({"enabled": True, "mode": "silent"})
    cfg["voice_input"]["enabled"] = False
    cfg["camera"]["enabled"] = False
    cfg["ui"]["reduce_motion"] = True
    cfg["stage5"].update({"done_ms": 250, "transition_ms": 200,
                          "asr_retry_ms": 150, "hand_cue_ms": 40})
    cfg["parent_mode"]["touch_enabled"] = True
    cfg["reward_gestures"] = {"enabled": True, "pool": ["H07"],
                              "seed": 1, "max_per_stage": 1}
    cfg["hand"].update({"enabled": True, "timeout_s": 0.5})
    cfg["logging"]["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg["logging"]["progress_path"] = str(Path(tmp.name) / "progress.json")
    checks = Checks()

    with FakeHandBridge(touch_delay=0.2) as bridge:
        cfg["hand"]["url"] = bridge.url
        ctx = build_stage(5, config=cfg, vision_override=type(
            "NoVision", (), {"available": False, "detect_once": lambda self: None,
                             "close": lambda self: None})())
        window = ctx.window
        window.show()
        app.processEvents()
        started = time.monotonic()
        ctx.controller.start()
        checks.add("启动后出现六张状态卡",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_ASK, 2.0)
                   and visible_cards(window) == [
                       "m_continue", "m_rest", "m_help", "m_change",
                       "m_no", "m_unknown"],
                   str(visible_cards(window)))
        checks.add("标题与辅助文字正确",
                   window.title_label.text() == "现在，你想怎样？"
                   and window.subtitle_label.text() == "你想怎样？")
        checks.add("固定沟通栏可见",
                   all(not btn.isHidden() for btn in
                       (window.help_btn, window.no_btn,
                        window.rest_btn, window.stop_btn)))
        take_screenshot(window, ROOT / "logs" / "stage5_acceptance.png")

        click_card(window, "m_unknown")
        checks.add("“还不知道”也被接纳且不追问",
                   wait_for(app, lambda: ctx.controller.machine.last_prompt_id
                            == "S5_UNKNOWN_01", 1.0)
                   and window.subtitle_label.text() == "还不知道"
                   and len(visible_cards(window)) == 6)
        checks.add("心情事件只记录选择，不做情绪推断",
                   bool(rows(ctx, "stage5_mood"))
                   and all(row.get("mood") for row in rows(ctx, "stage5_mood")))

        click_card(window, "m_rest")
        checks.add("休息立即降低动画并 H08",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_REST, 1.0)
                   and wait_for(app, lambda: bridge.saw_stop(), 1.5)
                   and window.scene.calm)
        checks.add("休息时字幕安静、标题收起",
                   window.subtitle_label.text() == "休息"
                   and not window.title_label.isVisible())
        checks.add("休息不再起新语音",
                   any(row.get("event_type") == "voice_suppressed"
                       and row.get("prompt_id") == "S5_REST_01"
                       for row in rows(ctx)))

        click_card(window, "continue")
        checks.add("休息后回到状态卡", wait_for(
            app, lambda: ctx.controller.machine.state is Stage5State.S5_ASK, 1.0))

        click_card(window, "m_help")
        checks.add("帮助进入支持页并张开手掌（H05）",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_HELP, 1.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "open_palm"
                       for action in bridge.actions()), 2.0))
        click_card(window, "comfort")
        checks.add("可选 T02 掌心安慰位",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_COMFORT, 1.0)
                   and wait_for(app, lambda: any(
                       action.get("name") == "comfort_touch"
                       for action in bridge.actions()), 2.0))
        checks.add("触摸后同步温和反馈，不驱动机械动作",
                   wait_for(app, lambda: bool(rows(ctx, "stage5_comfort_success")), 3.0)
                   and window.subtitle_label.text() == "谢谢你")

        click_card(window, "m_change")
        checks.add("换一个提供两种替代玩法",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_CHANGE, 1.0)
                   and visible_cards(window) == ["story", "look"],
                   str(visible_cards(window)))
        click_card(window, "story")
        checks.add("替代玩法后被记录并进入转场",
                   wait_for(app, lambda: rows(ctx, "stage5_alternative")
                            and ctx.controller.machine.state
                            is Stage5State.S5_TRANSITION, 2.0))
        checks.add("转场到走进生活入口",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_NEXT, 2.0))
        checks.add("心情选择写入会话",
                   ctx.controller.session.game_summary()["mood"] is not None,
                   str(ctx.controller.session.game_summary()["mood"]))

        window.rest_btn.click()
        checks.add("阶段入口仍可休息", wait_for(
            app, lambda: ctx.controller.machine.state is Stage5State.S5_REST, 1.0))
        window.stop_btn.click()
        checks.add("停止平静结束并保存进度",
                   wait_for(app, lambda: ctx.controller.machine.state
                            is Stage5State.S5_END, 1.0)
                   and bool(rows(ctx, "session_end")))

        audit_common(checks, ctx,
                     {"H05", "H07", "H08", "T02"}, bridge=bridge)
        all_rows = rows(ctx)
        checks.add("日志无情绪/注视/能力评分字段",
                   not any(key in str(row) for row in all_rows
                           for key in ("emotion", "gaze", "attention",
                                       "ability", "score")))
        events = copy_events(cfg, f"{stamp}_run{run_no}", "stage5")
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
        print(f"\n=== 阶段五第 {index} 轮 ===")
        for check in result["checks"]:
            print(f"{'✅' if check['ok'] else '❌'} {check['name']}"
                  f"{('（' + check['detail'] + '）') if check['detail'] else ''}")
        print(f"结果：{passed}/{len(result['checks'])} · "
              f"{'PASS' if result['ok'] else 'FAIL'}")
    out = write_json(ROOT / "logs" / f"acceptance_stage5_{stamp}.json", results)
    failed = [r for r in results if not r["ok"]]
    print(f"汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

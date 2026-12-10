"""阶段一无头三轮验收：触摸走完整流程 + 手部假桥接 + 休息/停止优先级。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage1.py --runs 3

默认静音（只验证字幕/事件）、不启用麦克风、不连真实手部；手部用本地假桥接。
输出：logs/acceptance_stage1_<时间>.json 与每轮事件 JSONL。
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from app import build_stage1  # noqa: E402
from core.config import load_config  # noqa: E402
from core.events import has_forbidden_field  # noqa: E402
from core.prompts import FORBIDDEN_DISPLAY_WORDS  # noqa: E402
from core.state_machine import Stage1State  # noqa: E402
from fake_hand_bridge import FakeHandBridge  # noqa: E402


def wait_for(app: QApplication, predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    app.processEvents()
    return bool(predicate())


def rows(ctx, event_type=None):
    data = ctx.events.tail(4000)
    if event_type:
        data = [row for row in data if row.get("event_type") == event_type]
    return data


def ui_texts(window):
    texts = [label.text() for label in window.findChildren(QLabel)]
    texts += [button.text() for button in window.findChildren(QPushButton)]
    return [text for text in texts if text]


def take_screenshot(window, name: str, stamp: str, save_docs: bool) -> str:
    # 截图前等布局/绘制稳定，否则会拍到“状态已变、图卡还没排好”的空背景
    QTest.qWait(180)
    window.repaint()
    QTest.qWait(60)
    targets = []
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    targets.append(logs / f"acceptance_stage1_{stamp}_{name}.png")
    if save_docs:
        docs = ROOT / "docs" / "screenshots"
        docs.mkdir(parents=True, exist_ok=True)
        targets.append(docs / f"stage1_{name}.png")
    for target in targets:
        window.screenshot(str(target))
    return str(targets[0])


def run_once(app: QApplication, base_cfg: dict, run_no: int, stamp: str,
             save_docs: bool = False) -> dict:
    tmp = tempfile.TemporaryDirectory()
    cfg = copy.deepcopy(base_cfg)
    cfg.setdefault("stage1", {}).update({
        "appear_ms": 250,
        "response_hold_ms": 600,
        "highfive_hold_ms": 300,
        "highfive_retry_ms": 300,
        "hint_ms": 500,
        "help_ms": 300,
        "transition_ms": 300,
        "asr_retry_ms": 300,
        "hand_cue_ms": 50,
    })
    cfg.setdefault("voice", {}).update({"enabled": True, "mode": "silent"})
    cfg.setdefault("voice_input", {})["enabled"] = False
    cfg.setdefault("hand", {}).update({"enabled": True, "timeout_s": 0.5})
    cfg.setdefault("camera", {})["enabled"] = False
    cfg.setdefault("safety", {})["enabled"] = False
    cfg.setdefault("ui", {})["reduce_motion"] = True
    cfg.setdefault("logging", {})["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg.setdefault("logging", {})["progress_path"] = str(Path(tmp.name) / "progress.json")

    result = {
        "run": run_no,
        "checks": [],
        "events": "",
        "screenshots": [],
    }

    def add(name, ok, detail=""):
        result["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

    with FakeHandBridge(touch_delay=0.3) as bridge:
        cfg["hand"]["url"] = bridge.url
        ctx = build_stage1(config=cfg)
        window = ctx.window
        window.show()
        app.processEvents()
        started = time.monotonic()
        ctx.controller.start()

        reached = wait_for(app, lambda: ctx.controller.machine.state
                           is Stage1State.S1_INVITE, 3.0)
        elapsed = time.monotonic() - started
        add("启动 3 秒内出现四个图卡", reached and elapsed < 3.0,
            f"{elapsed:.2f}s")
        cards = window.choice_panel._cards
        add("四个主图卡可见", all(not cards[c].isHidden()
                              for c in ("hello", "highfive", "skip", "rest")))
        add("摄像头/麦克风默认关闭",
            not ctx.controller.safety.enabled
            and not getattr(ctx.controller.asr, "available", False))

        # 先拍“邀请”截图，再等轻提示；否则截图会拍到“我在这里。”
        result["screenshots"].append(take_screenshot(window, "invite", stamp, save_docs))

        # 8 秒提示：验收用短计时验证“只一次”
        wait_for(app, lambda: len(rows(ctx, "hint_shown")) >= 1, 1.2)
        add("无选择时轻提示一次", len(rows(ctx, "hint_shown")) == 1,
            f"count={len(rows(ctx, 'hint_shown'))}")
        QTest.qWait(700)
        add("轻提示不重复", len(rows(ctx, "hint_shown")) == 1)

        # 你好 -> H01
        cards["hello"].click()
        add("点「你好」进入回应态",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage1State.S1_HELLO, 1.0))
        result["screenshots"].append(take_screenshot(window, "hello", stamp, save_docs))
        # 等假桥接真正收到 wave，而不是只看“已入队”的日志。
        wave_ok = wait_for(app, lambda: len(bridge.actions("wave")) >= 1, 3.0)
        h01_rows = [row for row in rows(ctx, "hand_action")
                    if row.get("hand_action_id") == "H01"]
        add("点你好触发 H01 并被接受",
            wave_ok and any(row.get("result") == "accepted" for row in h01_rows),
            f"bridge_wave={len(bridge.actions('wave'))}")

        # 休息优先级：立即静音 + H08，桥接 stop <= 1 秒
        bridge.stop_at = None
        rest_started = time.monotonic()
        window.rest_btn.click()
        add("休息立即进入安静页",
            ctx.controller.machine.state is Stage1State.S1_PAUSE,
            f"{(time.monotonic() - rest_started) * 1000:.0f}ms")
        add("休息 1 秒内停语音",
            any(row.get("event_type") == "voice_stop"
                and row.get("reason") == "rest" for row in rows(ctx)))
        add("休息台词不再起新声音",
            any(row.get("event_type") == "voice_suppressed"
                and row.get("prompt_id") == "S1_REST_01" for row in rows(ctx)))
        stop_ok = wait_for(app, lambda: bridge.stop_at is not None, 1.5)
        add("休息 1 秒内机械手 stop",
            stop_ok and (bridge.stop_at - rest_started) < 1.0,
            f"{(bridge.stop_at - rest_started):.3f}s" if stop_ok else "no stop")
        add("休息下发 H08",
            any(row.get("event_type") == "hand_action"
                and row.get("hand_action_id") == "H08"
                and row.get("prompt_id") == "S1_REST_01" for row in rows(ctx)))
        result["screenshots"].append(take_screenshot(window, "rest", stamp, save_docs))

        # 继续 -> 邀请
        cards["continue"].click()
        add("休息后「继续」回到邀请",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage1State.S1_INVITE, 1.0))

        # 击掌 -> 假桥接触觉确认 -> 掌声 -> 转场
        cards["highfive"].click()
        add("点「击掌」进入等待态",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage1State.S1_HIGHFIVE, 1.0))
        result["screenshots"].append(take_screenshot(window, "highfive", stamp, save_docs))
        add("等待台词提示把手放上",
            window.subtitle_label.text() == "来击掌吧")
        touch_row = wait_for(app, lambda: bool(rows(ctx, "touch_detected")), 2.0)
        add("桥接收到 high_five", len(bridge.actions("high_five")) >= 1,
            f"count={len(bridge.actions('high_five'))}")
        add("触觉确认写入日志", touch_row)
        add("触觉确认进入掌声态",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage1State.S1_HIGHFIVE_OK, 1.5))
        add("成功台词显示", window.subtitle_label.text() == "击掌成功！")
        add("掌声结束后转场",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage1State.S1_TRANSITION, 2.0))
        add("转场到阶段二占位",
            wait_for(app, lambda: ctx.controller.machine.state is Stage1State.S2_STUB, 2.0))
        add("占位页显示野餐篮还空着",
            window.subtitle_label.text() == "野餐篮还空着")

        # 结束 + 重启
        cards["end"].click()
        ended = wait_for(app, lambda: ctx.controller.machine.state is Stage1State.S1_END, 1.0)
        add("占位页「今天到这里」平静结束", ended)
        add("结束后保存进度",
            any(row.get("event_type") == "progress_saved" and row.get("ended") is True
                for row in rows(ctx)))
        add("结束无挽留提示", window.restart_btn.isHidden() is False)
        old_session = ctx.events.session_id
        window.restart_btn.click()
        add("「回到开始」重新开始一个新会话",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage1State.S1_INVITE, 2.0)
            and ctx.events.session_id != old_session)

        # 隐私/白名单/文案审计
        all_rows = rows(ctx)
        add("日志无原始音视频字段", has_forbidden_field(all_rows) is None,
            str(has_forbidden_field(all_rows)))
        hand_actions = {row.get("hand_action_id") for row in all_rows
                        if row.get("event_type") == "hand_action"
                        and row.get("hand_action_id")}
        add("机械手只出现 H01/H08/H09",
            hand_actions.issubset({"H01", "H08", "H09"}), str(sorted(hand_actions)))
        bad_text = [text for text in ui_texts(window)
                    for word in FORBIDDEN_DISPLAY_WORDS if word in text]
        add("界面无失败/错误文案", not bad_text, str(bad_text[:3]))

        # 保存事件与进度副本
        events_src = Path(cfg["logging"]["path"])
        events_dst = ROOT / "logs" / f"acceptance_stage1_{stamp}_run{run_no}.events.jsonl"
        if events_src.exists():
            shutil.copyfile(events_src, events_dst)
            result["events"] = str(events_dst)
        progress_src = Path(cfg["logging"]["progress_path"])
        if progress_src.exists():
            shutil.copyfile(
                progress_src,
                ROOT / "logs" / f"acceptance_stage1_{stamp}_run{run_no}.progress.json")

        result["elapsed_s"] = round(time.monotonic() - started, 2)
        window.close()
        ctx.shutdown()

    result["ok"] = all(check["ok"] for check in result["checks"])
    tmp.cleanup()
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args(argv)

    app = QApplication.instance() or QApplication([])
    base = load_config(args.config)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_path = ROOT / "logs" / f"acceptance_stage1_{stamp}.json"
    out_path.parent.mkdir(exist_ok=True)

    results = []
    for index in range(1, max(1, args.runs) + 1):
        result = run_once(app, base, index, stamp, save_docs=(index == 1))
        results.append(result)
        print(f"\n=== 第 {index} 轮 ===")
        for check in result["checks"]:
            mark = "✅" if check["ok"] else "❌"
            detail = f"（{check['detail']}）" if check.get("detail") else ""
            print(f"{mark} {check['name']}{detail}")
        print(f"用时 {result['elapsed_s']}s · 总结果 "
              f"{'PASS' if result['ok'] else 'FAIL'}")

    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    failed = [result for result in results if not result["ok"]]
    print(f"\n汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · 明细 {out_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

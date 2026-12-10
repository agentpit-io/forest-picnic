"""阶段二无头验收：首屏→放玩具→识别确认→够了→转场→帮助/休息/停止。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_stage2.py --runs 3

- 主路径是「孩子把真实玩具放进篮子 → 点放好啦 → 识别 → 确认 → 反馈」；
- 验收用可替换的假识别器返回「小汽车 / 积木」，不写死苹果香蕉；
- 手部用本地假桥接（H05/H08 以及第一件 OK、第二件击掌、先不放碰拳）；
- 语音静音（只验证字幕/事件）、麦克风关闭、真实摄像头关闭；
- 输出 logs/acceptance_stage2_<时间>.json、每轮事件 JSONL；
- 第一轮写 3 张交付截图 docs/screenshots/stage2_basket|added|help.png。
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

from app_stage2 import build_stage2  # noqa: E402
from core.config import load_config  # noqa: E402
from core.events import has_forbidden_field  # noqa: E402
from core.prompts import FORBIDDEN_DISPLAY_WORDS  # noqa: E402
from core.state_machine_stage2 import Stage2State  # noqa: E402
from fake_hand_bridge import FakeHandBridge  # noqa: E402
from services.vision_stage2 import VisionResult  # noqa: E402


class FakeVision:
    """验收用识别器：孩子点「放好啦」后依次返回两件真实玩具。"""

    available = True

    def __init__(self, labels):
        self._labels = list(labels)

    def scan_once(self):
        if not self._labels:
            return None
        return VisionResult(self._labels.pop(0), 0.92, "high")

    def close(self):
        self.available = False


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
    data = ctx.events.tail(5000)
    if event_type:
        data = [row for row in data if row.get("event_type") == event_type]
    return data


def ui_texts(window):
    texts = [label.text() for label in window.findChildren(QLabel)]
    texts += [button.text() for button in window.findChildren(QPushButton)]
    return [text for text in texts if text]


def take_screenshot(window, name: str, stamp: str, save_docs: bool) -> str:
    QTest.qWait(180)
    window.repaint()
    QTest.qWait(60)
    targets = []
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    targets.append(logs / f"acceptance_stage2_{stamp}_{name}.png")
    if save_docs:
        docs = ROOT / "docs" / "screenshots"
        docs.mkdir(parents=True, exist_ok=True)
        targets.append(docs / f"stage2_{name}.png")
    for target in targets:
        window.screenshot(str(target))
    return str(targets[0])


def visible_cards(window):
    return [choice_id for choice_id, card in window.choice_panel._cards.items()
            if not card.isHidden()]


def run_once(app: QApplication, base_cfg: dict, run_no: int, stamp: str,
             save_docs: bool = False) -> dict:
    tmp = tempfile.TemporaryDirectory()
    cfg = copy.deepcopy(base_cfg)
    cfg.setdefault("stage2", {}).update({
        "transition_ms": 300,
        "asr_retry_ms": 300,
        "hand_cue_ms": 50,
    })
    cfg["stage2"].setdefault("vision", {})["enabled"] = True
    cfg["stage2"]["vision"]["interval_ms"] = 600000  # 验收只用「放好啦」手动触发
    cfg.setdefault("voice", {}).update({"enabled": True, "mode": "silent"})
    cfg.setdefault("voice_input", {})["enabled"] = False
    cfg.setdefault("hand", {}).update({"enabled": True, "timeout_s": 0.5})
    cfg.setdefault("camera", {})["enabled"] = False
    cfg.setdefault("safety", {})["enabled"] = False
    cfg.setdefault("ui", {})["reduce_motion"] = True
    cfg.setdefault("logging", {})["path"] = str(Path(tmp.name) / "events.jsonl")
    cfg.setdefault("logging", {})["progress_path"] = str(Path(tmp.name) / "progress.json")

    result = {"run": run_no, "checks": [], "events": "", "screenshots": []}

    def add(name, ok, detail=""):
        result["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

    with FakeHandBridge() as bridge:
        cfg["hand"]["url"] = bridge.url
        ctx = build_stage2(config=cfg,
                           vision_override=FakeVision(["小汽车", "积木"]))
        window = ctx.window
        window.show()
        app.processEvents()
        started = time.monotonic()
        ctx.controller.start()

        reached = wait_for(app, lambda: ctx.controller.machine.state
                           is Stage2State.S2_BASKET, 3.0)
        elapsed = time.monotonic() - started
        add("启动 3 秒内出现野餐篮首屏", reached and elapsed < 3.0,
            f"{elapsed:.2f}s")
        add("首屏主卡：放好啦 / 先不放",
            visible_cards(window) == ["ready", "none"])
        add("固定沟通栏：帮助/不要/休息/停止",
            all(not button.isHidden() for button in
                (window.help_btn, window.no_btn, window.rest_btn, window.stop_btn)))
        add("标题与字幕正确",
            window.title_label.text() == "野餐篮放什么？"
            and window.subtitle_label.text() == "把玩具放进篮子")
        add("主图卡 ≥220×130、文字 32px",
            all(window.choice_panel._cards[c].minimumWidth() >= 220
                and window.choice_panel._cards[c].minimumHeight() >= 130
                and "font-size:32px" in window.choice_panel._cards[c].styleSheet()
                for c in ("ready", "none")))
        result["screenshots"].append(take_screenshot(window, "basket", stamp, save_docs))

        # 真实玩具 → 点放好啦 → 识别 → 确认 → 篮子出现
        window.choice_panel._cards["ready"].click()
        add("点放好啦开始识别",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_CONFIRM
                     or window.subtitle_label.text() == "我看看…", 1.0))
        confirmed = wait_for(
            app, lambda: ctx.controller.machine.state is Stage2State.S2_CONFIRM, 3.0)
        add("识别后先出确认卡，不直接放篮子", confirmed)
        add("确认卡显示识别到的中文物品",
            confirmed and window.subtitle_label.text() == "你放了小汽车。对吗？")
        add("识别事件写入",
            any(row.get("result") == "confirm" and row.get("item") == "小汽车"
                for row in rows(ctx, "stage2_vision_result")))
        window.choice_panel._cards["yes"].click()
        add("确认后进入「继续放/够了/换一个」",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_AFTER_ADD, 1.5))
        add("篮子出现小汽车标签",
            tuple(window.scene.items) == ("小汽车",)
            and tuple(ctx.controller.machine.items) == ("小汽车",))
        add("团团说对应台词", window.subtitle_label.text() == "小汽车放进篮子啦")
        add("显示继续放/够了/换一个",
            visible_cards(window) == ["continue", "enough", "change"])
        add("basket_added 事件写入",
            any(row.get("item") == "小汽车" for row in rows(ctx, "stage2_basket_added")))
        result["screenshots"].append(take_screenshot(window, "added", stamp, save_docs))

        # 第一件：OK 手势 + 掌声
        add("第一件道具触发 OK 手势（H10）",
            wait_for(app, lambda: any(row.get("hand_action_id") == "H10"
                                      for row in rows(ctx, "hand_action"))
                     and any(action.get("name") == "ok_sign"
                             for action in bridge.actions()), 3.0))
        add("第一件道具播放掌声",
            wait_for(app, lambda: bool(rows(ctx, "applause_played")
                                       or rows(ctx, "applause_unavailable")), 2.0))

        # 第二件：再放一个实物 → 击掌邀请 + 触觉确认后掌声
        window.choice_panel._cards["continue"].click()
        add("继续放回到篮子", wait_for(
            app, lambda: ctx.controller.machine.state is Stage2State.S2_BASKET, 1.0))
        window.choice_panel._cards["ready"].click()
        add("第二件识别后出现确认卡",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_CONFIRM, 3.0)
            and window.subtitle_label.text() == "你放了积木。对吗？")
        window.choice_panel._cards["yes"].click()
        add("积木放入后触发击掌（H09）",
            wait_for(app, lambda: any(row.get("hand_action_id") == "H09"
                                      for row in rows(ctx, "hand_action"))
                     and any(action.get("name") == "high_five"
                             for action in bridge.actions()), 3.0))
        add("击掌触觉确认并给掌声",
            wait_for(app, lambda: bool(rows(ctx, "stage2_highfive_success"))
                     and bool(rows(ctx, "applause_played")
                              or rows(ctx, "applause_unavailable")), 3.0))

        window.choice_panel._cards["enough"].click()
        add("点够了进入转场",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_TRANSITION, 1.5))
        add("转场台词正确", window.subtitle_label.text() == "去找找还需要什么")
        add("转场事件写入", bool(rows(ctx, "stage2_transition")))
        add("进入阶段三占位页",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_NEXT, 2.0))
        add("占位页只显示「下一站：一起探索」",
            window.subtitle_label.text() == "下一站：一起探索"
            and visible_cards(window) == ["end"])
        window.choice_panel._cards["end"].click()
        add("占位页可平静结束",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_END, 1.5))
        add("结束时保存进度",
            any(row.get("event_type") == "progress_saved" and row.get("ended") is True
                for row in rows(ctx)))
        add("结束后出现「回到本关开始」", not window.restart_btn.isHidden())

        # 重新开始 → 帮助（H05）→ 休息（H08/stop）→ 停止
        old_session = ctx.events.session_id
        window.restart_btn.click()
        add("回到开始后是新会话、空篮子",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_BASKET, 2.0)
            and ctx.events.session_id != old_session
            and ctx.controller.machine.items == [])

        # 先不放：碰拳邀请 + 触觉确认
        window.choice_panel._cards["none"].click()
        add("先不放进入碰拳（H11）",
            wait_for(app, lambda: any(row.get("hand_action_id") == "H11"
                                      for row in rows(ctx, "hand_action"))
                     and any(action.get("name") == "fist_bump"
                             for action in bridge.actions()), 3.0))
        add("碰拳触觉确认",
            wait_for(app, lambda: bool(rows(ctx, "stage2_fist_bump_success")), 3.0))
        window.choice_panel._cards["continue"].click()
        add("碰拳后回到篮子", wait_for(
            app, lambda: ctx.controller.machine.state is Stage2State.S2_BASKET, 1.0))

        window.help_btn.click()
        add("帮助进入简化选项",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_HELP, 1.0))
        add("帮助只保留放好啦/先不放/继续选",
            visible_cards(window) == ["ready", "none", "continue"])
        add("帮助放大放好啦",
            window.choice_panel._cards["ready"].emphasized
            and window.choice_panel._cards["ready"].minimumWidth() >= 300)
        add("假桥接收到 open_palm（H05）",
            wait_for(app, lambda: len(bridge.actions("open_palm")) >= 1, 2.0))
        add("H05 被桥接接受",
            any(row.get("event_type") == "hand_action"
                and row.get("hand_action_id") == "H05"
                and row.get("result") == "accepted" for row in rows(ctx)))
        result["screenshots"].append(take_screenshot(window, "help", stamp, save_docs))

        bridge.stop_at = None
        rest_started = time.monotonic()
        window.rest_btn.click()
        add("休息立即进入安静页",
            ctx.controller.machine.state is Stage2State.S2_PAUSE,
            f"{(time.monotonic() - rest_started) * 1000:.0f}ms")
        add("休息 1 秒内停语音",
            any(row.get("event_type") == "voice_stop" and row.get("reason") == "rest"
                for row in rows(ctx)))
        add("休息台词不再起新声音",
            any(row.get("event_type") == "voice_suppressed"
                and row.get("prompt_id") == "S2_REST_01" for row in rows(ctx)))
        stop_ok = wait_for(app, lambda: bridge.stop_at is not None, 1.5)
        add("休息 1 秒内机械手 stop",
            stop_ok and (bridge.stop_at - rest_started) < 1.0,
            f"{(bridge.stop_at - rest_started):.3f}s" if stop_ok else "no stop")
        add("休息下发 H08",
            any(row.get("event_type") == "hand_action"
                and row.get("hand_action_id") == "H08"
                and row.get("prompt_id") == "S2_REST_01" for row in rows(ctx)))

        window.choice_panel._cards["continue"].click()
        add("休息后继续回到野餐篮",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_BASKET, 1.0))
        window.stop_btn.click()
        add("停止平静结束",
            wait_for(app, lambda: ctx.controller.machine.state
                     is Stage2State.S2_END, 1.0))
        add("停止保存进度并结束会话",
            any(row.get("event_type") == "session_end" for row in rows(ctx)))
        add("停止下发 H08",
            any(row.get("event_type") == "hand_action"
                and row.get("hand_action_id") == "H08"
                and row.get("prompt_id") == "S2_STOP_01" for row in rows(ctx)))

        # 审计：机械手、隐私、文案
        all_rows = rows(ctx)
        hand_ids = {row.get("hand_action_id") for row in all_rows
                    if row.get("event_type") == "hand_action"
                    and row.get("hand_action_id")}
        add("机械手只出现白名单动作",
            hand_ids.issubset({"H02", "H03", "H04", "H05", "H08",
                               "H09", "H10", "H11"}),
            str(sorted(hand_ids)))
        bridge_actions = {data.get("name") for data in bridge.actions()}
        add("假桥接只收到白名单动作（指向/张掌/庆祝/击掌）",
            bridge_actions.issubset({"open_palm", "rest", "ok_sign",
                                     "high_five", "fist_bump",
                                     "point_left", "point_center",
                                     "point_right", "celebrate"}),
            str(sorted(bridge_actions)))
        add("假桥接收到 stop（H08 归位）", bridge.saw_stop())
        add("日志无原始音视频字段", has_forbidden_field(all_rows) is None,
            str(has_forbidden_field(all_rows)))
        add("选择后出现指向动作（H02/H03/H04）",
            bool(hand_ids & {"H02", "H03", "H04"}),
            str(sorted(hand_ids & {"H02", "H03", "H04"})))
        bad_text = [text for text in ui_texts(window)
                    for word in FORBIDDEN_DISPLAY_WORDS if word in text]
        add("界面无失败/错误/倒计时文案", not bad_text, str(bad_text[:3]))

        # 保存事件与进度副本
        events_src = Path(cfg["logging"]["path"])
        events_dst = ROOT / "logs" / f"acceptance_stage2_{stamp}_run{run_no}.events.jsonl"
        if events_src.exists():
            shutil.copyfile(events_src, events_dst)
            result["events"] = str(events_dst)
        progress_src = Path(cfg["logging"]["progress_path"])
        if progress_src.exists():
            shutil.copyfile(
                progress_src,
                ROOT / "logs" / f"acceptance_stage2_{stamp}_run{run_no}.progress.json")

        result["elapsed_s"] = round(time.monotonic() - started, 2)
        window.close()
        ctx.shutdown()

    result["ok"] = all(check["ok"] for check in result["checks"])
    tmp.cleanup()
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config_stage2.yaml"))
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args(argv)

    app = QApplication.instance() or QApplication([])
    base = load_config(args.config)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_path = ROOT / "logs" / f"acceptance_stage2_{stamp}.json"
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

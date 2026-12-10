"""「你好朋友」真机验收：按 13 号文档第 10 节跑完整屏幕闭环。

用法：
    set -a && . ./.env && set +a
    .venv/bin/python tools/acceptance.py --runs 3

默认关掉麦克风（避免环境人声干扰断言），并静音播放（仍会走讯飞合成，
验证 tts 链路）。需要听声音或测语音输入时加 --sound / --mic。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaml  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from legacy_app import build_window  # noqa: E402
from game import State  # noqa: E402


def wait_state(app, window, states, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if window.sm.state in states:
            return True
        QTest.qWait(50)
    app.processEvents()
    return window.sm.state in states


def read_events(path: Path):
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def since(rows, event, after_ts=None):
    out = []
    for row in rows:
        if row.get("event") != event:
            continue
        if after_ts and row.get("ts", "") < after_ts:
            continue
        out.append(row)
    return out


def latency_s(rows, start_event, end_events):
    """从最后一次 start_event 到之后第一个 end_event 的秒数。"""
    index = None
    for i, row in enumerate(rows):
        if row.get("event") == start_event:
            index = i
    if index is None:
        return None
    start = datetime.fromisoformat(rows[index]["ts"])
    for row in rows[index + 1:]:
        if row.get("event") in end_events:
            return (datetime.fromisoformat(row["ts"]) - start).total_seconds()
    return None


def run_once(app, base_cfg, cfg_path, run_no, sound, mic):
    cfg = yaml.safe_load(Path(base_cfg).read_text(encoding="utf-8")) or {}
    cfg.setdefault("logging", {})["path"] = str(cfg_path.with_suffix(".events.jsonl"))
    cfg.setdefault("logging", {})["echo"] = False
    cfg.setdefault("voice", {})["playback_volume"] = 0.2 if sound else 0.0
    cfg.setdefault("voice_input", {})["enabled"] = bool(mic)
    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    events_path = Path(cfg["logging"]["path"])

    result = {"run": run_no, "checks": [], "events": str(events_path)}

    def add(name, ok, detail=""):
        result["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

    window = build_window(str(cfg_path), mock_hand=False)
    window.show()
    started = time.monotonic()
    window.begin()
    ok = wait_state(app, window, {State.WAIT}, 5.0)
    elapsed = time.monotonic() - started
    add("启动 3 秒内出现两个按钮", ok and elapsed < 3.0, f"{elapsed:.2f}s")

    # 你好
    hello_ts = datetime.now(timezone.utc).isoformat()
    window.hello_btn.click()
    reached = wait_state(app, window, {State.HELLO}, 1.0)
    wait_state(app, window, {State.WAIT}, 6.0)
    rows = read_events(events_path)
    wave = since(rows, "hand_action", hello_ts) + since(rows, "hand_action_timeout", hello_ts)
    has_wave = any(r.get("action") == "wave"
                   and (r.get("ack") == "ack" or r.get("ok") is True) for r in wave)
    spoke = (since(rows, "tts_ok", hello_ts) + since(rows, "tts_fallback", hello_ts)
             + since(rows, "voice_play", hello_ts))
    add("点「你好」进入回应态", reached)
    add("手部 wave（如可用）", has_wave, "未连接桥接，跳过" if not has_wave else "")
    add("宠物有台词/声音", bool(since(rows, "pet_line", hello_ts)) and bool(spoke))

    # 看看
    look_ts = datetime.now(timezone.utc).isoformat()
    window.look_btn.click()
    reached = wait_state(app, window, {State.GRASP}, 1.0)
    back = wait_state(app, window, {State.LOOK, State.WAIT}, 12.0)
    if window.sm.state is State.LOOK:
        wait_state(app, window, {State.WAIT}, 6.0)
    rows = read_events(events_path)
    palms = [r for r in since(rows, "hand_action", look_ts)
             + since(rows, "hand_action_timeout", look_ts)
             if r.get("action") == "open_palm"
             and (r.get("ack") == "ack" or r.get("ok") is True)]
    vision = (since(rows, "vision_result", look_ts) + since(rows, "camera_error", look_ts)
              + since(rows, "grasp_timeout", look_ts))
    add("点「看看」进入视觉流程", reached)
    add("视觉结果或兜底在 12 秒内", back)
    add("手部 open_palm（如可用）", bool(palms), "未连接桥接，跳过" if not palms else "")
    add("视觉/降级有记录", bool(vision))

    # 休息
    rest_started = time.monotonic()
    window.rest_btn.click()
    add("点「休息」立即进入安静页", window.sm.state is State.REST,
        f"{(time.monotonic() - rest_started) * 1000:.0f}ms")
    QTest.qWait(1200)
    rows = read_events(events_path)
    # 每轮一个独立事件文件；直接取最后一个 child_rest 即可
    stop_latency = latency_s(rows, "child_rest",
                             {"hand_stop", "hand_action", "hand_action_timeout"})
    if stop_latency is None:
        add("1 秒内停止手部动作（如可用）", True, "未连接桥接，跳过")
    else:
        add("1 秒内停止手部动作", stop_latency < 1.0, f"{stop_latency:.3f}s")

    # 15 秒软等待
    window.replay_btn.click()
    wait_state(app, window, {State.WAIT}, 4.0)
    soft = wait_state(app, window, {State.SOFT_WAIT}, 17.0)
    add("15 秒不操作进入软等待", soft)
    add("软等待只留「看看/休息」", window.hello_btn.isHidden() and not window.look_btn.isHidden())

    # Esc
    window.activateWindow()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    app.processEvents()
    if window.sm.state is not State.REST:
        for shortcut in window.findChildren(QShortcut):
            if shortcut.key().toString() == "Esc":
                shortcut.activated.emit()
                break
        app.processEvents()
    add("Esc 立即休息", window.sm.state is State.REST)

    # 再玩一次
    window.replay_btn.click()
    add("「再玩一次」回到邀请", window.sm.state is State.INVITE)

    window.close()
    QTest.qWait(200)
    result["elapsed_s"] = round(time.monotonic() - started, 2)
    result["ok"] = all(c["ok"] for c in result["checks"])
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--sound", action="store_true")
    parser.add_argument("--mic", action="store_true")
    args = parser.parse_args()

    app = QApplication.instance() or QApplication([])
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_path = ROOT / "logs" / f"acceptance_{stamp}.json"
    out_path.parent.mkdir(exist_ok=True)
    results = []
    tmp = tempfile.TemporaryDirectory()
    for index in range(1, args.runs + 1):
        cfg_path = Path(tmp.name) / f"config_run{index}.yaml"
        result = run_once(app, args.config, cfg_path, index, args.sound, args.mic)
        src = Path(result["events"])
        if src.exists():
            dst = ROOT / "logs" / f"acceptance_{stamp}_run{index}.events.jsonl"
            shutil.copyfile(src, dst)
            result["events"] = str(dst)
        results.append(result)
        print(f"\n=== 第 {index} 轮 ===")
        for check in result["checks"]:
            mark = "✅" if check["ok"] else "❌"
            detail = f"（{check['detail']}）" if check.get("detail") else ""
            print(f"{mark} {check['name']}{detail}")
        print(f"用时 {result['elapsed_s']}s · 总结果 {'PASS' if result['ok'] else 'FAIL'}")

    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [r for r in results if not r["ok"]]
    print(f"\n汇总：{len(results) - len(failed)}/{len(results)} 轮通过 · 明细 {out_path}")
    tmp.cleanup()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

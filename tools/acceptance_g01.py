"""G01「猜拳大挑战」无头端到端验收。

用法：
    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/acceptance_g01.py

- 用 `tools/fixtures/hand_sequences/g01_*.json` 的**合成关键点序列**模拟摄像头，
  不连接真实摄像头/机械手；机械手用 MockHand 只记录白名单动作；
- 跑通 石头 / 剪刀 / 布 / UNKNOWN 四条路径，并检查屏幕、语音（静音字幕）、
  机械手事件的一致性；
- 第二个场景完全关闭摄像头与机械手，只用三张大按钮玩完并结束——
  这是“无摄像头/无机械手也能完整玩”的硬指标；
- 截图写入 docs/screenshots/g01_intro.png / g01_round.png / g01_result.png。

服务器没有真实摄像头/机械手，因此这里只验证离屏与假序列；真机识别率需在
L6 环境复测，本脚本不声称真机指标。
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.config import load_config  # noqa: E402
from core.events import has_forbidden_field  # noqa: E402
from core.reward_game import PHASE_CAPTURE, PHASE_END, PHASE_RESULT  # noqa: E402
from services.hand_gesture_rules import HandState  # noqa: E402
from services.hand_vision import HandObservation  # noqa: E402
from services.rps_classifier import palm_center  # noqa: E402
from stages.reward_g01 import build_reward_g01  # noqa: E402

FIXTURES = ROOT / "tools" / "fixtures" / "hand_sequences"


def load_sequence(name: str) -> list:
    payload = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return [list(frame) for frame in payload["frames"]]


class SequenceRuntime:
    """把 fixture 关键点帧伪装成 HandState；只在验收脚本里使用。"""

    enabled = True
    available = True

    def __init__(self, name: str = "g01_unknown"):
        self.name = name
        self.frames = load_sequence(name)
        self.index = 0
        self.stages = []
        self.closed = False

    def use(self, name: str) -> None:
        self.name = name
        self.frames = load_sequence(name)
        self.index = 0

    def set_stage(self, stage_id, active):
        self.stages.append((stage_id, bool(active)))

    def poll(self):
        frame = self.frames[self.index % len(self.frames)]
        self.index += 1
        center = palm_center(frame)
        obs = HandObservation(
            handedness="Right", score=0.95, gesture="unknown",
            gesture_confidence=0.9, open_palm=False, fist=False,
            palm_center=center, palm_size=0.12,
            landmarks=tuple(tuple(point) for point in frame))
        return HandState(available=True, seen=True, primary=obs,
                         gesture="unknown", palm_size=0.12, ts=time.monotonic())

    def status(self):
        return {"enabled": True, "available": True, "service": True,
                "camera": True, "stage": "G01", "active": True}

    def close(self):
        self.closed = True


def wait_for(app: QApplication, predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    app.processEvents()
    return bool(predicate())


def shot(window, path: Path) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    QTest.qWait(120)
    window.repaint()
    QTest.qWait(40)
    return bool(window.screenshot(str(path)))


def rows(app_ctx, event_type=None):
    data = app_ctx.events.tail(5000)
    if event_type:
        data = [row for row in data if row.get("event_type") == event_type]
    return data


def base_config(tmp: Path) -> dict:
    cfg = copy.deepcopy(load_config(str(ROOT / "config_full.yaml")))
    cfg.setdefault("voice", {}).update({"enabled": True, "mode": "silent"})
    cfg.setdefault("voice_input", {})["enabled"] = False
    cfg.setdefault("camera", {})["enabled"] = False
    cfg.setdefault("hand_vision", {})["enabled"] = False
    cfg.setdefault("hand", {}).update({"enabled": True, "timeout_s": 0.5})
    cfg.setdefault("ui", {})["reduce_motion"] = True
    cfg.setdefault("safety", {})["enabled"] = False
    cfg.setdefault("logging", {})["path"] = str(tmp / "events.jsonl")
    cfg.setdefault("logging", {})["progress_path"] = str(tmp / "progress.json")
    g01 = cfg.setdefault("reward_games", {}).setdefault("g01", {})
    g01.update({
        "enabled": True,
        "difficulty": "standard",
        "rounds": 3,
        "countdown_s": 0,
        "capture_window_s": 2.5,
        "intro_ms": 200,
        "demo_ms": 200,
        "ready_ms": 150,
        "result_hold_ms": 450,
        "end_hold_ms": 250,
        "stability_frames": 4,
        "dwell_ms": 250,
        "cooldown_ms": 100,
        "voice": True,
    })
    return cfg


def run_camera_scenario(app: QApplication, tmp: Path, checks: list,
                        screenshots: list) -> None:
    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    cfg = base_config(tmp)
    runtime = SequenceRuntime("g01_unknown")
    ctx = build_reward_g01(config=cfg, mock_hand=True,
                           hand_runtime_override=runtime,
                           session_id="accept-g01-camera")
    window = ctx.window
    window.show()
    app.processEvents()
    ctx.controller.start()
    wait_for(app, lambda: ctx.controller.game.phase is not None, 0.5)
    QTest.qWait(350)

    intro = ROOT / "docs" / "screenshots" / "g01_intro.png"
    ok_intro = shot(window, intro)
    screenshots.append(str(intro))
    add("首屏介绍截图生成", ok_intro and intro.stat().st_size > 1000)

    # 开始 → 采集；先喂 UNKNOWN 序列，等采集窗口超时。
    window.start_btn.click()
    add("点击开始进入采集", wait_for(
        app, lambda: ctx.controller.game.phase == PHASE_CAPTURE, 4.0))
    runtime.use("g01_unknown")
    unknown_ok = wait_for(
        app, lambda: bool(rows(ctx, "g01_unknown")), 5.0)
    add("UNKNOWN 超时给出温和提示（不判失败）", unknown_ok,
        window.subtitle_label.text())
    add("UNKNOWN 事件带 reason=timeout",
        any(row.get("reason") == "timeout"
            for row in rows(ctx, "g01_unknown")))

    # 第一回合：石头
    runtime.use("g01_rock")
    first = wait_for(app, lambda: ctx.controller.game.round_no == 1
                     and ctx.controller.game.phase == PHASE_RESULT, 5.0)
    add("摄像头序列确认石头并出结果", first,
        str(ctx.controller.game.last_outcome))
    result_shot = ROOT / "docs" / "screenshots" / "g01_result.png"
    ok_result = shot(window, result_shot)
    screenshots.append(str(result_shot))
    add("回合结果截图生成", ok_result and result_shot.stat().st_size > 1000)
    add("结果屏幕同时展示双方手势", bool(
        window.scene.child_gesture and window.scene.robot_gesture))

    # 第二回合：剪刀，采集阶段截图
    add("自动进入第二回合采集", wait_for(
        app, lambda: ctx.controller.game.round_no == 2
        and ctx.controller.game.phase == PHASE_CAPTURE, 4.0))
    round_shot = ROOT / "docs" / "screenshots" / "g01_round.png"
    ok_round = shot(window, round_shot)
    screenshots.append(str(round_shot))
    add("采集阶段截图生成", ok_round and round_shot.stat().st_size > 1000)
    runtime.use("g01_scissors")
    second = wait_for(app, lambda: ctx.controller.game.round_no == 2
                      and ctx.controller.game.phase == PHASE_RESULT, 5.0)
    add("摄像头序列确认剪刀并出结果", second,
        str(ctx.controller.game.last_outcome))

    # 第三回合：布，然后自动结束
    add("自动进入第三回合采集", wait_for(
        app, lambda: ctx.controller.game.round_no == 3
        and ctx.controller.game.phase == PHASE_CAPTURE, 4.0))
    runtime.use("g01_paper")
    third = wait_for(app, lambda: ctx.controller.game.round_no == 3
                     and ctx.controller.game.phase == PHASE_RESULT, 5.0)
    add("摄像头序列确认布并出结果", third,
        str(ctx.controller.game.last_outcome))
    ended = wait_for(app, lambda: ctx.controller.game.phase == PHASE_END
                     and ctx.controller.game.ended, 3.0)
    add("三回合后自动结束", ended)

    game = ctx.controller.game
    choices = rows(ctx, "g01_child_choice")
    add("三次儿童选择均来自摄像头",
        len(choices) >= 3 and all(row.get("source") == "camera"
                                  for row in choices[:3]),
        str([(row.get("gesture"), row.get("source")) for row in choices[:3]]))
    add("三次选择依次为石头/剪刀/布",
        [row.get("gesture") for row in choices[:3]]
        == ["ROCK", "SCISSORS", "PAPER"])
    add("每回合都发参与星星（3 颗）", game.star_count == 3,
        str(game.star_count))
    add("回合结果事件 3 条", len(rows(ctx, "g01_round_result")) == 3)
    add("机器人选择来自配置池",
        all(row.get("gesture") in ("ROCK", "PAPER")
            for row in rows(ctx, "g01_robot_choice")))
    hand_rows = rows(ctx, "g01_hand_action")
    add("每次机器人亮牌都有机械手事件",
        len(hand_rows) >= 3
        and all(row.get("hand_action_id") in
                ("H05", "H06", "H07", "H08") for row in hand_rows),
        str([(r.get("gesture"), r.get("hand_action_id"))
             for r in hand_rows]))
    add("结束事件 reason=complete",
        any(row.get("reason") == "complete" for row in rows(ctx, "g01_end")))
    add("事件日志不含画面/音频/坐标等隐私字段",
        has_forbidden_field(ctx.events.tail(5000)) is None)
    add("奖励结束不关闭共享手部运行时", not runtime.closed)

    ctx.shutdown()
    window.close()
    app.processEvents()


def run_touch_scenario(app: QApplication, tmp: Path, checks: list) -> None:
    """无摄像头、无机械手：只靠三张大按钮完整玩完。"""

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    cfg = base_config(tmp)
    cfg["logging"]["path"] = str(tmp / "events_touch.jsonl")
    cfg.setdefault("hand", {})["enabled"] = False
    g01 = cfg["reward_games"]["g01"]
    g01.update({"rounds": 2, "result_hold_ms": 250, "capture_window_s": 8})

    ctx = build_reward_g01(config=cfg, mock_hand=False, hand_enabled=False,
                           hand_runtime_override=None,
                           session_id="accept-g01-touch")
    window = ctx.window
    window.show()
    app.processEvents()
    ctx.controller.start()
    QTest.qWait(350)
    window.start_btn.click()
    add("无摄像头仍可进入采集", wait_for(
        app, lambda: ctx.controller.game.phase == PHASE_CAPTURE, 4.0))
    add("无摄像头时提示用按钮玩", "按钮" in window.input_hint_label.text(),
        window.input_hint_label.text())

    gestures = ["ROCK", "SCISSORS"]
    for index, gesture in enumerate(gestures, start=1):
        add(f"第 {index} 回合触摸按钮可用",
            window.gesture_buttons[gesture].isEnabled())
        window.gesture_buttons[gesture].click()
        ok = wait_for(app, lambda i=index: ctx.controller.game.round_no == i
                      and ctx.controller.game.phase == PHASE_RESULT, 3.0)
        add(f"第 {index} 回合触摸出结果", ok)
        if index < len(gestures):
            wait_for(app, lambda i=index: ctx.controller.game.round_no == i + 1
                     and ctx.controller.game.phase == PHASE_CAPTURE, 3.0)

    ended = wait_for(app, lambda: ctx.controller.game.phase == PHASE_END, 3.0)
    add("无摄像头/无机械手也能完整结束", ended)
    choices = rows(ctx, "g01_child_choice")
    add("触摸选择事件 source=touch",
        len(choices) >= 2 and all(row.get("source") == "touch"
                                  for row in choices[:2]))
    add("无机械手时如实记录不可用",
        len(rows(ctx, "g01_hand_unavailable")) >= 2,
        str(len(rows(ctx, "g01_hand_unavailable"))))
    add("触摸路径也发满参与星星",
        ctx.controller.game.star_count == 2,
        str(ctx.controller.game.star_count))

    ctx.shutdown()
    window.close()
    app.processEvents()


def main(argv=None) -> int:
    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · G01 验收")
    checks = []
    screenshots = []
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        run_camera_scenario(qapp, tmp, checks, screenshots)
        run_touch_scenario(qapp, tmp, checks)

    failed = [check for check in checks if not check["ok"]]
    result = {
        "ok": not failed,
        "total": len(checks),
        "passed": len(checks) - len(failed),
        "checks": checks,
        "screenshots": screenshots,
    }
    out = ROOT / "logs" / f"acceptance_g01_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    for check in checks:
        print(f"{'PASS' if check['ok'] else 'FAIL'}  {check['name']}"
              + (f"  [{check['detail']}]" if check["detail"] else ""))
    print(f"ACCEPTANCE_G01 {'OK' if not failed else 'FAILED'} "
          f"{len(checks) - len(failed)}/{len(checks)} report={out}")
    print("screenshots=" + ",".join(str(path) for path in screenshots))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

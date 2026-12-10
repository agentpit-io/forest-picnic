"""G01「猜拳大挑战」独立入口。

运行：
    QT_QPA_PLATFORM=offscreen .venv/bin/python app_reward_g01.py --selftest
    QT_QPA_PLATFORM=offscreen .venv/bin/python app_reward_g01.py --mock-hand
    .venv/bin/python app_reward_g01.py --no-camera          # 只用触摸按钮
    .venv/bin/python app_reward_g01.py --no-voice --no-hand

无摄像头 / 无机械手 / 无 TTS 凭据都能完整玩：触摸三张大按钮永远是兜底。
摄像头关闭或手部服务不可用时，界面会温和说明“我们用按钮玩”，不会伪造识别。
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
import time
from pathlib import Path

if any(flag in sys.argv for flag in ("--selftest", "--screenshot")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from core.config import get as cfg_get, load_config, load_env_file
from core.reward_game import PHASE_CAPTURE, PHASE_RESULT
from services.rps_classifier import ROCK
from stages.reward_g01 import build_reward_g01

ROOT = Path(__file__).resolve().parent


def _pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)


def _wait(app: QApplication, predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _shot(window, path: Path) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    window.repaint()
    QApplication.processEvents()
    return bool(window.screenshot(str(path)))


def run_selftest(args, cfg: dict) -> int:
    cfg = copy.deepcopy(cfg)
    cfg.setdefault("voice", {})["mode"] = "silent"
    cfg.setdefault("camera", {})["enabled"] = False
    cfg.setdefault("hand_vision", {})["enabled"] = False
    if not args.mock_hand:
        cfg.setdefault("hand", {})["enabled"] = False
    g01 = cfg.setdefault("reward_games", {}).setdefault("g01", {})
    g01.update({"countdown_s": 0, "intro_ms": 250, "demo_ms": 350,
                "ready_ms": 200, "result_hold_ms": 1200,
                "end_hold_ms": 250, "rounds": 3})
    cfg.setdefault("logging", {})["path"] = str(
        ROOT / "logs" / "events_g01_selftest.jsonl")

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 猜拳大挑战")
    app_ctx = build_reward_g01(config=cfg, mock_hand=args.mock_hand)
    window = app_ctx.window
    window.show()
    app_ctx.controller.start()
    _pump(qapp, 0.4)

    intro = Path(args.screenshot or (ROOT / "logs" / "g01_selftest_intro.png"))
    ok_intro = _shot(window, intro)

    # 用真实触摸按钮走一回合（不是伪造摄像头识别）。
    window.start_btn.click()
    reached = _wait(qapp, lambda: app_ctx.controller.game.phase
                    == PHASE_CAPTURE, 4.0)
    round_path = ROOT / "logs" / "g01_selftest_round.png"
    ok_round = _shot(window, round_path) if reached else False

    outcome = None
    if reached:
        window.gesture_buttons[ROCK].click()
        _wait(qapp, lambda: app_ctx.controller.game.phase == PHASE_RESULT, 2.0)
        outcome = app_ctx.controller.game.last_outcome
    result_path = ROOT / "logs" / "g01_selftest_result.png"
    ok_result = _shot(window, result_path) if outcome is not None else False

    print(f"SELFTEST phase={app_ctx.controller.game.phase} "
          f"round={app_ctx.controller.game.round_no} "
          f"outcome={outcome.result if outcome else '-'} "
          f"screenshots={intro},{round_path},{result_path} "
          f"ok={bool(ok_intro and ok_round and ok_result)}")
    app_ctx.controller.finish("selftest")
    app_ctx.shutdown()
    window.close()
    qapp.processEvents()
    return 0 if (ok_intro and ok_round and ok_result) else 2


def main(argv=None) -> int:
    load_env_file(ROOT / ".env")
    parser = argparse.ArgumentParser(description="森林小伙伴 · 猜拳大挑战 G01")
    parser.add_argument("--config", default=str(ROOT / "config_full.yaml"))
    parser.add_argument("--mock-hand", action="store_true",
                        help="用假机械手记录动作，不连接真实桥接")
    parser.add_argument("--no-hand", action="store_true", help="关闭机械手")
    parser.add_argument("--no-voice", action="store_true", help="关闭配音，只看字幕")
    parser.add_argument("--no-camera", action="store_true",
                        help="关闭摄像头与手部识别，只用触摸按钮")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--selftest", action="store_true",
                        help="无头启动、截图、退出")
    parser.add_argument("--screenshot", default="",
                        help="配合 --selftest 指定首张截图路径")
    parser.add_argument("--wait-s", type=float, default=1.0)
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if args.no_voice:
        cfg.setdefault("voice", {})["enabled"] = False
        cfg["voice"]["mode"] = "silent"
    if args.no_hand:
        cfg.setdefault("hand", {})["enabled"] = False
    if args.no_camera:
        cfg.setdefault("camera", {})["enabled"] = False
        cfg.setdefault("hand_vision", {})["enabled"] = False
    if args.fullscreen:
        cfg.setdefault("app", {})["fullscreen"] = True

    if args.selftest:
        return run_selftest(args, cfg)

    qapp = QApplication.instance() or QApplication([])
    qapp.setApplicationName("森林小伙伴 · 猜拳大挑战")
    app_ctx = build_reward_g01(
        config=cfg, mock_hand=args.mock_hand,
        on_finished=lambda _reason: qapp.quit())
    window = app_ctx.window
    if args.fullscreen or bool(cfg_get(cfg, "app.fullscreen", False)):
        try:
            window.setMaximumWidth(16777215)
        except Exception:
            pass
        window.showFullScreen()
    else:
        window.show()
    QTimer.singleShot(0, app_ctx.controller.start)
    code = qapp.exec()
    app_ctx.shutdown()
    return int(code)


if __name__ == "__main__":
    sys.exit(main())

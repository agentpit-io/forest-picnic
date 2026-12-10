#!/usr/bin/env python3
"""3 分钟真实手部 + 视觉抓取联调。

流程（默认 180 秒）：
  0s      greet
  15s     wave
  30s     摄像头抓帧 + 视觉判断 -> 手部回应
  ...     每 15 秒交替 wave / 视觉抓取
  结束     rest

请在测试期间把玩具拿在手里对着摄像头（前 90 秒），后 90 秒放下，
这样可以同时验证「拿着」和「空手」两种结果。

运行：
    export ONEAPI_API_KEY=...
    .venv/bin/python tools/joint_test.py --seconds 180
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml

from camera_service import CameraService, CameraError
from event_log import EventLog
from hand_client import HandClient
from model_client import ModelClient, ModelConfig
from vision_grasp import GraspUnderstanding


def load_config(path: str):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=180.0)
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--camera-index", type=int, default=None)
    args = parser.parse_args()

    config = load_config(args.config)
    logger = EventLog(str(ROOT / "logs" / "joint_test.jsonl"), echo=True)

    hand_cfg = config.get("hand", {})
    hand = HandClient(hand_cfg.get("url", "ws://127.0.0.1:8765/hand"),
                      timeout_s=float(hand_cfg.get("timeout_s", 2.0)), logger=logger)
    if not hand.connect():
        print("❌ 手部桥接未连接，检查 ws://127.0.0.1:8765/hand")
        raise SystemExit(2)
    print("✅ 手部桥接已连接")

    print("⏳ 等待手部触觉数据稳定…", flush=True)
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if hand.ping().get("data_healthy"):
            print("✅ 触觉数据正常", flush=True)
            break
        time.sleep(0.5)
    else:
        print("⚠️ 20 秒内触觉数据未就绪，仍继续（首个动作可能失败）", flush=True)

    vision_cfg = config.get("vision", {})
    camera = CameraService(index=int(args.camera_index if args.camera_index is not None
                                     else vision_cfg.get("camera_index", 0)),
                           logger=logger)
    client = ModelClient(ModelConfig.from_env(
        base_url=config.get("model", {}).get("base_url"),
        text_model=config.get("model", {}).get("text_model", "gemini-3.8-flash"),
        vision_model=config.get("model", {}).get("vision_model", "gemini-3.8-flash"),
    ))
    grasp = GraspUnderstanding(client, threshold=float(vision_cfg.get("confidence_threshold", 0.6)),
                               logger=logger)

    def do_action(name: str) -> bool:
        ok = hand.action(name, wait_done=True, timeout_s=10.0)
        print(f"  [手部] {name} -> {'OK' if ok else 'FAIL'}", flush=True)
        return ok

    def do_vision() -> None:
        try:
            image = camera.capture_png()
        except CameraError as exc:
            logger.log("joint_vision_error", error=str(exc))
            print(f"  [视觉] 摄像头失败: {exc}", flush=True)
            return
        result = grasp.analyze(image)
        print(f"  [视觉] status={result.status} object={result.object_label} "
              f"confidence={result.confidence}", flush=True)
        if result.status == "holding":
            do_action("wave")
        else:
            do_action("open_palm")

    started = time.monotonic()
    next_action = 0.0
    next_health = 0.0
    phase = 0
    half = int(args.seconds / 2)
    print(f"开始 {args.seconds:.0f} 秒联调：前 {half} 秒请手里拿着玩具对着摄像头，"
          f"后 {int(args.seconds) - half} 秒放下。", flush=True)
    try:
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= args.seconds:
                break
            if elapsed >= next_health:
                next_health += 10.0
                health = hand.ping()
                logger.log("joint_health", **health)
                print(f"  [健康] data_healthy={health.get('data_healthy')} busy={health.get('busy')}",
                      flush=True)
            if elapsed >= next_action:
                next_action += 15.0
                if phase == 0:
                    do_action("greet")
                elif phase % 2 == 1:
                    do_action("wave")
                else:
                    do_vision()
                phase += 1
            time.sleep(0.1)
    finally:
        do_action("rest")
        hand.close()
        camera.close() if hasattr(camera, "close") else None
        print("联调结束。原始事件见 logs/joint_test.jsonl", flush=True)


if __name__ == "__main__":
    main()

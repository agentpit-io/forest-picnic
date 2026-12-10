"""安装自检：模型能加载、空帧能推理、输出结构正确；可选指定一张真实图片验证取点。

    .venv/bin/python selftest.py
    .venv/bin/python selftest.py --image /path/to/hand.jpg
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

from core import DEFAULT_MODEL, HandLandmarkerDetector


def check_payload(payload: dict) -> None:
    assert payload.get("type") == "hands", payload
    assert isinstance(payload.get("hands"), list), payload
    assert payload["hands_count"] == len(payload["hands"])
    for hand in payload["hands"]:
        assert len(hand["landmarks"]) == 21, "关键点必须是 21 个"
        assert 0.0 <= hand["score"] <= 1.0
        assert hand["gesture"], "手势字段不能为空"
        assert len(hand["palm_center"]) == 2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=None)
    parser.add_argument("--image", default=None, help="可选：真实手部图片")
    parser.add_argument("--allow-empty", action="store_true")
    args = parser.parse_args()

    model = Path(args.model) if args.model else DEFAULT_MODEL
    if not model.is_file():
        print(f"❌ 模型不存在：{model}", file=sys.stderr)
        return 2

    started = time.monotonic()
    detector = HandLandmarkerDetector(model_path=str(model), running_mode="image")
    load_s = time.monotonic() - started
    info = detector.info()
    print(f"模型：{model}（{model.stat().st_size / 1024 / 1024:.1f} MB）")
    print(f"MediaPipe {info['mediapipe']}，加载 {load_s:.2f}s")

    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    timings = []
    try:
        for _ in range(5):
            t0 = time.monotonic()
            payload = detector.detect(blank)
            timings.append((time.monotonic() - t0) * 1000)
            check_payload(payload)
        print(f"空帧推理 5 次：中位数 {statistics.median(timings):.1f} ms，"
              f"最慢 {max(timings):.1f} ms")

        if args.image:
            import cv2
            frame = cv2.imread(str(args.image))
            if frame is None:
                print(f"❌ 读不到图片：{args.image}", file=sys.stderr)
                return 2
            t0 = time.monotonic()
            payload = detector.detect(frame)
            elapsed = (time.monotonic() - t0) * 1000
            check_payload(payload)
            print(f"图片 {frame.shape[1]}x{frame.shape[0]}：{elapsed:.1f} ms，"
                  f"检测到 {payload['hands_count']} 只手")
            for hand in payload["hands"]:
                print(json.dumps({
                    "handedness": hand["handedness"],
                    "score": hand["score"],
                    "gesture": hand["gesture"],
                    "palm_center": hand["palm_center"],
                    "palm_size": hand["palm_size"],
                }, ensure_ascii=False))
            if payload["hands_count"] == 0 and not args.allow_empty:
                print("❌ 图片里没检测到手", file=sys.stderr)
                return 1
    finally:
        detector.close()

    print("✅ 自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

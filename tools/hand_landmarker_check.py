"""用游戏自己的摄像头链路，验证本地 MediaPipe 手部服务是否可用。

前置：先启动独立服务（另开一个终端）：
    cd services/hand_landmarker && .venv/bin/python server.py

用法：
    .venv/bin/python tools/hand_landmarker_check.py                  # 摄像头取一帧
    .venv/bin/python tools/hand_landmarker_check.py --image hand.jpg # 指定图片
    .venv/bin/python tools/hand_landmarker_check.py --json           # 输出完整结果
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from camera_service import CameraError, CameraService  # noqa: E402
from services.hand_vision import DEFAULT_URL, HandVisionClient  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="验证本地手部关键点服务")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--image", default="", help="不传则用摄像头取一帧")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--json", action="store_true", help="输出完整 21 点 JSON")
    args = parser.parse_args()

    if args.image:
        path = Path(args.image)
        if not path.is_file():
            print(f"❌ 图片不存在：{path}", file=sys.stderr)
            return 2
        data = path.read_bytes()
    else:
        try:
            data = CameraService(index=args.camera).capture_png()
            print(f"摄像头 {args.camera} 取帧成功（{len(data) // 1024} KB）")
        except CameraError as exc:
            print(f"❌ 摄像头不可用：{exc}", file=sys.stderr)
            return 2

    client = HandVisionClient(url=args.url, timeout_s=args.timeout)
    ping = client.ping()
    if ping is None:
        print(f"❌ 连不上手部服务 {args.url}：{client.last_error}", file=sys.stderr)
        print("   先启动：cd services/hand_landmarker && .venv/bin/python server.py",
              file=sys.stderr)
        return 2
    print(f"服务在线：MediaPipe {ping.get('mediapipe', '?')}，"
          f"mode={ping.get('running_mode', '?')}")

    hands = client.detect_png(data, timeout_s=args.timeout)
    client.close()
    if hands is None:
        print(f"❌ 检测失败：{client.last_error}", file=sys.stderr)
        return 2

    print(f"检测到 {len(hands)} 只手")
    for hand in hands:
        print(f"  {hand.handedness:5s} {hand.gesture:10s} "
              f"score={hand.score:.3f} 掌心=({hand.palm_center[0]:.2f},"
              f"{hand.palm_center[1]:.2f}) 掌尺度={hand.palm_size:.3f}")
    if args.json:
        print(json.dumps([
            {
                "handedness": hand.handedness,
                "score": hand.score,
                "gesture": hand.gesture,
                "gesture_confidence": hand.gesture_confidence,
                "open_palm": hand.open_palm,
                "fist": hand.fist,
                "palm_center": hand.palm_center,
                "palm_size": hand.palm_size,
                "landmarks": hand.landmarks,
            }
            for hand in hands
        ], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

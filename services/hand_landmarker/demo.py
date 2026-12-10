"""手部关键点实时演示 / 单图验证。

    .venv/bin/python demo.py                     # 摄像头实时窗口，q 或 Esc 退出
    .venv/bin/python demo.py --no-window --frames 30   # 无窗口跑 30 帧后退出
    .venv/bin/python demo.py --image hand.jpg    # 单张图片验证，保存标注图到 logs/
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2

from core import HandLandmarkerDetector, draw_hands, open_camera

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"


def summarize(payload: dict) -> str:
    hands = payload.get("hands", [])
    if not hands:
        return "未检测到手"
    return "，".join(
        f'{hand["handedness"]} {hand["gesture"]}({hand["score"]:.2f})'
        for hand in hands)


def run_image(args) -> int:
    frame = cv2.imread(str(args.image))
    if frame is None:
        print(f"❌ 读不到图片：{args.image}", file=sys.stderr)
        return 2
    detector = HandLandmarkerDetector(model_path=args.model,
                                      num_hands=args.num_hands,
                                      running_mode="image")
    try:
        started = time.monotonic()
        payload = detector.detect(frame)
        elapsed_ms = (time.monotonic() - started) * 1000
    finally:
        detector.close()

    print(f"图片 {frame.shape[1]}x{frame.shape[0]}，耗时 {elapsed_ms:.1f} ms，"
          f"{summarize(payload)}")
    if args.full:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for hand in payload.get("hands", []):
            print(json.dumps({
                "handedness": hand["handedness"],
                "score": hand["score"],
                "gesture": hand["gesture"],
                "gesture_confidence": hand["gesture_confidence"],
                "palm_center": hand["palm_center"],
                "palm_size": hand["palm_size"],
            }, ensure_ascii=False))

    annotated = draw_hands(frame.copy(), payload)
    LOGS.mkdir(exist_ok=True)
    save_path = Path(args.save) if args.save else LOGS / f"demo_{Path(args.image).stem}.png"
    save_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(save_path), annotated)
    print(f"标注图：{save_path}")

    if payload.get("hands_count", 0) == 0 and not args.allow_empty:
        print("❌ 没有检测到手（可用 --allow-empty 允许空结果）", file=sys.stderr)
        return 1
    return 0


def run_camera(args) -> int:
    try:
        cap = open_camera(args.camera, args.width, args.height)
    except Exception as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    detector = HandLandmarkerDetector(
        model_path=args.model, num_hands=args.num_hands,
        running_mode="video" if args.tracking else "image")
    window = "Hand Landmarker (q / Esc to quit)"
    frames = 0
    fps = 0.0
    last_report = time.monotonic()
    try:
        while True:
            started = time.monotonic()
            ok, frame = cap.read()
            if not ok or frame is None:
                print("❌ 摄像头取帧失败", file=sys.stderr)
                return 2
            if args.mirror:
                frame = cv2.flip(frame, 1)
            payload = detector.detect(frame, int(time.monotonic() * 1000))
            frames += 1

            if not args.no_window:
                shown = draw_hands(frame, payload)
                cv2.putText(shown, f"{fps:.1f} FPS", (16, 36),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
                cv2.imshow(window, shown)
                key = cv2.waitKey(1) & 0xFF
                if key in (27, ord("q")):
                    break

            now = time.monotonic()
            if now - last_report >= 1.0:
                fps = frames / (now - last_report)
                if args.no_window or args.json_every:
                    print(json.dumps({
                        "type": "hands",
                        "fps": round(fps, 1),
                        "hands_count": payload.get("hands_count", 0),
                        "hands": [
                            {"handedness": h["handedness"], "gesture": h["gesture"],
                             "score": h["score"], "palm_center": h["palm_center"],
                             "palm_size": h["palm_size"]}
                            for h in payload.get("hands", [])
                        ],
                    }, ensure_ascii=False), flush=True)
                frames = 0
                last_report = now

            if args.frames and frames >= args.frames:
                break
    finally:
        cap.release()
        detector.close()
        if not args.no_window:
            cv2.destroyAllWindows()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MediaPipe 手部关键点演示")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--image", help="单张图片路径")
    source.add_argument("--camera", type=int, default=0, help="摄像头序号，默认 0")
    parser.add_argument("--model", default=None)
    parser.add_argument("--num-hands", type=int, default=2)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--frames", type=int, default=0,
                        help="摄像头模式跑多少帧后退出，0=一直跑")
    parser.add_argument("--no-window", action="store_true", help="不弹窗口，只输出 JSON")
    parser.add_argument("--tracking", action="store_true",
                        help="摄像头模式用 VIDEO（时序跟踪）而不是逐帧 IMAGE")
    parser.add_argument("--mirror", dest="mirror", action="store_true", default=True)
    parser.add_argument("--no-mirror", dest="mirror", action="store_false")
    parser.add_argument("--json-every", action="store_true",
                        help="有窗口时也每秒输出一行 JSON")
    parser.add_argument("--save", default="", help="单图模式标注图保存路径")
    parser.add_argument("--full", action="store_true", help="单图模式打印完整 21 点 JSON")
    parser.add_argument("--allow-empty", action="store_true",
                        help="单图模式允许没检测到手（退出码仍为 0）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.image:
        return run_image(args)
    return run_camera(args)


if __name__ == "__main__":
    raise SystemExit(main())

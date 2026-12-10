"""MediaPipe Hand Landmarker 封装：模型加载、单帧推理、结果序列化、画面标注。

只用 CPU（Intel Mac 实测 13–17ms/帧）。手势分类在 gestures.py，本文件不重复实现。
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

# 少打一些 MediaPipe/TFLite 的 INFO 噪声；真正的错误仍会从异常里抛出。
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np

from gestures import HAND_CONNECTIONS, analyze

HERE = Path(__file__).resolve().parent
DEFAULT_MODEL = HERE / "models" / "hand_landmarker.task"

# 不同手势用不同颜色，方便演示时一眼看出识别结果（BGR）。
GESTURE_COLORS = {
    "open_palm": (80, 200, 80),     # 绿：张开手掌（击掌候选）
    "fist": (0, 140, 255),          # 橙：握拳
    "point": (255, 200, 0),         # 青：单指
    "victory": (255, 160, 0),
    "ok": (0, 220, 255),            # 黄
    "thumbs_up": (255, 0, 180),
    "unknown": (200, 200, 200),
}
DEFAULT_COLOR = (220, 220, 220)


class HandLandmarkerDetector:
    """一个进程内复用的检测器；MediaPipe 检测器不是线程安全的，调用方需自己加锁。"""

    def __init__(self, model_path: Optional[str] = None, num_hands: int = 2,
                 min_detection_confidence: float = 0.5,
                 min_hand_presence_confidence: float = 0.5,
                 min_tracking_confidence: float = 0.5,
                 running_mode: str = "image", include_world: bool = False):
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL
        if not self.model_path.is_file():
            raise FileNotFoundError(
                f"模型不存在：{self.model_path}；请先运行 ./install.sh 下载")
        if running_mode not in ("image", "video"):
            raise ValueError("running_mode 只能是 image 或 video")

        # 延迟导入：gestures 的单测不需要 mediapipe。
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        self._mp = mp
        self._vision = vision
        self.num_hands = int(num_hands)
        self.running_mode = running_mode
        self.include_world = bool(include_world)

        mode = (vision.RunningMode.VIDEO if running_mode == "video"
                else vision.RunningMode.IMAGE)
        options = vision.HandLandmarkerOptions(
            base_options=mp_python.BaseOptions(
                model_asset_path=str(self.model_path)),
            running_mode=mode,
            num_hands=self.num_hands,
            min_hand_detection_confidence=float(min_detection_confidence),
            min_hand_presence_confidence=float(min_hand_presence_confidence),
            min_tracking_confidence=float(min_tracking_confidence),
        )
        self._landmarker = vision.HandLandmarker.create_from_options(options)
        self._closed = False
        self._last_ts_ms = 0

    # ---- 推理 -------------------------------------------------------------

    def detect(self, frame_bgr: np.ndarray,
               timestamp_ms: Optional[int] = None) -> dict:
        """检测一帧 BGR 图像，返回可直接 json.dumps 的字典。"""
        if self._closed:
            raise RuntimeError("检测器已关闭")
        if frame_bgr is None or not isinstance(frame_bgr, np.ndarray) or frame_bgr.size == 0:
            raise ValueError("frame_bgr 为空")
        if frame_bgr.ndim == 2:
            frame_bgr = cv2.cvtColor(frame_bgr, cv2.COLOR_GRAY2BGR)
        elif frame_bgr.shape[2] == 4:
            frame_bgr = cv2.cvtColor(frame_bgr, cv2.COLOR_BGRA2BGR)

        height, width = frame_bgr.shape[:2]
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)

        if self.running_mode == "video":
            ts = int(timestamp_ms if timestamp_ms is not None
                     else time.monotonic() * 1000)
            # VIDEO 模式要求时间戳严格递增；同一毫秒内连发时手动 +1。
            if ts <= self._last_ts_ms:
                ts = self._last_ts_ms + 1
            self._last_ts_ms = ts
            result = self._landmarker.detect_for_video(image, ts)
        else:
            result = self._landmarker.detect(image)

        return self._payload(result, width, height)

    def detect_bytes(self, data: bytes) -> dict:
        """PNG/JPEG 字节 → 检测结果；由服务端直接把客户端帧喂进来。"""
        if not data:
            raise ValueError("空图像")
        array = np.frombuffer(data, dtype=np.uint8)
        frame = cv2.imdecode(array, cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("无法解码图像（需要 PNG 或 JPEG）")
        return self.detect(frame)

    # ---- 序列化 -----------------------------------------------------------

    def _payload(self, result, width: int, height: int) -> dict:
        aspect = width / float(max(1, height))
        hands = []
        for index, landmarks in enumerate(result.hand_landmarks or []):
            categories = result.handedness[index] if index < len(result.handedness) else []
            category = categories[0] if categories else None
            coords = [[round(float(p.x), 5), round(float(p.y), 5), round(float(p.z), 5)]
                      for p in landmarks]
            analysis = analyze([(p[0], p[1]) for p in coords], aspect=aspect)
            entry = {
                "index": index,
                "handedness": getattr(category, "category_name", "Unknown") if category else "Unknown",
                "score": round(float(getattr(category, "score", 0.0)), 3) if category else 0.0,
                "gesture": analysis["gesture"],
                "gesture_confidence": analysis["confidence"],
                "open_palm": analysis["open_palm"],
                "fist": analysis["fist"],
                "fingers": analysis["fingers"],
                "thumb_extended": analysis["thumb_extended"],
                "palm_center": analysis["palm_center"],
                "palm_size": analysis["palm_size"],
                "landmarks": coords,
            }
            if self.include_world and result.hand_world_landmarks:
                world = result.hand_world_landmarks[index]
                entry["world_landmarks"] = [
                    [round(float(p.x), 4), round(float(p.y), 4), round(float(p.z), 4)]
                    for p in world]
            hands.append(entry)

        return {
            "type": "hands",
            "ts": round(time.time(), 3),
            "width": int(width),
            "height": int(height),
            "hands_count": len(hands),
            "hands": hands,
        }

    def info(self) -> dict:
        return {
            "type": "hello",
            "model": str(self.model_path),
            "mediapipe": getattr(self._mp, "__version__", "unknown"),
            "running_mode": self.running_mode,
            "num_hands": self.num_hands,
        }

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._landmarker.close()
            except Exception:
                pass


# ---- 画面标注（演示/预览用） ---------------------------------------------

def draw_hands(frame_bgr: np.ndarray, payload: dict) -> np.ndarray:
    """把检测结果画到帧上，返回同一张帧；中文标签用英文代替，避免字体缺字。"""
    height, width = frame_bgr.shape[:2]
    for hand in payload.get("hands", []):
        color = GESTURE_COLORS.get(hand.get("gesture", ""), DEFAULT_COLOR)
        points = [(int(x * width), int(y * height))
                  for x, y, _ in hand.get("landmarks", [])]
        for a, b in HAND_CONNECTIONS:
            if a < len(points) and b < len(points):
                cv2.line(frame_bgr, points[a], points[b], color, 2, cv2.LINE_AA)
        for point in points:
            cv2.circle(frame_bgr, point, 3, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(frame_bgr, point, 5, color, 1, cv2.LINE_AA)

        cx, cy = hand.get("palm_center", [0.5, 0.5])
        label = (f'{hand.get("handedness", "")} '
                 f'{hand.get("gesture", "").upper()} '
                 f'{hand.get("score", 0):.2f}')
        x, y = int(cx * width) - 60, max(24, int(cy * height) - 20)
        cv2.rectangle(frame_bgr, (x - 6, y - 20), (x + 190, y + 8), (0, 0, 0), -1)
        cv2.putText(frame_bgr, label, (x, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, color, 1, cv2.LINE_AA)
    return frame_bgr


def open_camera(index: int = 0, width: int = 1280, height: int = 720):
    """打开摄像头；优先 AVFoundation，失败再退回默认后端。"""
    cap = cv2.VideoCapture(int(index), cv2.CAP_AVFOUNDATION)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(int(index))
    if not cap.isOpened():
        raise RuntimeError(f"摄像头 {index} 打不开（检查系统权限或是否被其他应用占用）")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
    return cap

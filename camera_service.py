"""Mac 摄像头取帧：按需打开、取一帧、立刻释放；不保存影像。

默认使用 AVFoundation 后端；取帧失败会抛 CameraError，由游戏层降级到触摸选择。
"""
from __future__ import annotations

import threading
import time
from typing import Optional

try:
    import cv2
except Exception:  # pragma: no cover
    cv2 = None


class CameraError(RuntimeError):
    pass


class CameraService:
    def __init__(self, index: int = 0, width: int = 1280, height: int = 720,
                 warmup_frames: int = 6, max_side: int = 960, logger=None):
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        # 视觉模型不需要原始分辨率；限制最长边，避免请求体超过网关上限
        self.max_side = int(max_side)
        self.warmup_frames = int(warmup_frames)
        self.logger = logger
        self._lock = threading.Lock()
        self.last_error: Optional[str] = None

    def capture_png(self) -> bytes:
        """打开摄像头、等曝光稳定、取一帧 PNG，然后释放。"""
        if cv2 is None:
            raise CameraError("未安装 opencv-python")
        with self._lock:
            cap = cv2.VideoCapture(self.index, cv2.CAP_AVFOUNDATION)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(self.index)
            if not cap.isOpened():
                cap.release()
                self.last_error = "摄像头打不开（检查系统权限或是否被其他应用占用）"
                raise CameraError(self.last_error)
            try:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                for _ in range(max(1, self.warmup_frames)):
                    cap.read()
                    time.sleep(0.04)
                ok, frame = cap.read()
                if not ok or frame is None:
                    raise CameraError("摄像头取帧失败")
                h, w = frame.shape[:2]
                long_side = max(h, w)
                if self.max_side and long_side > self.max_side:
                    scale = self.max_side / float(long_side)
                    frame = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))),
                                       interpolation=cv2.INTER_AREA)
                ok, buffer = cv2.imencode(".png", frame)
                if not ok:
                    raise CameraError("画面编码失败")
                self.last_error = None
                return buffer.tobytes()
            finally:
                cap.release()

    def probe(self) -> bool:
        try:
            self.capture_png()
            return True
        except CameraError:
            return False

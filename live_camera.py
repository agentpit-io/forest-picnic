"""持续打开的摄像头：给预览和视觉抓帧共用，避免反复开关设备。"""
from __future__ import annotations

from typing import Optional

import cv2
import numpy as np


class LiveCamera:
    def __init__(self, index: int = 0, width: int = 1280, height: int = 720):
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self._cap: Optional[cv2.VideoCapture] = None

    def open(self) -> bool:
        self.close()
        cap = cv2.VideoCapture(self.index, cv2.CAP_AVFOUNDATION)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(self.index)
        if not cap.isOpened():
            cap.release()
            return False
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self._cap = cap
        return True

    @property
    def opened(self) -> bool:
        return self._cap is not None

    def read(self) -> Optional[np.ndarray]:
        if self._cap is None:
            return None
        ok, frame = self._cap.read()
        return frame if ok else None

    def snapshot_png(self, max_side: int = 960) -> Optional[bytes]:
        frame = self.read()
        if frame is None:
            return None
        h, w = frame.shape[:2]
        long_side = max(h, w)
        if max_side and long_side > max_side:
            scale = max_side / float(long_side)
            frame = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))),
                               interpolation=cv2.INTER_AREA)
        ok, buffer = cv2.imencode(".png", frame)
        return buffer.tobytes() if ok else None

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

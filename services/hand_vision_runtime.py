"""手部采样运行时：持久摄像头流 + 后台采样 + 缓存最新 HandState。

分工（见 docs/PLAN_STAGE2-6_HANDVISION.md 1.2）：
- `CameraStream` 只负责“一直开着的摄像头”，按需读一帧 JPEG/PNG；
- `HandVisionRuntime` 按阶段频率取帧、调一次 `HandVisionClient`、喂给
  `HandRuleEngine`，把结果加锁缓存；
- UI 只读 `poll()`，不做任何 I/O；阶段切换只 `set_stage()`，不重建对象。

降级原则：服务/摄像头/依赖任一不可用都静默返回无手状态，游戏照常走图卡；
失败会退避（2 Hz → 停用 30 秒后重试），绝不阻塞界面。
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Optional

try:
    import cv2
except Exception:  # pragma: no cover - 服务器无 opencv
    cv2 = None

from core.config import get as cfg_get
from services.hand_gesture_rules import (
    HandRuleConfig,
    HandRuleEngine,
    HandState,
    build_rule_config,
)
from services.hand_vision import HandObservation, HandVisionClient

IDLE_STATE = HandState()


def build_hand_runtime(config: dict, events=None,
                       **kwargs) -> Optional["HandVisionRuntime"]:
    """按四道开关决定是否创建 runtime；默认关闭时返回 None（零变化）。"""
    if not (cfg_get(config, "camera.enabled", False)
            and cfg_get(config, "parent_mode.hand_hints_enabled", False)
            and cfg_get(config, "hand_vision.enabled", False)):
        return None
    runtime = HandVisionRuntime(config, events=events, **kwargs)
    runtime.start()
    return runtime


class CameraStream:
    """持久摄像头流：打开一次，按需读帧；不改现有 CameraService。"""

    def __init__(self, index: int = 0, width: int = 1280, height: int = 720,
                 max_side: int = 960, mirror: bool = False,
                 jpeg_quality: int = 80, logger=None):
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self.max_side = int(max_side)
        self.mirror = bool(mirror)
        self.jpeg_quality = int(jpeg_quality)
        self.logger = logger
        self._cap = None
        self._lock = threading.Lock()
        self.last_error: Optional[str] = None

    @property
    def available(self) -> bool:
        return self._cap is not None

    def open(self) -> bool:
        if cv2 is None:
            self.last_error = "no_opencv"
            return False
        with self._lock:
            if self._cap is not None:
                return True
            try:
                cap = cv2.VideoCapture(self.index)
                if not cap.isOpened():
                    cap.release()
                    self.last_error = "camera_unavailable"
                    return False
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                self._cap = cap
                self.last_error = None
                self._log("hand_vision_camera_opened", index=self.index)
                return True
            except Exception as exc:
                self.last_error = type(exc).__name__
                return False

    def read_jpeg(self) -> Optional[bytes]:
        with self._lock:
            cap = self._cap
            if cap is None:
                return None
            try:
                ok, frame = cap.read()
            except Exception as exc:
                self.last_error = type(exc).__name__
                return None
        if not ok or frame is None:
            self.last_error = "read_failed"
            return None
        try:
            height, width = frame.shape[:2]
            long_side = max(height, width)
            if self.max_side and long_side > self.max_side:
                scale = self.max_side / float(long_side)
                frame = cv2.resize(
                    frame, (max(1, int(width * scale)),
                            max(1, int(height * scale))),
                    interpolation=cv2.INTER_AREA)
            if self.mirror:
                frame = cv2.flip(frame, 1)
            ok, buffer = cv2.imencode(
                ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY),
                                self.jpeg_quality])
            if not ok:
                return None
            return buffer.tobytes()
        except Exception as exc:
            self.last_error = type(exc).__name__
            return None

    def close(self) -> None:
        with self._lock:
            cap, self._cap = self._cap, None
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            try:
                self.logger.log(event, **fields)
            except Exception:
                pass


class HandVisionRuntime:
    """一次取帧、一次调用、多阶段复用；默认关闭，关闭时零行为变化。"""

    def __init__(self, config: dict, events=None,
                 client: Optional[HandVisionClient] = None,
                 camera: Optional[CameraStream] = None,
                 judge: Optional[HandRuleEngine] = None,
                 frame_provider: Optional[Callable[[], Optional[bytes]]] = None,
                 clock: Optional[Callable[[], float]] = None):
        self.config = config or {}
        hv = self.config.get("hand_vision", {}) or {}
        self.hv = hv
        self.events = events
        self._clock = clock or time.monotonic
        self.url = str(hv.get("url") or "ws://127.0.0.1:8766/hand")
        self.timeout_s = float(hv.get("timeout_s", 0.8))
        self.sample_hz = max(1.0, float(hv.get("sample_hz", 8)))
        self.low_power_hz = max(1.0, float(hv.get("low_power_hz", 4)))
        self.max_frame_age_ms = int(hv.get("max_frame_age_ms", 300))
        self.stage_enabled = self._int_keyed(hv.get("stage_enabled") or {
            1: True, 2: True, 3: True, 4: True, 5: True, 6: False})
        self.stage_hz = self._int_keyed(hv.get("stage_hz") or {
            1: 8, 2: 5, 3: 8, 4: 8, 5: 5, 6: 5})
        rules = hv.get("rules") or {}
        self.rule_config = (judge.config if judge is not None
                            else build_rule_config(rules))
        self.judge = judge or HandRuleEngine(self.rule_config)

        # 四道门同时为真才启用：摄像头 + 家长同意 + 总开关（阶段在 set_stage 判）。
        self.enabled = bool(cfg_get(self.config, "camera.enabled", False)
                            and cfg_get(self.config,
                                        "parent_mode.hand_hints_enabled", False)
                            and hv.get("enabled", False))
        self.frame_provider = frame_provider
        self.camera = camera
        if self.camera is None and frame_provider is None:
            self.camera = CameraStream(
                index=int(hv.get("camera_index", 0)),
                max_side=int(hv.get("frame_max_side", 960)),
                jpeg_quality=int(hv.get("jpeg_quality", 80)),
                logger=events)
        self.client = client or HandVisionClient(
            self.url, timeout_s=self.timeout_s, logger=events)

        self._lock = threading.RLock()
        self._state = HandState(available=False, ts=self._clock())
        self._last_frame: Optional[bytes] = None
        self._last_frame_at = 0.0
        self._started = False
        self._available = False
        self._failures = 0
        self._suspended_until = 0.0
        self._stage_id = ""
        self._stage_active = False
        self._effective_hz = self.sample_hz
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        # 手部服务是否可用。和 _available 不同：_available 还会因单次检测
        # 失败而短暂变 False；这里只记「服务能不能连上」，用于决定是否重连。
        self._service_ok = False
        self._next_service_ping_at = 0.0

    # ------------------------------------------------------------ 查询
    @property
    def available(self) -> bool:
        with self._lock:
            return bool(self._available)

    @property
    def started(self) -> bool:
        return self._started

    @property
    def stage_id(self) -> str:
        return self._stage_id

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        """连接服务/打开摄像头并启动采样线程；失败静默返回 False。"""
        if not self.enabled:
            self._log("hand_vision_unavailable", reason="disabled")
            return False
        if self._started:
            return self._available
        self._started = True

        # 手部服务没开也要把摄像头打开：第二幕右上角的实时预览和
        # 物品识别（Stage2Vision）都复用这一路帧。服务恢复后自动重连。
        self._service_ok = bool(self.client.ping())
        self._next_service_ping_at = (
            self._clock() + (0.0 if self._service_ok else 5.0))
        if not self._service_ok:
            self.last_error = self.client.last_error or "unreachable"
            self._log("hand_vision_unavailable", reason="service")

        if self.frame_provider is None and self.camera is not None:
            if not self.camera.open():
                self._available = False
                self.last_error = getattr(self.camera, "last_error", "camera")
                self._log("hand_vision_unavailable", reason="camera")
                return False
        self._available = self._service_ok
        self._failures = 0
        self._thread = threading.Thread(
            target=self._loop, name="hand-vision-runtime", daemon=True)
        self._thread.start()
        self._log("hand_vision_started", url=self.url,
                  sample_hz=self.sample_hz, service=self._service_ok)
        return True

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        self._stage_active = False

    def close(self) -> None:
        self.stop()
        try:
            self.client.close()
        except Exception:
            pass
        if self.camera is not None:
            try:
                self.camera.close()
            except Exception:
                pass
        with self._lock:
            self._available = False
            self._last_frame = None
            self._state = HandState(available=False, ts=self._clock())
        if self._started:
            self._log("hand_vision_closed")

    # ------------------------------------------------------------ 阶段
    def set_stage(self, stage_id: str, active: bool) -> None:
        with self._lock:
            self._stage_id = str(stage_id)
            key = self._stage_key(stage_id)
            allowed = bool(self.stage_enabled.get(key, True))
            self._stage_active = bool(active and self.enabled and allowed)
            hz = float(self.stage_hz.get(key, self.sample_hz))
            self._effective_hz = max(1.0, min(self.sample_hz, hz))
        if not self._stage_active:
            # 暂停/转场/结束：规则一起重置，避免下一阶段沿用旧手势。
            self.judge.reset(keep_baseline=True)
            with self._lock:
                self._state = HandState(available=self._available,
                                        ts=self._clock())
        self._wake.set()
        if self.enabled:
            self._log("hand_vision_stage", stage_id=self._stage_id,
                      active=self._stage_active,
                      sample_hz=self._effective_hz)

    # ------------------------------------------------------------ 采样
    def sample_once(self) -> Optional[HandState]:
        """同步执行一次采样（测试/验收手动 tick，不依赖后台线程）。

        即使手部服务没开或处于退避期，也继续抓帧并缓存：
        预览窗口和物品识别只依赖帧，不应该跟着手部服务一起停。
        """
        if not self.enabled:
            return self.poll()
        now = self._clock()
        suspended = bool(self._suspended_until
                         and now < self._suspended_until)
        if self._suspended_until and not suspended:
            self._suspended_until = 0.0
            self._failures = 0
            self._effective_hz = max(1.0, min(self.sample_hz,
                                              self._effective_hz))
            self._log("hand_vision_backoff", result="retry")

        frame = self._grab_frame()
        if not frame:
            self._record_failure("frame")
            state = self.judge.update(None, now=now,
                                      context=self._context())
            self._store(state, None, now)
            return state

        if suspended or not self._service_ready(now):
            state = self.judge.update(None, now=now,
                                      context=self._context())
            self._store(state, frame, now)
            return state

        hands = self.client.detect_png(frame, timeout_s=self.timeout_s)
        if hands is None:
            self._record_failure("service")
            state = self.judge.update(None, now=now,
                                      context=self._context())
            self._store(state, frame, now)
            return state

        self._record_success()
        state = self.judge.update(hands, now=now, context=self._context())
        self._store(state, frame, now)
        return state

    def _service_ready(self, now: float) -> bool:
        """服务没连上时每 5 秒重试一次 ping；连上后直接放行。"""
        if self._service_ok:
            return True
        if now < self._next_service_ping_at:
            return False
        self._next_service_ping_at = now + 5.0
        if self.client.ping():
            self._service_ok = True
            self._log("hand_vision_service", result="recovered")
            return True
        return False

    def poll(self) -> HandState:
        """只读缓存，不做 I/O；UI 定时器每 100 ms 调一次。"""
        with self._lock:
            if self._state.available == self._available:
                return self._state
            return HandState(available=self._available,
                             ts=self._state.ts)

    def take_frame(self, max_age_ms: Optional[int] = None) -> Optional[bytes]:
        """给物品/动作识别复用最近一帧；过期返回 None，调用方回退旧路径。"""
        age_limit = (self.max_frame_age_ms if max_age_ms is None
                     else int(max_age_ms))
        with self._lock:
            frame = self._last_frame
            taken_at = self._last_frame_at
        if frame is None:
            return None
        if (self._clock() - taken_at) * 1000.0 > age_limit:
            return None
        return frame

    def status(self) -> Dict[str, object]:
        with self._lock:
            state = self._state
            return {
                "enabled": self.enabled,
                "available": self._available,
                "service": bool(self._service_ok),
                "camera": bool(getattr(self.camera, "available", False)),
                "stage": self._stage_id,
                "active": self._stage_active,
                "sample_hz": round(self._effective_hz, 1),
                "failures": self._failures,
                "suspended": bool(self._suspended_until),
                "seen": state.seen,
                "zone": state.zone,
                "motion": state.motion,
                "proximity": state.proximity,
            }

    # ------------------------------------------------------------ 内部
    @staticmethod
    def _int_keyed(raw: dict) -> Dict[int, object]:
        out: Dict[int, object] = {}
        for key, value in (raw or {}).items():
            try:
                out[int(key)] = value
            except (TypeError, ValueError):
                continue
        return out

    @staticmethod
    def _stage_key(stage_id: str) -> int:
        text = str(stage_id or "").strip().upper()
        if text.startswith("S"):
            text = text[1:]
        try:
            return int(text.split("_")[0])
        except (TypeError, ValueError):
            return 0

    def _context(self) -> str:
        key = self._stage_key(self._stage_id)
        return f"stage{key}" if key else ""

    def _grab_frame(self) -> Optional[bytes]:
        if self.frame_provider is not None:
            try:
                return self.frame_provider()
            except Exception as exc:
                self.last_error = type(exc).__name__
                return None
        if self.camera is not None:
            return self.camera.read_jpeg()
        return None

    def _store(self, state: HandState, frame: Optional[bytes],
               now: float) -> None:
        with self._lock:
            self._state = state
            if frame is not None:
                self._last_frame = frame
                self._last_frame_at = now

    def _record_success(self) -> None:
        with self._lock:
            self._available = True
            self._service_ok = True
            self._failures = 0
        self.last_error = None

    def _record_failure(self, reason: str) -> None:
        with self._lock:
            self._failures += 1
            failures = self._failures
            # 单次失败就让 available 降为 False（孩子界面看不到），
            # 但后台仍按退避节奏重试，成功一次立刻恢复。
            self._available = False
            if failures == 3:
                self._effective_hz = min(self._effective_hz, 2.0)
            if failures >= 6:
                self._available = False
                self._suspended_until = self._clock() + 30.0
        self.last_error = reason
        if failures in (3, 6):
            self._log("hand_vision_backoff", failures=failures,
                      sample_hz=round(self._effective_hz, 1),
                      suspended=failures >= 6)

    def _loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                active = self._stage_active
                hz = self._effective_hz
            if not active:
                self._wake.wait(0.15)
                self._wake.clear()
                continue
            started = time.monotonic()
            try:
                self.sample_once()
            except Exception as exc:  # 采样线程绝不把异常抛给界面
                self.last_error = type(exc).__name__
                self._record_failure("runtime")
            elapsed = time.monotonic() - started
            self._wake.wait(max(0.02, 1.0 / max(1.0, hz) - elapsed))
            self._wake.clear()

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            try:
                self.events.log(event, **fields)
            except Exception:
                pass

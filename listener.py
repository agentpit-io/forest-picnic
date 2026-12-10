"""麦克风听孩子说话：本地判断「有人在说」，说完一次送讯飞听写识别。

原则（来自 13 号文档）：
- 语音是可选的，听不到、听不懂都不影响游戏，不留任何失败提示；
- 录音只在内存里，识别完立刻丢弃，不落盘；
- 只认几个固定词，不做情绪或能力判断。
"""
from __future__ import annotations

import base64
import collections
import json
import queue
import threading
import time
from typing import Callable, Optional

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - 没有麦克风库时整体降级
    sd = None

from voice import xfyun_signed_url

SAMPLE_RATE = 16000
BLOCK = 640            # 40ms 一帧
MIN_SPEECH_FRAMES = 8  # 至少 320ms 才算一句话
MAX_SPEECH_FRAMES = 100  # 最长 4 秒，防止环境噪声一直录

def average_confidence(scores) -> float:
    """把讯飞词级置信度合成 0–1。

    讯飞实时听写在 PTT 模式下经常把所有词的 ``sc`` 回成 0（字段存在但不可用）。
    0 不应当被当成「零置信度」，否则识别文本正确也会被判成低置信度、语音通道失效。
    因此忽略 <= 0 的分数；一个可用分数都没有时，沿用原设计回退 0.9。
    """
    values = [float(s) for s in scores if s is not None and float(s) > 0.0]
    if not values:
        return 0.9
    return sum(values) / len(values)


class XfyunIAT:
    """讯飞语音听写（流式，短句一次说完）。"""

    HOST = "iat-api.xfyun.cn"
    PATH = "/v2/iat"

    def __init__(self, app_id: str, api_key: str, api_secret: str,
                 timeout_s: float = 8.0, logger=None):
        self.app_id = app_id
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout_s = timeout_s
        self.logger = logger

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.api_key and self.api_secret)

    def recognize(self, pcm: bytes) -> str:
        return self.recognize_ex(pcm)[0]

    def recognize_ex(self, pcm: bytes) -> tuple[str, float]:
        """返回 (识别文本, 平均置信度 0–1)。"""
        from websockets.sync.client import connect

        url = xfyun_signed_url(self.HOST, self.PATH, self.api_key, self.api_secret)
        words = []
        scores = []
        with connect(url, open_timeout=self.timeout_s, max_size=None) as ws:
            step = 1280  # 40ms * 16k * 2B
            for index in range(0, len(pcm), step):
                chunk = pcm[index:index + step]
                status = 0 if index == 0 else 1
                if index + step >= len(pcm):
                    status = 2
                payload = {
                    "common": {"app_id": self.app_id},
                    "business": {"language": "zh_cn", "domain": "iat",
                                 "accent": "mandarin", "vad_eos": 2000, "ptt": 1},
                    "data": {"status": status, "format": "audio/L16;rate=16000",
                             "encoding": "raw",
                             "audio": base64.b64encode(chunk).decode("ascii")},
                }
                ws.send(json.dumps(payload))
                time.sleep(0.02)
            while True:
                message = json.loads(ws.recv(timeout=self.timeout_s))
                code = message.get("code", 0)
                if code != 0:
                    raise RuntimeError(f"{code}: {message.get('message', '')}")
                data = message.get("data") or {}
                result = data.get("result")
                if result:
                    for item in result.get("ws", []):
                        for cw in item.get("cw", []):
                            words.append(str(cw.get("w", "")))
                            score = cw.get("sc")
                            if score is not None:
                                try:
                                    value = float(score)
                                    scores.append(value / 100.0 if value > 1.0 else value)
                                except (TypeError, ValueError):
                                    pass
                if data.get("status") == 2:
                    break
        text = "".join(words)
        return text, max(0.0, min(1.0, average_confidence(scores)))


class MicrophoneListener(threading.Thread):
    """持续听麦克风，检测到一句话就识别并通过回调交出去。"""

    def __init__(self, iat: Optional[XfyunIAT], on_text: Callable[[str], None],
                 logger=None, threshold: int = 0, cooldown_s: float = 3.0,
                 busy_check: Optional[Callable[[], bool]] = None):
        super().__init__(name="mic-listener", daemon=True)
        self.iat = iat
        self.on_text = on_text
        self.logger = logger
        self.threshold = int(threshold)
        self.cooldown_s = cooldown_s
        self.busy_check = busy_check
        self._auto_threshold = 1500
        self._levels = collections.deque(maxlen=250)  # 最近约 10 秒的安静帧
        self._running = True
        self._last_emit = 0.0
        self.status: str = "idle"

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        if sd is None or self.iat is None or not self.iat.configured:
            self.status = "unavailable"
            self._log("mic_unavailable", reason="no_sounddevice_or_credentials")
            return
        # 音频设备可能被上一个进程短暂占用，打不开就等一会重试
        for attempt in range(1, 6):
            if not self._running:
                break
            try:
                stream = sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1,
                                           dtype="int16", blocksize=BLOCK)
                with stream:
                    self.status = "listening"
                    self._calibrate(stream)
                    self._loop(stream)
                break
            except Exception as exc:
                self._log("mic_loop_error", attempt=attempt,
                          error=f"{type(exc).__name__}: {exc}")
                time.sleep(1.0)
        self.status = "stopped"

    def _loop(self, stream) -> None:
        voiced = 0
        silent = 0
        buffer = bytearray()
        speaking = False
        frames = 0
        while self._running:
            data, _ = stream.read(BLOCK)
            frame = bytes(data)
            level = self._level(frame)
            frames += 1

            # 宠物自己在说话时，麦克风听到的是自己的声音：
            # 既不当作孩子说话，也不能拿来估环境噪声。
            if self.busy_check is not None and self.busy_check():
                speaking, voiced, silent, buffer = False, 0, 0, bytearray()
                continue

            self._levels.append(level)
            if frames % 50 == 0:  # 每 2 秒按最近的安静帧重估一次阈值
                self._refresh_threshold()

            if level >= self._threshold_now():
                voiced += 1
                silent = 0
                if not speaking and voiced >= 3:
                    speaking = True
                    buffer = bytearray()
                if speaking:
                    buffer.extend(frame)
                    if len(buffer) >= BLOCK * MAX_SPEECH_FRAMES:
                        self._finish(bytes(buffer), "too_long")
                        speaking, voiced, buffer = False, 0, bytearray()
            else:
                silent += 1
                if speaking:
                    buffer.extend(frame)
                    if silent >= 20:  # 0.8 秒安静，认为说完了
                        self._finish(bytes(buffer), "silence")
                        speaking, voiced, silent, buffer = False, 0, 0, bytearray()
                else:
                    voiced = 0

    # ---------- 内部 ----------
    def _calibrate(self, stream) -> None:
        """阈值由运行中的滚动估计负责；这里只记录启动方式。"""
        mode = "fixed" if self.threshold > 0 else "auto"
        self._log("mic_listening", mode=mode,
                  threshold=self.threshold if self.threshold > 0 else self._auto_threshold)

    @staticmethod
    def _level(frame: bytes) -> int:
        if not frame:
            return 0
        peak = 0
        for i in range(0, len(frame) - 1, 2):
            sample = frame[i] | (frame[i + 1] << 8)
            if sample > 32767:
                sample -= 65536
            value = sample if sample >= 0 else -sample
            if value > peak:
                peak = value
        return peak

    def _threshold_now(self) -> int:
        return self.threshold if self.threshold > 0 else self._auto_threshold

    def _refresh_threshold(self) -> None:
        """按最近 10 秒的安静段重估阈值，环境变安静时自动变灵敏。"""
        if self.threshold > 0 or len(self._levels) < 25:
            return
        values = sorted(self._levels)
        low = values[max(0, int(len(values) * 0.2) - 1)]
        before = self._auto_threshold
        self._auto_threshold = min(8000, max(500, int(low * 1.8)))
        if abs(self._auto_threshold - before) > 300:
            self._log("mic_threshold", low=low, threshold=self._auto_threshold)

    def _finish(self, pcm: bytes, reason: str) -> None:
        if len(pcm) < BLOCK * MIN_SPEECH_FRAMES:
            return
        if self.busy_check is not None and self.busy_check():
            self._log("asr_skipped_busy")  # 宠物自己在说话，这段是回声
            return
        if time.monotonic() - self._last_emit < self.cooldown_s:
            return
        try:
            text = self.iat.recognize(pcm)
        except Exception as exc:
            self._log("asr_failed", error=f"{type(exc).__name__}: {exc}")
            return
        text = (text or "").strip()
        if not text:
            return
        self._last_emit = time.monotonic()
        self._log("asr_result", text=text, reason=reason)
        try:
            self.on_text(text)
        except Exception as exc:
            self._log("asr_callback_error", error=f"{type(exc).__name__}: {exc}")

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(event, **fields)

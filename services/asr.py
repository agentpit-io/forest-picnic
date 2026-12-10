"""按键说话（Push-to-talk）与有限词表识别。

原则（V2 G4 / 第 4.4 节）：
- 默认不监听；只有按住麦克风按钮才采集；
- 录音只在内存里，识别完立即丢弃，不落盘；
- 只认阶段一的有限词表，不做声纹/情绪判断；
- 低置信度不显示红色报错，回退到图卡；
- 停止/休息/不要优先级最高。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

try:
    import sounddevice as sd
except Exception:  # pragma: no cover - 服务器没有声卡/库时整体降级
    sd = None

SAMPLE_RATE = 16000
BLOCK = 640  # 40ms


# 词表：词 -> 意图。同一个意图可以有多个说法。
VOCABULARY: Dict[str, str] = {
    "停止": "stop",
    "停": "stop",
    "休息": "rest",
    "不要": "rest",
    "不要了": "rest",
    "帮助": "help",
    "帮我": "help",
    "再说一次": "repeat",
    "再来一次": "repeat",
    "重说": "repeat",
    "跳过": "skip",
    "击掌": "highfive",
    "拍手": "highfive",
    "你好": "hello",
    "您好": "hello",
    "嗨": "hello",
}

# 数字越小优先级越高：停止/休息/不要永远先处理。
# 阶段二在同一个函数上扩展词表；阶段一的相对顺序保持不变。
INTENT_PRIORITY = {
    "stop": 0,
    "rest": 1,
    "no": 2,
    "help": 3,
    "repeat": 4,
    "skip": 5,
    "highfive": 6,
    "hello": 7,
    "apple": 8,
    "banana": 8,
    "cookie": 8,
    "enough": 9,
    "none": 10,
    "yes": 11,
    "change": 12,
    "continue": 13,
    "end": 14,
}

HIGH_PRIORITY_INTENTS = {"stop", "rest"}

DEFAULT_HIGH = 0.80
DEFAULT_MEDIUM = 0.50


@dataclass(frozen=True)
class ASRDecision:
    intent: Optional[str]
    bucket: str          # high / medium / low / unmatched
    confidence: float
    matched_word: str = ""
    # 阶段二把「不要」也作为高优先级意图；为空时沿用阶段一默认。
    high_priority: Tuple[str, ...] = ()

    @property
    def is_high_priority(self) -> bool:
        intents = self.high_priority or HIGH_PRIORITY_INTENTS
        return self.intent in intents


@dataclass(frozen=True)
class ASRResult:
    text: str
    confidence: float


def _normalize(text: str) -> str:
    return "".join(ch for ch in (text or "").strip().lower()
                   if not ch.isspace() and ch not in "，。！？、,.!?;；:：\"'“”‘’")


def classify(text: str, confidence: float, high: float = DEFAULT_HIGH,
             medium: float = DEFAULT_MEDIUM,
             vocabulary: Optional[Dict[str, str]] = None,
             high_priority: Optional[Iterable[str]] = None) -> ASRDecision:
    """把识别文本映射成意图，并给出置信度档位。

    低置信度 -> low（控制器回退图卡）；
    中置信度 -> medium（高亮候选图卡/图卡确认）；
    高置信度 -> high（执行）。
    文本里出现多个词时，按停止 > 休息 > 不要 > 帮助 > ... 排序。
    vocabulary/high_priority 允许阶段二复用同一套识别器而不改变阶段一行为。
    """
    clean = _normalize(text)
    confidence = max(0.0, min(1.0, float(confidence if confidence is not None else 0.0)))
    priority_override = tuple(high_priority or ())
    if not clean:
        return ASRDecision(None, "low", confidence, "", priority_override)

    words = VOCABULARY if vocabulary is None else vocabulary
    matches = []
    for word, intent in words.items():
        if word and word in clean:
            matches.append((INTENT_PRIORITY.get(intent, 99), -len(word), word, intent))
    if not matches:
        return ASRDecision(None, "unmatched", confidence, "", priority_override)

    matches.sort()
    _, _, word, intent = matches[0]
    if confidence < medium:
        bucket = "low"
    elif confidence < high:
        bucket = "medium"
    else:
        bucket = "high"
    return ASRDecision(intent, bucket, confidence, word, priority_override)


class PushToTalkRecorder:
    """按住才录，松开返回内存里的 PCM；不写磁盘。"""

    def __init__(self, max_record_s: float = 6.0):
        self.max_record_s = float(max_record_s)
        self.available = sd is not None
        self._stream = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._buffer = bytearray()
        self._lock = threading.Lock()

    def start(self) -> bool:
        if not self.available or self._running:
            return bool(self._running)
        try:
            self._stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=BLOCK)
            self._stream.start()
        except Exception:
            self.available = False
            self._close_stream()
            return False
        with self._lock:
            self._buffer = bytearray()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="ptt-recorder", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> bytes:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self._close_stream()
        with self._lock:
            pcm = bytes(self._buffer)
            self._buffer = bytearray()
        return pcm

    def cancel(self) -> None:
        self.stop()

    def _loop(self) -> None:
        max_bytes = int(self.max_record_s * SAMPLE_RATE * 2)
        while self._running and self._stream is not None:
            try:
                data, overflowed = self._stream.read(BLOCK)
            except Exception:
                break
            with self._lock:
                if len(self._buffer) < max_bytes:
                    self._buffer.extend(bytes(data))

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None


class Stage1ASR:
    def __init__(self, config: Optional[dict] = None, events=None,
                 iat: Any = None, recorder: Any = None,
                 vocabulary: Optional[Dict[str, str]] = None,
                 high_priority: Optional[Iterable[str]] = None):
        self.cfg = config or {}
        self.events = events
        self.high = float(self.cfg.get("high_confidence", DEFAULT_HIGH))
        self.medium = float(self.cfg.get("medium_confidence", DEFAULT_MEDIUM))
        self.enabled = bool(self.cfg.get("enabled", True))
        self._iat = iat
        self._recorder = recorder or PushToTalkRecorder(
            max_record_s=float(self.cfg.get("max_record_s", 6.0)))
        # 阶段二注入自己的词表；None 时保持阶段一默认词表。
        self.vocabulary = vocabulary
        self.high_priority = tuple(high_priority or ())
        self._started_at = 0.0
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return bool(self.enabled
                    and self._recorder is not None
                    and getattr(self._recorder, "available", False)
                    and self._iat is not None
                    and getattr(self._iat, "configured", False))

    def start_recording(self) -> bool:
        if not self.enabled:
            self._log("asr_unavailable", reason="disabled")
            return False
        if self._recorder is None or not getattr(self._recorder, "available", False):
            self._log("asr_unavailable", reason="no_microphone")
            return False
        if not (self._iat is not None and getattr(self._iat, "configured", False)):
            self._log("asr_unavailable", reason="no_credentials")
            return False
        ok = bool(self._recorder.start())
        if ok:
            with self._lock:
                self._started_at = time.monotonic()
            self._log("asr_started")
        else:
            self._log("asr_unavailable", reason="device_open_failed")
        return ok

    def stop_recording(self) -> bytes:
        if self._recorder is None:
            return b""
        pcm = self._recorder.stop() or b""
        with self._lock:
            started = self._started_at or time.monotonic()
        self._log("asr_recorded", duration_ms=int((time.monotonic() - started) * 1000),
                  bytes=len(pcm))
        return pcm

    def recognize_pcm(self, pcm: bytes) -> Optional[ASRResult]:
        if not pcm or len(pcm) < BLOCK * 4:
            self._log("asr_no_speech", bytes=len(pcm))
            return None
        if self._iat is None or not getattr(self._iat, "configured", False):
            self._log("asr_unavailable", reason="no_credentials")
            return None
        try:
            if hasattr(self._iat, "recognize_ex"):
                text, confidence = self._iat.recognize_ex(pcm)
            else:
                text, confidence = self._iat.recognize(pcm), 0.9
        except Exception as exc:
            self._log("asr_failed", error=type(exc).__name__)
            return None
        return ASRResult(str(text or ""), float(confidence))

    def decide(self, result: Optional[ASRResult]) -> ASRDecision:
        """识别结果 -> 决策，并把结构化结果写日志（不写原始文本）。"""
        if result is None:
            decision = ASRDecision(None, "low", 0.0, "", self.high_priority)
        else:
            decision = classify(result.text, result.confidence, self.high, self.medium,
                                vocabulary=self.vocabulary,
                                high_priority=self.high_priority)
        self._log("asr_result", intent=decision.intent or "",
                  bucket=decision.bucket, confidence=round(decision.confidence, 2),
                  matched_word=decision.matched_word)
        return decision

    def process_text(self, text: str, confidence: float = 0.95) -> ASRDecision:
        """测试/集成用：跳过录音，直接走词表与置信度判定。"""
        return self.decide(ASRResult(text, confidence))

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            self.events.log(event, **fields)

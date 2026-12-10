"""宠物配音：讯飞在线合成 + 本地缓存 + 系统语音兜底。

优先级：
1. 缓存命中 → 直接播本地 MP3，零延迟、不联网；
2. 讯飞在线合成 → 落盘缓存，之后都走 1；
3. 没配凭据、合成失败、断网 → macOS `say -v Tingting` 兜底，保证演示有声音。

设计约束（来自 13 号文档）：
- 只说话，不加背景音乐；播放音量默认 0.2；
- 「休息」必须立刻打断，不把话说一半留在耳朵里；
- 所有异常静默，不弹错误、不阻塞界面。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from email.utils import formatdate
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

try:
    from websockets.sync.client import connect as ws_connect
except Exception:  # pragma: no cover - 未安装 websockets 时只剩缓存/兜底
    ws_connect = None


class VoiceError(RuntimeError):
    pass


def xfyun_signed_url(host: str, path: str, api_key: str, api_secret: str) -> str:
    """讯飞 WebSocket 通用鉴权：TTS 和听写共用同一套签名。"""
    date = formatdate(timeval=None, localtime=False, usegmt=True)
    origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
    digest = hmac.new(api_secret.encode("utf-8"), origin.encode("utf-8"),
                      hashlib.sha256).digest()
    signature = base64.b64encode(digest).decode("ascii")
    auth_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(auth_origin.encode("utf-8")).decode("ascii")
    query = urlencode({"authorization": authorization, "date": date, "host": host})
    return f"wss://{host}{path}?{query}"


class XfyunTTS:
    """讯飞在线语音合成（WebSocket 流式，短句一次返回）。"""

    HOST = "tts-api.xfyun.cn"
    PATH = "/v2/tts"

    def __init__(self, app_id: str, api_key: str, api_secret: str,
                 vcn: str = "x4_lingxiaoyue", fallback_vcn: str = "xiaoyan",
                 speed: int = 45, pitch: int = 48, volume: int = 50,
                 timeout_s: float = 10.0, logger=None):
        self.app_id = app_id
        self.api_key = api_key
        self.api_secret = api_secret
        self.vcn = vcn
        self.fallback_vcn = fallback_vcn
        self.speed = int(speed)
        self.pitch = int(pitch)
        self.volume = int(volume)
        self.timeout_s = float(timeout_s)
        self.logger = logger

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.api_key and self.api_secret and ws_connect)

    def synthesize(self, text: str) -> bytes:
        """返回 MP3 字节。音色无权限时自动回退到默认音色。"""
        last_error: Optional[Exception] = None
        for vcn in self._candidates():
            try:
                return self._synthesize_with(vcn, text)
            except Exception as exc:
                last_error = exc
                self._log("tts_error", vcn=vcn, error=f"{type(exc).__name__}: {exc}")
        raise VoiceError(str(last_error) if last_error else "tts_failed")

    def _candidates(self):
        names = [self.vcn]
        if self.fallback_vcn and self.fallback_vcn != self.vcn:
            names.append(self.fallback_vcn)
        return names

    def _synthesize_with(self, vcn: str, text: str) -> bytes:
        url = self._signed_url()
        payload = {
            "common": {"app_id": self.app_id},
            "business": {
                "vcn": vcn,
                "speed": self.speed,
                "volume": self.volume,
                "pitch": self.pitch,
                "aue": "lame",
                "auf": "audio/L16;rate=16000",
                "sfl": 1,
                "tte": "UTF8",
            },
            "data": {
                "text": base64.b64encode(text.encode("utf-8")).decode("ascii"),
                "status": 2,
            },
        }
        audio = bytearray()
        with ws_connect(url, open_timeout=self.timeout_s,
                        close_timeout=2, max_size=None) as ws:
            ws.send(json.dumps(payload))
            while True:
                raw = ws.recv(timeout=self.timeout_s)
                message = json.loads(raw)
                code = message.get("code", 0)
                if code != 0:
                    raise VoiceError(f"{code}: {message.get('message', '')}")
                data = message.get("data") or {}
                chunk = data.get("audio")
                if chunk:
                    audio.extend(base64.b64decode(chunk))
                if data.get("status") == 2:
                    break
        if not audio:
            raise VoiceError("empty_audio")
        return bytes(audio)

    def _signed_url(self) -> str:
        return xfyun_signed_url(self.HOST, self.PATH, self.api_key, self.api_secret)

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(event, **fields)


class VoiceService:
    """台词播放队列：入队立刻返回，说话在后台线程串行完成。"""

    def __init__(self, config: Optional[dict] = None, logger=None,
                 tts: Optional[XfyunTTS] = None, player=None):
        cfg = config or {}
        self.logger = logger
        self.enabled = bool(cfg.get("enabled", True))
        self.volume = max(0.0, min(1.0, float(cfg.get("playback_volume", 0.2))))
        self.say_voice = str(cfg.get("system_voice", "Tingting"))
        self.say_rate = int(cfg.get("system_rate", 150))
        self.cache_dir = Path(cfg.get("cache_dir", "voice_cache"))
        if not self.cache_dir.is_absolute():
            self.cache_dir = Path(__file__).resolve().parent / self.cache_dir

        self._tts = tts or XfyunTTS(
            app_id=str(cfg.get("app_id", "") or os.environ.get("XFYUN_APP_ID", "")),
            api_key=str(cfg.get("api_key", "") or os.environ.get("XFYUN_API_KEY", "")),
            api_secret=str(cfg.get("api_secret", "") or os.environ.get("XFYUN_API_SECRET", "")),
            vcn=str(cfg.get("vcn", "x4_lingxiaoyue")),
            fallback_vcn=str(cfg.get("fallback_vcn", "xiaoyan")),
            speed=int(cfg.get("speed", 45)),
            pitch=int(cfg.get("pitch", 48)),
            volume=int(cfg.get("volume", 50)),
            timeout_s=float(cfg.get("timeout_s", 10)),
            logger=logger,
        )
        self._player = player  # 测试可注入
        self._queue: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._gen = 0
        self._proc: Optional[subprocess.Popen] = None
        self._last_text = ""
        self._last_ts = 0.0
        self._speaking_until = 0.0
        self._tts_cooldown_until = 0.0
        self._running = True
        self._thread: Optional[threading.Thread] = None
        self._prefetch_thread: Optional[threading.Thread] = None
        if self.enabled:
            self._thread = threading.Thread(target=self._worker, name="voice", daemon=True)
            self._thread.start()

    # ---------- 对外 ----------
    def speak(self, text: str, force: bool = False) -> None:
        """入队即返回。相同台词 2 秒内不重复播放（防止台词升级时重播）。

        force=True 用于「再说一次」：孩子主动要求重播时不抑制。
        """
        text = (text or "").strip()
        if not self.enabled or not text:
            return
        now = time.monotonic()
        if not force and text == self._last_text and now - self._last_ts < 2.0:
            return
        self._last_text, self._last_ts = text, now
        self._queue.put(text)

    def play_file(self, path: str | Path) -> None:
        """直接播放一个本地音频资产（阶段一核心台词优先走这里）。"""
        if not self.enabled:
            return
        self._queue.put(("file", str(path)))

    def prefetch(self, texts) -> None:
        """后台把固定台词合成进缓存，但不播放。

        用独立线程而不是播放队列：预合成不能被第一次「停掉上一句」误伤，
        也不能让麦克风半双工把预合成队列当成“正在说话”。
        """
        if not self.enabled:
            return
        items = []
        for text in texts or ():
            text = str(text or "").strip()
            if text and not self._cache_path(text).exists() and text not in items:
                items.append(text)
        if not items:
            return
        self._prefetch_thread = threading.Thread(
            target=self._prefetch_worker, args=(items,),
            name="voice-prefetch", daemon=True)
        self._prefetch_thread.start()

    def _prefetch_worker(self, texts) -> None:
        with self._lock:
            gen = self._gen
        for text in texts:
            if self._cancelled(gen):
                break
            try:
                self._prefetch_blocking(text, gen)
            except Exception as exc:  # 预合成失败不影响游戏
                self._log("voice_error", text=text,
                          error=f"{type(exc).__name__}: {exc}")

    def stop(self) -> None:
        """立刻静音：清空待播、打断正在合成的、杀掉正在播放的。"""
        with self._lock:
            self._gen += 1
        while True:
            try:
                self._queue.get_nowait()
            except Exception:
                break
        self._kill_proc()

    def close(self) -> None:
        self._running = False
        self.stop()
        self._queue.put(None)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        if self._prefetch_thread is not None and self._prefetch_thread.is_alive():
            self._prefetch_thread.join(timeout=1.5)

    @property
    def provider(self) -> str:
        if not self.enabled:
            return "off"
        return "xfyun" if self._tts.configured else "system"

    @property
    def is_speaking(self) -> bool:
        """正在说话（含刚说完 0.3 秒余量）：麦克风此时要闭嘴，防止自触发。"""
        return time.monotonic() < self._speaking_until

    @property
    def is_busy(self) -> bool:
        """正在说话或还有台词排队：按键说话开始时先停掉，避免录进自己的声音。"""
        return self.is_speaking or not self._queue.empty()

    # ---------- 后台线程 ----------
    def _worker(self) -> None:
        while self._running:
            item = self._queue.get()
            if item is None:
                break
            with self._lock:
                gen = self._gen
            try:
                if isinstance(item, tuple) and item[0] == "prefetch":
                    self._prefetch_blocking(item[1], gen)
                elif isinstance(item, tuple) and item[0] == "file":
                    self._play_file_blocking(item[1], gen)
                else:
                    self._speak_blocking(item, gen)
            except Exception as exc:  # 配音绝不能拖垮游戏
                self._log("voice_error", text=str(item), error=f"{type(exc).__name__}: {exc}")

    def _prefetch_blocking(self, text: str, gen: int) -> None:
        """只合成落盘，不播放；失败静默，等真正要说话时再兜底。"""
        path = self._cache_path(text)
        if path.exists() or self._cancelled(gen):
            return
        audio = self._synthesize(text)
        if audio and not self._cancelled(gen):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(audio)

    def _speak_blocking(self, text: str, gen: int) -> None:
        path = self._cache_path(text)
        if not path.exists():
            audio = self._synthesize(text)
            if audio:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(audio)
        if self._cancelled(gen):
            return
        if path.exists():
            self._play_file(path, gen)
        else:
            self._say(text, gen)

    def _play_file_blocking(self, path: str, gen: int) -> None:
        if self._cancelled(gen):
            return
        target = Path(path)
        if target.exists():
            self._play_file(target, gen)
        else:
            self._log("voice_play_failed", file=target.name, error="asset_missing")

    def _synthesize(self, text: str) -> Optional[bytes]:
        if not self._tts.configured:
            return None
        if time.monotonic() < self._tts_cooldown_until:
            return None  # 刚失败过，冷却期内直接走系统语音
        try:
            audio = self._tts.synthesize(text)
            self._log("tts_ok", text=text, bytes=len(audio))
            return audio
        except Exception as exc:
            self._tts_cooldown_until = time.monotonic() + 60.0
            self._log("tts_fallback", text=text, error=f"{type(exc).__name__}: {exc}")
            return None

    def _play_file(self, path: Path, gen: int) -> None:
        self._log("voice_play", file=path.name, source="cache", volume=self.volume)
        if self._player is not None:
            self._player(str(path), self.volume)
            return
        self._run_proc(["afplay", "-v", f"{self.volume:.2f}", str(path)], gen)

    def _say(self, text: str, gen: int) -> None:
        self._log("voice_play", file="system-say", source="system")
        self._run_proc(["say", "-v", self.say_voice, "-r", str(self.say_rate), text], gen)

    def _run_proc(self, cmd: list, gen: int) -> None:
        if self._cancelled(gen):
            return
        with self._lock:
            cancelled = gen != self._gen
        if cancelled:
            return
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            self._log("voice_play_failed", cmd=cmd[0], error=f"{type(exc).__name__}: {exc}")
            return
        with self._lock:
            self._proc = proc
        self._speaking_until = time.monotonic() + 30.0  # 上限，避免异常时永久静音麦克风
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception:
                pass
        finally:
            self._speaking_until = time.monotonic() + 0.3
            with self._lock:
                if self._proc is proc:
                    self._proc = None

    def _kill_proc(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            proc.kill()
        except Exception:
            pass

    # ---------- 工具 ----------
    def _cancelled(self, gen: int) -> bool:
        with self._lock:
            return gen != self._gen or not self._running

    def _cache_path(self, text: str) -> Path:
        key = hashlib.sha1(f"{self._tts.vcn}|{self.speed_key()}|{text}".encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.mp3"

    def speed_key(self) -> str:
        speed = getattr(self._tts, "speed", "")
        pitch = getattr(self._tts, "pitch", "")
        return f"{speed}-{pitch}"

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(event, **fields)


def has_system_say() -> bool:
    return sys.platform == "darwin" and shutil.which("say") is not None

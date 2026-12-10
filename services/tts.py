"""阶段一配音：固定团团声线、字幕先行、核心台词优先本地资产。

优先级：
1. assets/audio/<prompt_id>.mp3|wav（预生成，零延迟）；
2. 讯飞在线合成 + 本地缓存（沿用 voice.VoiceService）；
3. 系统语音（仅 macOS，有 say 时）；
4. 静默：只显示字幕，游戏照常。

「休息/停止」由控制器先调用 stop()，保证当前语音立即中断；
prompt.voice_on_enter=False 的台词不会再起新声音。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable, Optional

import voice as voice_module
from core.config import resolve_path
from voice import VoiceService, has_system_say


def _credentials(cfg: dict) -> bool:
    return bool(
        (cfg.get("app_id") or os.environ.get("XFYUN_APP_ID"))
        and (cfg.get("api_key") or os.environ.get("XFYUN_API_KEY"))
        and (cfg.get("api_secret") or os.environ.get("XFYUN_API_SECRET"))
    )


def detect_provider(cfg: dict) -> str:
    if not cfg.get("enabled", True):
        return "off"
    if str(cfg.get("mode", "auto")).lower() == "silent":
        return "silent"
    if _credentials(cfg) and getattr(voice_module, "ws_connect", None) is not None:
        return "xfyun"
    if has_system_say():
        return "system"
    return "silent"


class Stage1Voice:
    def __init__(self, config: Optional[dict] = None, events=None,
                 service: Any = None, player=None):
        self.cfg = config or {}
        self.events = events
        self.assets_dir = resolve_path(str(self.cfg.get("assets_dir", "assets/audio")))
        self.muted = False
        if service is not None:
            self._service = service
            self.provider = getattr(service, "provider", "injected")
        else:
            self.provider = detect_provider(self.cfg)
            if self.provider in ("xfyun", "system"):
                self._service = VoiceService(self.cfg, logger=events, player=player)
            else:
                self._service = None

    # ------------------------------------------------------------ 播放
    def speak_prompt(self, prompt, force: bool = False) -> bool:
        if self.muted:
            self._log("voice_muted", prompt_id=getattr(prompt, "prompt_id", None))
            return False
        if not getattr(prompt, "voice_on_enter", True) and not force:
            self._log("voice_suppressed", prompt_id=getattr(prompt, "prompt_id", None),
                      reason="priority_silent")
            return False

        asset = self._asset_for(prompt)
        if asset is not None and self._service is not None:
            self._service.play_file(asset)
            self._log("voice_request", prompt_id=getattr(prompt, "prompt_id", None),
                      source="asset", voice_profile_id=getattr(prompt, "voice_profile_id", ""))
            return True

        text = str(getattr(prompt, "voice_text", "") or "").strip()
        if self._service is not None and text:
            self._service.speak(text, force=force)
            self._log("voice_request", prompt_id=getattr(prompt, "prompt_id", None),
                      source=self.provider,
                      voice_profile_id=getattr(prompt, "voice_profile_id", ""),
                      chars=len(text))
            return True

        self._log("voice_silent", prompt_id=getattr(prompt, "prompt_id", None),
                  reason="no_backend")
        return False

    def stop(self, reason: str = "") -> None:
        if self._service is not None:
            self._service.stop()
        self._log("voice_stop", reason=reason)

    def prefetch(self, prompts: Iterable[Any]) -> None:
        if self._service is None:
            return
        texts = []
        for prompt in prompts:
            text = str(getattr(prompt, "voice_text", "") or "").strip()
            if text and getattr(prompt, "voice_on_enter", True) and text not in texts:
                texts.append(text)
        if texts:
            self._service.prefetch(texts)

    # ------------------------------------------------------------ 状态
    @property
    def is_speaking(self) -> bool:
        return bool(self._service is not None and self._service.is_speaking)

    @property
    def is_busy(self) -> bool:
        if self._service is None:
            return False
        return bool(getattr(self._service, "is_busy", self._service.is_speaking))

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)
        if self.muted:
            self.stop("mute")
            self._log("voice_muted", reason="adult_toggle")
        else:
            self._log("voice_unmuted")

    def close(self) -> None:
        if self._service is not None:
            self._service.close()

    # ------------------------------------------------------------ 内部
    def _asset_for(self, prompt) -> Optional[Path]:
        explicit = getattr(prompt, "audio_asset", None)
        candidates = []
        if explicit:
            candidates.append(resolve_path(explicit, self.assets_dir.parent))
        for suffix in (".mp3", ".wav"):
            candidates.append(self.assets_dir / f"{getattr(prompt, 'prompt_id', '')}{suffix}")
        for path in candidates:
            if path.exists():
                return path
        return None

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            self.events.log(event, **fields)

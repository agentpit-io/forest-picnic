"""OneAPI（OpenAI 兼容）文本与视觉客户端。

模型：gemini-3.8-flash（文本 + 视觉多模态）。
密钥只从环境变量读取，绝不写入代码或日志。
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional


class ModelError(RuntimeError):
    pass


@dataclass
class ModelConfig:
    base_url: str = ""
    api_key: str = ""
    text_model: str = "gemini-3.8-flash"
    vision_model: str = "gemini-3.8-flash"
    timeout_s: float = 20.0
    max_tokens: int = 96

    @classmethod
    def from_env(cls, base_url: Optional[str] = None, **kwargs) -> "ModelConfig":
        return cls(
            base_url=(base_url or os.environ.get("ONEAPI_BASE_URL") or cls.base_url).rstrip("/"),
            api_key=os.environ.get("ONEAPI_API_KEY", ""),
            text_model=os.environ.get("ONEAPI_TEXT_MODEL", kwargs.pop("text_model", "gemini-3.8-flash")),
            vision_model=os.environ.get("ONEAPI_VISION_MODEL", kwargs.pop("vision_model", "gemini-3.8-flash")),
            **kwargs,
        )


class ModelClient:
    def __init__(self, config: ModelConfig):
        self.config = config

    @property
    def available(self) -> bool:
        return bool(self.config.api_key)

    # ---------- 文本 ----------
    def chat(self, prompt: str, system: str = "", max_tokens: Optional[int] = None,
             temperature: float = 0.6) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.config.text_model,
            "messages": messages,
            "max_tokens": max_tokens or self.config.max_tokens,
            "temperature": temperature,
        }
        data = self._post(payload)
        return self._extract_text(data)

    # ---------- 视觉 ----------
    def vision(self, image_png: bytes, prompt: str, max_tokens: int = 64,
               mime: str = "image/png") -> str:
        """默认仍是 PNG；手部 runtime 复用同一帧时可传 image/jpeg。"""
        b64 = base64.b64encode(image_png).decode("ascii")
        payload = {
            "model": self.config.vision_model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url",
                     "image_url": {"url": f"data:{mime};base64," + b64}},
                ],
            }],
            "max_tokens": max_tokens,
            "temperature": 0.2,
        }
        data = self._post(payload)
        return self._extract_text(data)

    # ---------- 内部 ----------
    def _post(self, payload: dict) -> dict:
        if not self.available:
            raise ModelError("ONEAPI_API_KEY 未设置")
        if not self.config.base_url:
            raise ModelError("ONEAPI_BASE_URL 未设置")
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + self.config.api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_s) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise ModelError(f"HTTP {exc.code}: {detail}") from exc
        except Exception as exc:  # 网络/超时
            raise ModelError(f"{type(exc).__name__}: {exc}") from exc
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise ModelError("返回不是 JSON") from exc

    @staticmethod
    def _extract_text(data: dict) -> str:
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelError("返回结构异常") from exc
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                elif isinstance(item, str):
                    parts.append(item)
            return "".join(parts).strip()
        return str(content).strip()

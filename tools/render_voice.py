"""把阶段一核心台词预生成到 assets/audio/<prompt_id>.mp3。

没有讯飞凭据时直接跳过（游戏只显示字幕），不会报错、不会写空文件。

用法：
    set -a && . ./.env && set +a
    .venv/bin/python tools/render_voice.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.config import load_config, resolve_path  # noqa: E402
from core.prompts import PROMPTS  # noqa: E402
from voice import XfyunTTS  # noqa: E402


def main() -> int:
    cfg = load_config()
    voice_cfg = cfg.get("voice", {}) or {}
    tts = XfyunTTS(
        app_id=str(voice_cfg.get("app_id", "")),
        api_key=str(voice_cfg.get("api_key", "")),
        api_secret=str(voice_cfg.get("api_secret", "")),
        vcn=str(voice_cfg.get("vcn", "xiaoqi")),
        fallback_vcn=str(voice_cfg.get("fallback_vcn", "xiaoyan")),
        speed=int(voice_cfg.get("speed", 45)),
        pitch=int(voice_cfg.get("pitch", 48)),
        volume=int(voice_cfg.get("volume", 50)),
        timeout_s=float(voice_cfg.get("timeout_s", 10)),
    )
    if not tts.configured:
        print("SKIP: 没有讯飞凭据；阶段一会只显示字幕，图卡照常。")
        return 0

    out_dir = resolve_path(str(voice_cfg.get("assets_dir", "assets/audio")))
    out_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for prompt in PROMPTS.values():
        if not prompt.voice_on_enter or not prompt.voice_text:
            continue
        target = out_dir / f"{prompt.prompt_id}.mp3"
        if target.exists():
            print(f"CACHED {target.name}")
            continue
        try:
            audio = tts.synthesize(prompt.voice_text)
        except Exception as exc:
            print(f"SKIP {prompt.prompt_id}: {type(exc).__name__}")
            continue
        target.write_bytes(audio)
        count += 1
        print(f"WROTE {target.name} ({len(audio)} bytes)")
    print(f"DONE generated={count} dir={out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

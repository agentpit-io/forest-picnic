"""击掌成功后的掌声反馈。

- 固定 5 秒音效，低音量（默认 0.25）；
- 没有音频设备/播放器时静默，不阻断游戏；
- 休息/停止/翻页调用 stop()，立即掐断。
"""
from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional


class ApplausePlayer:
    def __init__(self, config: Optional[dict] = None, events=None):
        cfg = config or {}
        self.path = Path(str(cfg.get("applause_asset", "assets/audio/applause_5s.wav")))
        self.volume = max(0.0, min(1.0, float(cfg.get("applause_volume", 0.25))))
        self.events = events
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    def _command(self) -> Optional[list]:
        if shutil.which("afplay"):
            return ["afplay", "-v", f"{self.volume:.2f}", str(self.path)]
        if shutil.which("paplay"):
            return ["paplay", f"--volume={int(self.volume * 65536)}", str(self.path)]
        if shutil.which("aplay"):
            return ["aplay", "-q", str(self.path)]
        return None

    def play(self, duration_ms: Optional[int] = None) -> bool:
        self.stop()
        if not self.path.exists():
            self._log("applause_unavailable", reason="missing_asset",
                      path=str(self.path))
            return False
        cmd = self._command()
        if cmd is None:
            self._log("applause_unavailable", reason="no_player")
            return False
        try:
            with self._lock:
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._log("applause_played", file=str(self.path),
                      duration_ms=duration_ms)
            return True
        except Exception as exc:
            self._log("applause_unavailable", reason=type(exc).__name__)
            with self._lock:
                self._proc = None
            return False

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        self.stop()

    def _log(self, event: str, **fields) -> None:
        if self.events is not None:
            try:
                self.events.log(event, **fields)
            except Exception:
                pass

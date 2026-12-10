from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT  # noqa: F401
from voice import VoiceService


class FakeTTS:
    configured = True
    vcn = "test_vcn"
    speed = 45
    pitch = 48

    def __init__(self):
        self.calls = []

    def synthesize(self, text):
        self.calls.append(text)
        return b"fake-mp3-bytes"


class BoomTTS(FakeTTS):
    def synthesize(self, text):
        self.calls.append(text)
        raise RuntimeError("network down")


class VoiceServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.played = []

    def tearDown(self):
        self.tmp.cleanup()

    def _service(self, tts):
        return VoiceService(
            {"enabled": True, "cache_dir": self.tmp.name, "playback_volume": 0.2},
            tts=tts,
            player=lambda path, volume: self.played.append((path, volume)),
        )

    def test_cache_hit_plays_without_network(self):
        tts = FakeTTS()
        svc = self._service(tts)
        try:
            path = svc._cache_path("你好呀")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"cached")
            svc.speak("你好呀")
            time.sleep(0.3)
            self.assertEqual(tts.calls, [])
            self.assertEqual(len(self.played), 1)
            self.assertEqual(self.played[0][1], 0.2)
        finally:
            svc.close()

    def test_cache_miss_synthesizes_then_plays(self):
        tts = FakeTTS()
        svc = self._service(tts)
        try:
            svc.speak("谢谢你")
            time.sleep(0.4)
            self.assertEqual(tts.calls, ["谢谢你"])
            self.assertTrue(svc._cache_path("谢谢你").exists())
            self.assertEqual(len(self.played), 1)
        finally:
            svc.close()

    def test_prefetch_synthesizes_without_playing(self):
        tts = FakeTTS()
        svc = self._service(tts)
        try:
            svc.prefetch(["你好呀", "没看清"])
            time.sleep(0.5)
            self.assertEqual(sorted(tts.calls), ["你好呀", "没看清"])
            self.assertTrue(svc._cache_path("你好呀").exists())
            self.assertTrue(svc._cache_path("没看清").exists())
            self.assertEqual(self.played, [], "预合成不能直接播放")
        finally:
            svc.close()

    def test_duplicate_line_skipped(self):
        svc = self._service(FakeTTS())
        try:
            svc.speak("没看清")
            svc.speak("没看清")
            self.assertEqual(svc._queue.qsize(), 1)
        finally:
            svc.close()

    def test_stop_clears_queue(self):
        played = []

        class SlowTTS(FakeTTS):
            def synthesize(self, text):
                time.sleep(0.5)
                return b"x"

        svc = self._service(SlowTTS())
        try:
            svc.speak("第一句")
            svc.speak("第二句")
            svc.speak("第三句")
            svc.stop()
            time.sleep(0.1)
            self.assertEqual(svc._queue.qsize(), 0)
        finally:
            svc.close()

    def test_tts_failure_falls_back_to_system_voice(self):
        tts = BoomTTS()
        svc = self._service(tts)
        calls = []

        class FakeProc:
            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        def fake_popen(cmd, **kwargs):
            calls.append(cmd)
            return FakeProc()

        try:
            with mock.patch("voice.subprocess.Popen", fake_popen):
                svc.speak("休息一下")
                time.sleep(0.4)
            self.assertEqual(tts.calls, ["休息一下"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "say")
            self.assertIn("休息一下", calls[0])
        finally:
            svc.close()

    def test_provider_reports_system_without_credentials(self):
        svc = VoiceService({"enabled": True, "cache_dir": self.tmp.name})
        try:
            self.assertEqual(svc.provider, "system")
        finally:
            svc.close()

    def test_disabled_does_nothing(self):
        played = []
        svc = VoiceService({"enabled": False, "cache_dir": self.tmp.name},
                           player=lambda p, v: played.append(p))
        svc.speak("你好呀")
        time.sleep(0.1)
        self.assertEqual(played, [])
        self.assertEqual(svc.provider, "off")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.prompts import (
    PROMPTS,
    S1_END_01,
    S1_HELLO_01,
    S1_INVITE_01,
    S1_REST_01,
)
from fakes import FakeEvents
from services.tts import Stage1Voice, detect_provider


class FakeService:
    provider = "fake"

    def __init__(self):
        self.spoken = []
        self.played = []
        self.stops = []
        self.prefetched = []
        self.closed = False
        self.is_speaking = False
        self.is_busy = False

    def speak(self, text, force=False):
        self.spoken.append((text, force))

    def play_file(self, path):
        self.played.append(str(path))

    def stop(self):
        self.stops.append(True)
        self.is_busy = False

    def prefetch(self, texts):
        self.prefetched.extend(texts)

    def close(self):
        self.closed = True


class Stage1VoiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.events = FakeEvents()
        self.service = FakeService()
        self.voice = Stage1Voice(
            {"assets_dir": self.tmp.name, "enabled": True, "mode": "auto"},
            events=self.events, service=self.service)

    def tearDown(self):
        self.voice.close()
        self.tmp.cleanup()

    def test_asset_takes_priority_over_tts(self):
        asset = Path(self.tmp.name) / "S1_HELLO_01.mp3"
        asset.write_bytes(b"fake-audio")
        self.assertTrue(self.voice.speak_prompt(PROMPTS[S1_HELLO_01]))
        self.assertEqual(self.service.played, [str(asset)])
        self.assertEqual(self.service.spoken, [])
        row = self.events.by_type("voice_request")[-1]
        self.assertEqual(row["prompt_id"], S1_HELLO_01)
        self.assertEqual(row["source"], "asset")

    def test_speaks_text_when_no_asset(self):
        self.assertTrue(self.voice.speak_prompt(PROMPTS[S1_INVITE_01]))
        self.assertEqual(self.service.spoken,
                         [(PROMPTS[S1_INVITE_01].voice_text, False)])
        row = self.events.by_type("voice_request")[-1]
        self.assertEqual(row["source"], "fake")
        self.assertNotIn("text", row)

    def test_rest_and_end_do_not_start_new_voice(self):
        self.assertFalse(self.voice.speak_prompt(PROMPTS[S1_REST_01]))
        self.assertFalse(self.voice.speak_prompt(PROMPTS[S1_END_01]))
        self.assertEqual(self.service.spoken, [])
        self.assertEqual(self.service.played, [])
        suppressed = [row["prompt_id"] for row in self.events.by_type("voice_suppressed")]
        self.assertEqual(suppressed, [S1_REST_01, S1_END_01])

    def test_force_replays_even_with_duplicate_suppression(self):
        self.assertTrue(self.voice.speak_prompt(PROMPTS[S1_HELLO_01], force=True))
        self.assertEqual(self.service.spoken,
                         [(PROMPTS[S1_HELLO_01].voice_text, True)])

    def test_mute_stops_and_suppresses(self):
        self.voice.set_muted(True)
        self.assertTrue(self.voice.muted)
        self.assertTrue(self.service.stops)
        self.assertFalse(self.voice.speak_prompt(PROMPTS[S1_HELLO_01]))
        self.assertEqual(self.service.spoken, [])
        self.assertTrue(self.events.by_type("voice_muted"))
        self.voice.set_muted(False)
        self.assertTrue(self.voice.speak_prompt(PROMPTS[S1_HELLO_01]))

    def test_prefetch_is_unique_and_skips_priority_lines(self):
        self.voice.prefetch(list(PROMPTS.values()))
        texts = self.service.prefetched
        self.assertEqual(len(texts), len(set(texts)))
        self.assertIn(PROMPTS[S1_HELLO_01].voice_text, texts)
        self.assertNotIn(PROMPTS[S1_REST_01].voice_text, texts)
        self.assertNotIn(PROMPTS[S1_END_01].voice_text, texts)
        self.assertNotIn("", texts)

    def test_busy_and_close_delegate(self):
        self.service.is_busy = True
        self.service.is_speaking = True
        self.assertTrue(self.voice.is_busy)
        self.assertTrue(self.voice.is_speaking)
        self.voice.close()
        self.assertTrue(self.service.closed)

    def test_silent_mode_has_no_backend(self):
        silent = Stage1Voice({"enabled": True, "mode": "silent",
                              "assets_dir": self.tmp.name}, events=self.events)
        try:
            self.assertEqual(silent.provider, "silent")
            self.assertIsNone(silent._service)
            self.assertFalse(silent.speak_prompt(PROMPTS[S1_HELLO_01]))
            self.assertTrue(self.events.by_type("voice_silent"))
        finally:
            silent.close()

    def test_provider_detection(self):
        self.assertEqual(detect_provider({"enabled": False}), "off")
        self.assertEqual(detect_provider({"enabled": True, "mode": "silent"}), "silent")
        provider = detect_provider({"enabled": True, "mode": "auto"})
        self.assertIn(provider, ("silent", "system"))


if __name__ == "__main__":
    unittest.main()

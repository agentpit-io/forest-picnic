from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.events import StageEventLog, has_forbidden_field
from core.session import Session, load_progress, new_session_id, now_iso


class EventLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "events.jsonl"
        self.log = StageEventLog(self.path, session_id="sess-1", stage_id="S1")

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self):
        return [json.loads(line) for line in
                self.path.read_text(encoding="utf-8").splitlines() if line]

    def test_schema_has_event_type_session_and_stage(self):
        self.log.log("choice_selected", choice_id="hello",
                     input_channel="touch", prompt_id="S1_HELLO_01",
                     result="accepted")
        row = self._rows()[0]
        self.assertEqual(row["event_type"], "choice_selected")
        self.assertEqual(row["event"], "choice_selected")
        self.assertEqual(row["session_id"], "sess-1")
        self.assertEqual(row["stage_id"], "S1")
        self.assertEqual(row["choice_id"], "hello")
        self.assertIn("ts", row)

    def test_forbidden_media_fields_are_dropped(self):
        self.log.log("asr_result", intent="hello", audio=b"raw", frame="jpeg",
                     text="你好")
        row = self._rows()[0]
        self.assertNotIn("audio", row)
        self.assertNotIn("frame", row)
        self.assertEqual(self.log.privacy_blocked, 2)
        self.assertIsNone(has_forbidden_field(self._rows()))

    def test_tail_and_clear(self):
        for index in range(5):
            self.log.log("prompt_shown", prompt_id=f"P{index}")
        self.assertEqual(self.log.count(), 5)
        self.assertEqual(len(self.log.tail(2)), 2)
        self.assertEqual(self.log.tail(2)[-1]["prompt_id"], "P4")
        self.assertEqual(self.log.clear(), 5)
        self.assertEqual(self.log.count(), 0)

    def test_as_text_is_json_lines(self):
        self.log.log("prompt_shown", prompt_id="P1")
        text = self.log.as_text(10)
        self.assertIn('"prompt_id": "P1"', text)


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "progress.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_session_id_and_timezone(self):
        self.assertTrue(new_session_id().startswith("local-"))
        self.assertIn("+08:00", now_iso())

    def test_save_and_load_progress(self):
        session = Session.new("local-test")
        session.record_choice("hello", "touch", "S1_HELLO_01")
        session.record_prompt()
        session.record_hint()
        session.finish("stop", "S1")
        session.save(self.path)
        data = load_progress(self.path)
        self.assertEqual(data["session_id"], "local-test")
        self.assertEqual(data["ended_reason"], "stop")
        self.assertEqual(data["last_stage"], "S1")
        self.assertEqual(len(data["choices"]), 1)
        self.assertEqual(data["choices"][0]["choice_id"], "hello")
        self.assertEqual(data["prompt_count"], 1)
        self.assertEqual(data["hint_count"], 1)
        self.assertNotIn("audio", json.dumps(data))

    def test_load_missing_returns_none(self):
        self.assertIsNone(load_progress(Path(self.tmp.name) / "nope.json"))


if __name__ == "__main__":
    unittest.main()

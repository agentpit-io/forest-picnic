from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import load_config
from core.events import has_forbidden_field

sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from acceptance_stage1 import run_once  # noqa: E402


class AcceptanceStage1Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_one_headless_round_passes_all_checks(self):
        result = run_once(self.app, load_config(None), 1, "test", save_docs=False)
        failed = [check for check in result["checks"] if not check["ok"]]
        self.assertFalse(failed, failed)
        self.assertGreaterEqual(len(result["checks"]), 20)
        self.assertTrue(Path(result["events"]).exists())

        rows = []
        for line in Path(result["events"]).read_text(encoding="utf-8").splitlines():
            if line:
                rows.append(json.loads(line))
        self.assertIsNone(has_forbidden_field(rows))
        hand_ids = {row.get("hand_action_id") for row in rows
                    if row.get("event_type") == "hand_action"
                    and row.get("hand_action_id")}
        self.assertTrue(hand_ids.issubset({"H01", "H08", "H09"}), hand_ids)


if __name__ == "__main__":
    unittest.main()

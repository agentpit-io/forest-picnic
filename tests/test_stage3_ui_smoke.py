from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from stage_ui_fixture import run_smoke


class Stage3UISmokeTest(unittest.TestCase):
    def test_stage3_window_starts_with_map_and_cards(self):
        run_smoke(self, 3, "S3_START_01", "一起找一找",
                  ("found", "hint", "change"), "stage3_smoke.png")


if __name__ == "__main__":
    unittest.main()

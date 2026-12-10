from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from stage_ui_fixture import run_smoke


class Stage4UISmokeTest(unittest.TestCase):
    def test_stage4_window_starts_with_turn_cards(self):
        run_smoke(self, 4, "S4_START_01", "我们一起布置",
                  ("me", "you", "together", "skip"), "stage4_smoke.png")


if __name__ == "__main__":
    unittest.main()

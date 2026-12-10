from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from stage_ui_fixture import run_smoke


class Stage5UISmokeTest(unittest.TestCase):
    def test_stage5_window_shows_six_mood_cards(self):
        run_smoke(self, 5, "S5_START_01", "现在，你想怎样？",
                  ("m_continue", "m_rest", "m_help", "m_change",
                   "m_no", "m_unknown"), "stage5_smoke.png")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from stage_ui_fixture import run_smoke


class Stage6UISmokeTest(unittest.TestCase):
    def test_stage6_window_starts_with_full_picnic(self):
        run_smoke(self, 6, "S6_START_01", "下一次，我们在哪里一起玩？",
                  ("continue",), "stage6_smoke.png")


if __name__ == "__main__":
    unittest.main()

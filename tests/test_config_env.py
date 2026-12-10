"""项目 .env 加载：补充缺失变量，不覆盖已有环境变量。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT  # noqa: F401
from core.config import load_env_file

_PREFIX = "FOREST_PICNIC_TEST_"


class EnvFileTests(unittest.TestCase):
    def tearDown(self):
        for key in list(os.environ):
            if key.startswith(_PREFIX):
                os.environ.pop(key, None)

    def test_loads_missing_and_keeps_existing(self):
        os.environ[_PREFIX + "EXISTING"] = "keep-me"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(
                "# comment\n"
                f"{_PREFIX}EXISTING=overwrite\n"
                f"export {_PREFIX}NEW=\"hello world\"\n"
                f"{_PREFIX}COMMENTED=value  # 注释\n"
                "\n"
                "NOT_A_PAIR\n",
                encoding="utf-8",
            )
            loaded = load_env_file(path)
        self.assertEqual(os.environ[_PREFIX + "EXISTING"], "keep-me")
        self.assertEqual(os.environ[_PREFIX + "NEW"], "hello world")
        self.assertEqual(os.environ[_PREFIX + "COMMENTED"], "value")
        self.assertEqual(loaded, 2)

    def test_missing_file_is_silent(self):
        self.assertEqual(load_env_file("/nonexistent/forest-picnic/.env"), 0)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def oneapi_key() -> str:
    """测试用：只从环境变量读取密钥，不读取任何本机配置，也不打印。"""
    return os.environ.get("ONEAPI_API_KEY", "")

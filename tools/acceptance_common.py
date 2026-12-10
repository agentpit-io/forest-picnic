"""阶段三~六与六阶段连续验收的共用工具（无头、假桥接、假视觉）。

- 全程 QT_QPA_PLATFORM=offscreen；
- 手部只用本地 FakeHandBridge，不连真实机械手；
- 视觉用注入的 FakeVision / FakeVisionActions，不访问网络/摄像头；
- 截图写到 logs/，事件明细复制到 logs/acceptance_*。
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from core.config import DEFAULTS, _deep_merge  # noqa: E402
from core.events import has_forbidden_field  # noqa: E402
from core.prompts import FORBIDDEN_DISPLAY_WORDS  # noqa: E402
from services.vision_actions import VisionActionResult  # noqa: E402


class Checks:
    def __init__(self):
        self.items = []

    def add(self, name, ok, detail=""):
        self.items.append({"name": name, "ok": bool(ok),
                           "detail": str(detail) if detail else ""})
        return bool(ok)

    @property
    def ok(self):
        return all(item["ok"] for item in self.items)

    def report(self, title: str):
        print(f"\n=== {title} ===")
        for item in self.items:
            mark = "✅" if item["ok"] else "❌"
            detail = f"（{item['detail']}）" if item["detail"] else ""
            print(f"{mark} {item['name']}{detail}")
        passed = sum(1 for item in self.items if item["ok"])
        print(f"结果：{passed}/{len(self.items)} 通过 · "
              f"{'PASS' if self.ok else 'FAIL'}")
        return self.ok

    def as_dict(self):
        return {"ok": self.ok, "checks": self.items}


class FakeVision:
    """阶段二物品识别：按顺序返回固定标签，不写死主路径。"""

    available = True

    def __init__(self, labels=("小汽车", "积木")):
        self._labels = list(labels)

    def scan_once(self):
        if not self._labels:
            return None
        from services.vision_stage2 import VisionResult
        return VisionResult(self._labels.pop(0), 0.92, "high")

    def close(self):
        self.available = False


class FakeVisionActions:
    """阶段三/四动作识别：重复返回最后一个结果，方便去抖验收。"""

    available = True

    def __init__(self, results=()):
        self._results = list(results)
        self.last = None
        self.calls = 0

    def detect_once(self):
        self.calls += 1
        if self._results:
            self.last = self._results.pop(0)
        return self.last

    def close(self):
        self.available = False


def base_config(config_path=None, **overrides) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if config_path and Path(config_path).exists():
        from core.config import load_config
        cfg = load_config(config_path)
    cfg = _deep_merge(cfg, overrides)
    cfg.setdefault("voice", {}).update({"enabled": True, "mode": "silent"})
    cfg.setdefault("voice_input", {})["enabled"] = False
    cfg.setdefault("camera", {})["enabled"] = False
    cfg.setdefault("ui", {})["reduce_motion"] = True
    cfg.setdefault("logging", {})["echo"] = False
    return cfg


def wait_for(app: QApplication, predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    app.processEvents()
    return bool(predicate())


def visible_cards(window):
    return [choice_id for choice_id, card in window.choice_panel._cards.items()
            if not card.isHidden()]


def click_card(window, choice_id):
    card = window.choice_panel._cards.get(choice_id)
    if card is None or card.isHidden():
        return False
    card.click()
    return True


def ui_texts(window):
    texts = [label.text() for label in window.findChildren(QLabel)]
    texts += [button.text() for button in window.findChildren(QPushButton)]
    return [text for text in texts if text]


def no_forbidden_text(window):
    bad = [text for text in ui_texts(window)
           for word in FORBIDDEN_DISPLAY_WORDS if word in text]
    return bad


def take_screenshot(window, target: Path) -> str:
    QTest.qWait(120)
    window.repaint()
    QTest.qWait(40)
    target.parent.mkdir(parents=True, exist_ok=True)
    window.screenshot(str(target))
    return str(target)


def rows(ctx, event_type=None, limit=5000):
    data = ctx.events.tail(limit)
    if event_type:
        data = [row for row in data if row.get("event_type") == event_type]
    return data


def write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def copy_events(cfg: dict, stamp: str, name: str) -> str:
    src = Path(cfg.get("logging", {}).get("path", ""))
    dst = ROOT / "logs" / f"acceptance_{name}_{stamp}.events.jsonl"
    if src.exists():
        shutil.copyfile(src, dst)
        return str(dst)
    return ""


def audit_common(checks: Checks, ctx, hand_ids_allowed, bridge=None):
    all_rows = rows(ctx)
    checks.add("日志无原始音视频/人脸/情绪字段",
                has_forbidden_field(all_rows) is None,
                str(has_forbidden_field(all_rows)))
    hand_ids = {row.get("hand_action_id") for row in all_rows
                if row.get("hand_action_id")}
    checks.add("机械手只出现白名单动作",
               hand_ids.issubset(set(hand_ids_allowed)),
               str(sorted(hand_ids)))
    bad_text = no_forbidden_text(ctx.window)
    checks.add("界面无失败/错误/倒计时文案", not bad_text, str(bad_text[:3]))
    if bridge is not None:
        names = {data.get("name") for data in bridge.actions()}
        checks.add("假桥接收到 stop（H08 安全归位）", bridge.saw_stop())
        checks.add("假桥接动作均为白名单", names.issubset({
            "open_palm", "rest", "ok_sign", "high_five", "fist_bump",
            "point_left", "point_center", "point_right", "celebrate",
            "thumbs_up", "comfort_touch", "wave", "retract",
        }), str(sorted(names)))

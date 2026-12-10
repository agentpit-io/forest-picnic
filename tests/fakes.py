"""测试替身：让阶段一控制器/界面可以在无硬件、无网络下完整跑。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from services.asr import ASRDecision, ASRResult, classify

_TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

from fake_hand_bridge import FakeHandBridge  # noqa: E402,F401


class FakeHandRuntime:
    """手部采样运行时替身：enabled + 阶段记录 + 可注入帧。"""

    enabled = True

    def __init__(self, config=None, frames=None, available=True):
        self.config = config or {}
        self.frames = list(frames or [])
        self.available = available
        self.stages = []
        self.judge = self

    def set_stage(self, stage_id, active):
        self.stages.append((stage_id, active))

    def take_frame(self, max_age_ms=300):
        return self.frames.pop(0) if self.frames else None

    def reset(self, keep_baseline=True):
        pass

    def close(self):
        self.available = False


class FakeScheduler:
    def __init__(self):
        self.timers = {}

    def after(self, key, ms, callback):
        self.timers[key] = (int(ms), callback)

    def cancel(self, key):
        self.timers.pop(key, None)

    def cancel_all(self):
        self.timers.clear()

    def fire(self, key):
        item = self.timers.pop(key)
        item[1]()

    def has(self, key) -> bool:
        return key in self.timers

    def delay(self, key):
        return self.timers[key][0]


class FakeUI:
    def __init__(self, order=None):
        self.views = []
        self.listening = []
        self.hand_cues = []
        self.highlights = []
        self.muted = []
        self.flashed = 0
        self.highlight_cleared = 0
        self.order = order if order is not None else []

    def render(self, view):
        self.views.append(view)
        self.order.append(("ui", view.prompt_id))

    def set_listening(self, text):
        self.listening.append(text)

    def show_hand_cue(self, text):
        self.hand_cues.append(text)

    def clear_hand_cue(self):
        self.hand_cues.append("")

    def flash_subtitle(self):
        self.flashed += 1

    def set_muted(self, muted):
        self.muted.append(bool(muted))

    def highlight_choice(self, choice_id):
        self.highlights.append(choice_id)

    def clear_highlight(self):
        self.highlight_cleared += 1

    @property
    def last_view(self):
        return self.views[-1] if self.views else None

    def view_for(self, prompt_id):
        for view in reversed(self.views):
            if view.prompt_id == prompt_id:
                return view
        return None


class FakeVoice:
    def __init__(self, order=None, provider="fake", muted=False):
        self.provider = provider
        self.muted = bool(muted)
        self.busy = False
        self.spoken = []
        self.suppressed = []
        self.stops = []
        self.prefetched = []
        self.order = order if order is not None else []

    @property
    def is_speaking(self):
        return self.busy

    @property
    def is_busy(self):
        return self.busy

    def speak_prompt(self, prompt, force=False):
        if not getattr(prompt, "voice_on_enter", True) and not force:
            self.suppressed.append(prompt.prompt_id)
            self.order.append(("voice_suppressed", prompt.prompt_id))
            return False
        self.spoken.append((prompt.prompt_id, force))
        self.order.append(("voice", prompt.prompt_id))
        return True

    def stop(self, reason=""):
        self.stops.append(reason)
        self.busy = False

    def prefetch(self, prompts):
        self.prefetched.extend(p.prompt_id for p in prompts)

    def set_muted(self, muted):
        self.muted = bool(muted)
        if muted:
            self.stop("mute")

    def close(self):
        pass


class FakeHand:
    def __init__(self, order=None, enabled=True, available=True, accepts=True,
                 supports_touch=False):
        self.enabled = enabled
        self.available = available
        self.accepts = accepts
        self.supports_touch = supports_touch
        self.calls = []
        self.closed = False
        self.order = order if order is not None else []

    def perform(self, action_id, prompt_id=None, reason=None):
        self.calls.append((action_id, prompt_id, reason))
        self.order.append(("hand", action_id, prompt_id))
        return bool(self.accepts and self.enabled)

    def safe_rest(self, prompt_id=None, reason=None):
        self.calls.append(("H08", prompt_id, reason))
        self.order.append(("hand", "H08", prompt_id))
        return True

    def close(self):
        self.closed = True

    def actions(self):
        return [call[0] for call in self.calls]


class FakeASR:
    def __init__(self, available=True, events=None, vocabulary=None,
                 high_priority=None):
        self.available = available
        self.enabled = True
        self.high = 0.80
        self.medium = 0.50
        self.started = 0
        self.stopped = 0
        self.result = None
        self.events = events
        self.logs = []
        # 阶段二测试注入 stage2 词表；默认保持阶段一行为。
        self.vocabulary = vocabulary
        self.high_priority = tuple(high_priority or ())

    def start_recording(self):
        self.started += 1
        return True

    def stop_recording(self):
        self.stopped += 1
        return b"x" * 4000

    def recognize_pcm(self, pcm):
        return self.result

    def decide(self, result):
        if result is None:
            decision = ASRDecision(None, "low", 0.0, "", self.high_priority)
        else:
            decision = classify(result.text, result.confidence, self.high, self.medium,
                                vocabulary=self.vocabulary,
                                high_priority=self.high_priority)
        if self.events is not None:
            self.events.log("asr_result", intent=decision.intent or "",
                            bucket=decision.bucket,
                            confidence=round(decision.confidence, 2),
                            matched_word=decision.matched_word)
        return decision


class FakeIAT:
    configured = True

    def __init__(self, text="你好", confidence=0.95, error=None):
        self.text = text
        self.confidence = confidence
        self.error = error

    def recognize_ex(self, pcm):
        if self.error:
            raise self.error
        return self.text, self.confidence


class FakeRecorder:
    def __init__(self, available=True, pcm=b"x" * 4000):
        self.available = available
        self.pcm = pcm
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1
        return self.available

    def stop(self):
        self.stopped += 1
        return self.pcm


class FakeEvents:
    def __init__(self):
        self.session_id = "test-session"
        self.stage_id = "S1"
        self.rows = []

    def log(self, event_type, **fields):
        row = {"event_type": event_type, "session_id": self.session_id,
               "stage_id": self.stage_id}
        row.update(fields)
        self.rows.append(row)

    def clear(self):
        count = len(self.rows)
        self.rows.clear()
        return count

    def as_text(self, limit=300):
        return "\n".join(json.dumps(row, ensure_ascii=False)
                         for row in self.rows[-limit:])

    def by_type(self, event_type):
        return [row for row in self.rows if row.get("event_type") == event_type]


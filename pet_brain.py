"""宠物语言层：用 OneAPI Gemini 3.8 生成简短、可预测、低刺激的台词。

设计原则：
- 状态机决定“说什么类型的话”，模型只负责把这句话说得温和一点；
- 每次会话只生成一次，之后固定复用，保证可预测；
- 模型失败/超时/输出不合规 → 立刻回退到固定模板；
- 不提问、不要求孩子说话/看镜头/完成动作、不制造内疚、不做诊断。
"""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Optional

from model_client import ModelClient, ModelError

INTENTS = ("invite", "hello", "look", "grasp", "rest", "hint")

TEMPLATES: Dict[str, str] = {
    "invite": "你好呀",
    "hello": "谢谢你",
    "look": "看我的手",
    "grasp": "让我看看",
    "rest": "休息一下",
    "hint": "点一下试试",
}

# 语音版：屏幕上的字要短，嘴里说的话可以完整一点，
# 用孩子能听懂的口语把「怎么玩」讲清楚。
SPEECH_LINES: Dict[str, str] = {
    "invite": "你好呀，我是小宠物",
    "hint": "点一下屏幕上的按钮，我们就能一起玩啦",
    "hello": "你好呀，我们一起握握手",
    "look": "看，我的手会动哦",
    "grasp": "让我看看你手里拿着什么",
    "rest": "好的，我们休息一下，想玩再叫我",
}

SYSTEM_PROMPT = (
    "你是一只温和的宠物伙伴，面对 3-6 岁儿童。"
    "只输出一句不超过 6 个汉字的话。"
    "不提问，不要求孩子说话、看镜头或完成动作。"
    "不使用失败、奖励、惩罚、诊断、治疗、康复、评估、分数等词。"
    "不制造内疚，不催促，不连续追问。语气平静、具体、可预测。"
)

INTENT_PROMPTS = {
    "invite": "宠物第一次出现，邀请孩子一起玩。说一句欢迎的话。",
    "hello": "孩子刚刚点了「你好」。宠物回应孩子的招呼。",
    "look": "孩子刚刚点了「看看」。宠物展示自己的手张开了。",
    "grasp": "宠物请孩子把手里的玩具给它看看。说一句邀请观察的话。",
    "rest": "孩子选择了「休息」。宠物温和地同意休息。",
    "hint": "孩子还没有动作。用一句话告诉孩子：可以点按钮，也可以直接说话。",
}

FORBIDDEN_WORDS = (
    "诊断", "治疗", "治愈", "康复", "评估", "分数", "奖励", "惩罚",
    "失败", "必须", "应该", "你真棒", "加油", "不许", "乖",
)

MAX_CHARS = 6  # 界面文案上限；超限直接回退模板，不做硬截断


def sanitize_line(text: str) -> Optional[str]:
    line = (text or "").strip().strip('"“”').replace("\n", "").replace("\r", "")
    line = line.split("。")[0].strip()
    if not line or len(line) > MAX_CHARS:
        return None
    if "？" in line or "?" in line:
        return None
    if any(word in line for word in FORBIDDEN_WORDS):
        return None
    return line


class PetBrain:
    def __init__(self, client: ModelClient, logger=None):
        self.client = client
        self.logger = logger
        self._lines: Dict[str, str] = {}
        self._sources: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    # ---------- 预热 ----------
    def warmup(self) -> None:
        """后台生成 4 句台词；UI 不等待。失败自动用模板。"""
        if not self.client.available:
            self._fill_templates("no_key")
            return
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._warmup_worker, name="pet-brain", daemon=True)
        self._thread.start()

    def _warmup_worker(self) -> None:
        # 4 条台词并行生成，避免串行请求把启动拖到十几秒
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="pet-line") as pool:
            futures = {pool.submit(self._generate, intent): intent for intent in INTENTS}
            for future in as_completed(futures):
                intent = futures[future]
                try:
                    line = future.result()
                    if line:
                        with self._lock:
                            self._lines[intent] = line
                            self._sources[intent] = "model"
                    else:
                        self._fallback(intent, "invalid_output")
                except ModelError as exc:
                    self._fallback(intent, f"model_error:{exc}")
                except Exception as exc:  # 不让语言层拖垮游戏
                    self._fallback(intent, f"unexpected:{type(exc).__name__}")
        self._log("brain_ready", sources=dict(self._sources), lines=dict(self._lines))

    def _generate(self, intent: str) -> Optional[str]:
        prompt = INTENT_PROMPTS[intent] + ' 只输出 JSON：{"line":"不超过6个汉字的一句话"}'
        raw = self.client.chat(prompt, system=SYSTEM_PROMPT, max_tokens=96, temperature=0.5)
        return self._parse_line(raw)

    @staticmethod
    def _parse_line(raw: str) -> Optional[str]:
        text = (raw or "").strip()
        # 允许模型返回 ```json ... ``` 或带解释
        match = re.search(r"\{.*?\}", text, re.S)
        if match:
            try:
                data = json.loads(match.group(0))
                return sanitize_line(str(data.get("line", "")))
            except json.JSONDecodeError:
                pass
        return sanitize_line(text)

    # ---------- 对外 ----------
    def line(self, intent: str) -> str:
        with self._lock:
            if intent in self._lines:
                return self._lines[intent]
        return TEMPLATES.get(intent, "")

    def source(self, intent: str) -> str:
        with self._lock:
            return self._sources.get(intent, "template")

    def speech_line(self, intent: str) -> str:
        """读出来的那句话：比屏幕文案更完整、更像人说话。"""
        return SPEECH_LINES.get(intent) or self.line(intent)

    def grasp_line(self, label: str) -> str:
        """看到孩子手里的物品后，生成一句描述性回应。"""
        if not label or label == "无":
            return "没看到东西"
        if label == "不确定":
            return "没看清"
        if label == "其他":
            return "手里有东西"
        if self.client.available:
            prompt = (
                f"孩子手里拿着「{label}」。用一句不超过 6 个汉字的话回应，"
                "只描述你看到的，不提问、不评价。"
                '只输出 JSON：{"line":"一句话"}'
            )
            try:
                line = self._parse_line(self.client.chat(prompt, system=SYSTEM_PROMPT, max_tokens=64, temperature=0.4))
                if line:
                    return line
            except ModelError:
                pass
        template = f"拿着{label}"
        return template if len(template) <= MAX_CHARS else "手里有东西"

    @property
    def ready(self) -> bool:
        with self._lock:
            return all(intent in self._lines for intent in INTENTS)

    def _fallback(self, intent: str, reason: str) -> None:
        with self._lock:
            self._lines[intent] = TEMPLATES[intent]
            self._sources[intent] = "template"
        self._log("brain_fallback", intent=intent, reason=reason)

    def _fill_templates(self, reason: str) -> None:
        with self._lock:
            for intent in INTENTS:
                self._lines[intent] = TEMPLATES[intent]
                self._sources[intent] = "template"
        self._log("brain_templates", reason=reason)

    def _log(self, event: str, **fields) -> None:
        if self.logger is not None:
            self.logger.log(event, **fields)

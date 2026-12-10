from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from fakes import FakeEvents, FakeIAT, FakeRecorder
from listener import average_confidence
from services.asr import (
    BLOCK,
    Stage1ASR,
    VOCABULARY,
    classify,
)


class ClassifyTest(unittest.TestCase):
    def test_every_vocabulary_word_maps_to_an_intent(self):
        for word, intent in VOCABULARY.items():
            decision = classify(word, 0.95)
            self.assertEqual(decision.intent, intent, word)
            self.assertEqual(decision.bucket, "high", word)

    def test_confidence_buckets(self):
        self.assertEqual(classify("你好", 0.95).bucket, "high")
        self.assertEqual(classify("你好", 0.65).bucket, "medium")
        self.assertEqual(classify("你好", 0.30).bucket, "low")

    def test_unmatched_and_empty(self):
        self.assertEqual(classify("今天天气不错", 0.99).bucket, "unmatched")
        self.assertIsNone(classify("今天天气不错", 0.99).intent)
        self.assertEqual(classify("", 0.99).bucket, "low")
        self.assertIsNone(classify("   ", 0.99).intent)

    def test_stop_and_rest_priority(self):
        self.assertEqual(classify("停止击掌", 0.95).intent, "stop")
        self.assertEqual(classify("你好休息", 0.95).intent, "rest")
        self.assertEqual(classify("不要", 0.95).intent, "rest")
        self.assertTrue(classify("休息", 0.65).is_high_priority)

    def test_word_variants(self):
        self.assertEqual(classify("击掌", 0.95).intent, "highfive")
        self.assertEqual(classify("拍手", 0.95).intent, "highfive")
        self.assertEqual(classify("再来一次", 0.95).intent, "repeat")
        self.assertEqual(classify("帮我", 0.95).intent, "help")
        self.assertEqual(classify("停", 0.95).intent, "stop")

    def test_punctuation_is_ignored(self):
        self.assertEqual(classify("你好！", 0.95).intent, "hello")
        self.assertEqual(classify("休息。", 0.95).intent, "rest")


class Stage1ASRTest(unittest.TestCase):
    def _asr(self, text="你好", confidence=0.95, recorder=None, iat=None):
        events = FakeEvents()
        recorder = recorder or FakeRecorder()
        iat = iat or FakeIAT(text=text, confidence=confidence)
        return Stage1ASR({"enabled": True}, events=events,
                         iat=iat, recorder=recorder), events, recorder, iat

    def test_record_then_recognize(self):
        asr, events, recorder, _ = self._asr()
        self.assertTrue(asr.available)
        self.assertTrue(asr.start_recording())
        self.assertEqual(recorder.started, 1)
        pcm = asr.stop_recording()
        self.assertEqual(len(pcm), 4000)
        result = asr.recognize_pcm(pcm)
        self.assertEqual(result.text, "你好")
        self.assertGreater(result.confidence, 0.9)
        decision = asr.decide(result)
        self.assertEqual(decision.intent, "hello")
        self.assertEqual(decision.bucket, "high")
        rows = events.by_type("asr_result")
        self.assertTrue(rows)
        self.assertNotIn("text", rows[-1], "日志不记录原始识别文本")

    def test_no_credentials_disables_but_does_not_raise(self):
        class Unconfigured(FakeIAT):
            configured = False

        asr, events, _, _ = self._asr(iat=Unconfigured())
        self.assertFalse(asr.available)
        self.assertFalse(asr.start_recording())
        self.assertTrue(any(row.get("reason") == "no_credentials"
                            for row in events.by_type("asr_unavailable")))

    def test_no_microphone_disables_but_does_not_raise(self):
        asr, events, _, _ = self._asr(recorder=FakeRecorder(available=False))
        self.assertFalse(asr.available)
        self.assertFalse(asr.start_recording())
        self.assertTrue(any(row.get("reason") == "no_microphone"
                            for row in events.by_type("asr_unavailable")))

    def test_short_recording_is_not_an_error(self):
        asr, events, _, _ = self._asr()
        self.assertIsNone(asr.recognize_pcm(b"x" * (BLOCK // 2)))
        self.assertTrue(events.by_type("asr_no_speech"))

    def test_recognizer_exception_is_silent(self):
        asr, events, _, _ = self._asr(iat=FakeIAT(error=RuntimeError("net")))
        self.assertIsNone(asr.recognize_pcm(b"x" * 4000))
        self.assertTrue(events.by_type("asr_failed"))

    def test_medium_rest_is_high_priority(self):
        asr, _, _, _ = self._asr(text="休息", confidence=0.95)
        decision = asr.decide(asr.recognize_pcm(b"x" * 4000))
        self.assertEqual(decision.intent, "rest")
        self.assertEqual(decision.bucket, "high")

        asr2, _, _, _ = self._asr(text="休息", confidence=0.65)
        decision2 = asr2.decide(asr2.recognize_pcm(b"x" * 4000))
        self.assertEqual(decision2.bucket, "medium")
        self.assertTrue(decision2.is_high_priority)


class XfyunConfidenceTest(unittest.TestCase):
    """讯飞 PTT 模式下 sc 经常为 0：0 要按「不可用」处理，不能压成零置信度。"""

    def test_all_zero_scores_fall_back(self):
        self.assertAlmostEqual(average_confidence([0.0, 0.0, 0.0]), 0.9)

    def test_missing_scores_fall_back(self):
        self.assertAlmostEqual(average_confidence([]), 0.9)

    def test_positive_scores_are_averaged(self):
        self.assertAlmostEqual(average_confidence([0.5, 0.7, 0.0]), 0.6)

    def test_zero_score_no_longer_blocks_voice_choice(self):
        from services.asr import ASRResult

        decision = Stage1ASR({}).decide(ASRResult("你好。", 0.0))
        self.assertEqual(decision.bucket, "low")
        # 修复后的真实链路：讯飞只回 sc=0 时，XfyunIAT 会把置信度回落为 0.9。
        fixed = Stage1ASR({}).decide(ASRResult("你好。", average_confidence([0.0])))
        self.assertEqual(fixed.intent, "hello")
        self.assertEqual(fixed.bucket, "high")


if __name__ == "__main__":
    unittest.main()

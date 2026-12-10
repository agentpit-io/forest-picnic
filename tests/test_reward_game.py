"""G01 纯逻辑：配置、回合、胜负话术、星星与事件字段。"""
from __future__ import annotations

import unittest

from helpers import ROOT  # noqa: F401
from fakes import FakeEvents
from core.reward_game import (
    END_LINE,
    PHASE_CAPTURE,
    PHASE_END,
    PHASE_READY,
    PHASE_RESULT,
    RESULT_LINES,
    UNKNOWN_LINE,
    RewardG01Config,
    RewardGame,
    judge_rps,
)
from services.rps_classifier import PAPER, ROCK, SCISSORS


def make_game(**overrides):
    raw = {"rounds": 3, "countdown_s": 0, "capture_window_s": 5,
           "difficulty": "standard", "seed": 7}
    raw.update(overrides)
    events = FakeEvents()
    return RewardGame(raw, events=events), events


class ConfigTest(unittest.TestCase):
    def test_difficulty_presets_only_change_rounds_and_hints(self):
        gentle = RewardG01Config.from_raw({"difficulty": "gentle"})
        easy = RewardG01Config.from_raw({"difficulty": "easy"})
        standard = RewardG01Config.from_raw({"difficulty": "standard"})
        self.assertEqual([gentle.rounds, easy.rounds, standard.rounds],
                         [1, 2, 3])
        self.assertEqual(gentle.countdown_s, 0)
        self.assertEqual(standard.countdown_s, 3)
        self.assertEqual(gentle.hint_level, "high")
        # 难度不改变奖励规则：每回合都发星星，结果话术一致。
        self.assertEqual(RESULT_LINES["win"], "你赢啦，好厉害！")

    def test_explicit_values_and_clamping(self):
        self.assertEqual(
            RewardG01Config.from_raw({"difficulty": "standard",
                                      "rounds": 2}).rounds, 2)
        self.assertEqual(RewardG01Config.from_raw({"rounds": 9}).rounds, 3)
        self.assertEqual(RewardG01Config.from_raw({"rounds": 0}).rounds, 1)
        self.assertEqual(
            RewardG01Config.from_raw({"countdown_s": -1}).countdown_s, 0)

    def test_robot_pool_filtered_and_default(self):
        cfg = RewardG01Config.from_raw(
            {"robot_gesture_pool": ["rock", "SCISSORS", "nope"]})
        self.assertEqual(cfg.robot_gesture_pool, (ROCK, SCISSORS))
        empty = RewardG01Config.from_raw({"robot_gesture_pool": []})
        self.assertEqual(empty.robot_gesture_pool, (ROCK, PAPER))
        default = RewardG01Config.from_raw({})
        self.assertEqual(default.robot_gesture_pool, (ROCK, PAPER))

    def test_missing_config_does_not_crash(self):
        cfg = RewardG01Config.from_raw(None)
        self.assertEqual(cfg.rounds, 3)
        self.assertFalse(cfg.enabled)
        self.assertTrue(cfg.rps.stability_frames >= 1)


class JudgeTest(unittest.TestCase):
    def test_all_combinations(self):
        beats = {ROCK: SCISSORS, SCISSORS: PAPER, PAPER: ROCK}
        for child in (ROCK, PAPER, SCISSORS):
            self.assertEqual(judge_rps(child, child), "tie")
            for robot in (ROCK, PAPER, SCISSORS):
                if child == robot:
                    continue
                expected = "win" if beats[child] == robot else "lose"
                self.assertEqual(judge_rps(child, robot), expected)

    def test_positive_result_lines(self):
        for line in RESULT_LINES.values():
            self.assertTrue(line)
            self.assertNotIn("错", line)
            self.assertNotIn("失败", line)
        self.assertIn("没看清", UNKNOWN_LINE)
        self.assertIn("谢谢你", END_LINE)


class GameFlowTest(unittest.TestCase):
    def test_round_advances_and_star_per_round(self):
        game, events = make_game(rounds=2)
        self.assertTrue(game.start())
        self.assertEqual(events.by_type("g01_start")[0]["rounds"], 2)
        self.assertTrue(game.begin_round())
        self.assertEqual(game.phase, PHASE_READY)
        self.assertEqual(events.by_type("g01_round_start")[0]["round"], 1)
        self.assertTrue(game.begin_capture())
        outcome = game.child_choice("ROCK", source="camera",
                                    confidence=0.93)
        self.assertIsNotNone(outcome)
        self.assertEqual(game.phase, PHASE_RESULT)
        self.assertEqual(game.star_count, 1)
        self.assertIn(outcome.robot, (ROCK, PAPER))
        self.assertEqual(outcome.result, judge_rps(ROCK, outcome.robot))
        self.assertEqual(outcome.line, RESULT_LINES[outcome.result])

        self.assertTrue(game.can_continue)
        self.assertTrue(game.next_round())
        self.assertEqual(game.round_no, 2)
        self.assertTrue(game.begin_capture())
        second = game.child_choice("SCISSORS", source="touch")
        self.assertIsNotNone(second)
        self.assertEqual(game.star_count, 2)
        self.assertFalse(game.can_continue)
        self.assertFalse(game.next_round())
        self.assertTrue(game.ended)
        self.assertEqual(game.phase, PHASE_END)
        self.assertEqual(events.by_type("g01_end")[0]["star_total"], 2)

    def test_statistics_and_event_fields(self):
        game, events = make_game(rounds=1)
        game.start(); game.begin_round(); game.begin_capture()
        game.child_choice(ROCK, source="camera", confidence=0.88)
        choice = events.by_type("g01_child_choice")[0]
        self.assertEqual(choice["source"], "camera")
        self.assertEqual(choice["gesture"], ROCK)
        self.assertTrue(choice["stable"])
        self.assertEqual(choice["confidence"], 0.88)
        result = events.by_type("g01_round_result")[0]
        self.assertEqual(result["star"], 1)
        self.assertEqual(result["star_total"], 1)
        self.assertEqual(result["child"], ROCK)

    def test_unknown_does_not_advance_or_pick_robot(self):
        game, events = make_game(rounds=2)
        game.start(); game.begin_round(); game.begin_capture()
        self.assertIsNone(game.child_choice("UNKNOWN", source="camera"))
        self.assertIsNone(game.child_choice(ROCK, source="camera",
                                            stable=False))
        self.assertEqual(game.phase, PHASE_CAPTURE)
        self.assertEqual(game.star_count, 0)
        self.assertEqual(len(game.outcomes), 0)
        self.assertEqual(events.by_type("g01_robot_choice"), [])
        unknown = events.by_type("g01_unknown")
        self.assertEqual(len(unknown), 2)
        self.assertIn("source", unknown[0])
        self.assertIn("reason", unknown[0])

    def test_early_finish_is_not_punished(self):
        game, events = make_game(rounds=3)
        game.start(); game.begin_round(); game.begin_capture()
        game.child_choice(PAPER, source="touch")
        self.assertTrue(game.finish("child_end"))
        self.assertTrue(game.ended)
        self.assertEqual(game.star_count, 1)
        end = events.by_type("g01_end")[0]
        self.assertEqual(end["reason"], "child_end")
        self.assertEqual(end["rounds_played"], 1)
        self.assertEqual(end["star_total"], 1)

    def test_one_round_difficulty(self):
        game, _ = make_game(difficulty="gentle", rounds=1)
        game.start(); game.begin_round(); game.begin_capture()
        game.child_choice(ROCK)
        self.assertFalse(game.can_continue)
        self.assertFalse(game.next_round())
        self.assertTrue(game.ended)

    def test_robot_choice_is_uniform_pool_member(self):
        game, events = make_game(rounds=3, seed=123)
        game.start()
        picks = [game.pick_robot() for _ in range(30)]
        self.assertTrue(set(picks) <= {ROCK, PAPER})
        self.assertIn(ROCK, picks)
        self.assertIn(PAPER, picks)

    def test_hand_events(self):
        game, events = make_game()
        game.start(); game.begin_round()
        game.log_hand_action(ROCK, "H08")
        game.log_hand_unavailable(SCISSORS, reason="no_scissors_action",
                                  action_id="H06")
        self.assertEqual(events.by_type("g01_hand_action")[0]["hand_action_id"],
                         "H08")
        row = events.by_type("g01_hand_unavailable")[0]
        self.assertEqual(row["gesture"], SCISSORS)
        self.assertEqual(row["reason"], "no_scissors_action")


if __name__ == "__main__":
    unittest.main()

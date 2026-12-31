#!/usr/bin/env python3
import unittest

from desk.stage_machine import StageError, replay, transition


class StageMachineTests(unittest.TestCase):
    def test_happy_path_to_paper_fill(self):
        stage = "proposed"
        for nxt in (
            "schema_validated",
            "checks_complete",
            "approval_card_ready",
            "paper_filled",
            "followup_recorded",
        ):
            stage = transition(stage, nxt)
        self.assertEqual(stage, "followup_recorded")

    def test_skip_ahead_is_rejected(self):
        with self.assertRaises(StageError):
            transition("proposed", "paper_filled")

    def test_out_of_order_is_rejected(self):
        with self.assertRaises(StageError):
            transition("checks_complete", "schema_validated")

    def test_unknown_stage_is_rejected(self):
        with self.assertRaises(StageError):
            transition("proposed", "live_order")

    def test_terminal_stage_cannot_move(self):
        with self.assertRaises(StageError):
            transition("followup_recorded", "paper_filled")

    def test_replay_requires_proposed_start(self):
        with self.assertRaises(StageError):
            replay(["schema_validated", "checks_complete"])

    def test_replay_rejects_skipped_history(self):
        with self.assertRaises(StageError):
            replay(["proposed", "approval_card_ready"])


if __name__ == "__main__":
    unittest.main()

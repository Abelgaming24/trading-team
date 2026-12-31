#!/usr/bin/env python3
import json
import tempfile
import unittest
from pathlib import Path

from desk.paper_pipeline import (
    append_fill,
    evaluate_and_journal,
    paper_fill,
    reconcile,
    recover_after_restart,
)
from tests.helpers_candidate import valid_trade_card
from trading_team.decision_journal import read_records


class IdempotencyRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.journal = root / "decision_journal.jsonl"
        self.missed = root / "missed_setups.jsonl"
        self.fills = root / "paper_fills.jsonl"
        self.card = valid_trade_card()

    def tearDown(self):
        self.tmp.cleanup()

    def _evaluate(self):
        return evaluate_and_journal(
            self.card,
            recent_paper_trades=[],
            loss_memory_rules=[],
            journal_path=self.journal,
            missed_path=self.missed,
            fills_path=self.fills,
        )

    def test_second_evaluation_replays_instead_of_rewriting(self):
        first = self._evaluate()
        second = self._evaluate()
        self.assertFalse(first["replayed"])
        self.assertTrue(second["replayed"])
        self.assertEqual(len(read_records(self.journal)), 1)

    def test_paper_fill_cannot_double_fire(self):
        self._evaluate()
        first = paper_fill(self.card, journal_path=self.journal, fills_path=self.fills)
        second = paper_fill(self.card, journal_path=self.journal, fills_path=self.fills)
        self.assertTrue(first["filled"])
        self.assertFalse(second["filled"])
        self.assertTrue(second["duplicate"])
        fills = self.fills.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(fills), 1)

    def test_live_mode_is_refused(self):
        self._evaluate()
        with self.assertRaises(ValueError):
            paper_fill(
                self.card,
                mode="live",
                journal_path=self.journal,
                fills_path=self.fills,
            )
        self.assertFalse(self.fills.exists())

    def test_blocked_candidate_cannot_fill(self):
        self.card["devils_advocate"]["blocks"] = True
        self._evaluate()
        with self.assertRaises(ValueError):
            paper_fill(self.card, journal_path=self.journal, fills_path=self.fills)

    def test_recover_fill_written_without_journal_event(self):
        self._evaluate()
        fill = {
            "fill_id": "paper-" + self.card["idempotency_key"],
            "idempotency_key": self.card["idempotency_key"],
            "candidate_id": self.card["candidate_id"],
            "decision_id": "dec-" + self.card["candidate_id"],
            "ts": "2026-12-31T14:06:00Z",
            "mode": "paper",
            "asset": "BTC",
            "venue": "coinbase_advanced",
            "direction": "long",
            "entry": 61.50,
            "size_pct": 5.0,
            "leverage": 1.0,
            "rules_version": self.card["rules_version"],
            "live_trading": False,
        }
        append_fill(self.fills, fill)
        state = reconcile(
            self.card["idempotency_key"],
            journal_path=self.journal,
            fills_path=self.fills,
        )
        self.assertEqual(state["action"], "repair_journal_from_fill")
        recovered = recover_after_restart(
            self.card, journal_path=self.journal, fills_path=self.fills
        )
        self.assertEqual(recovered["action"], "already_filled")
        again = paper_fill(self.card, journal_path=self.journal, fills_path=self.fills)
        self.assertFalse(again["filled"])
        self.assertEqual(len(self.fills.read_text(encoding="utf-8").strip().splitlines()), 1)

    def test_recover_journal_fill_without_ledger_row(self):
        self._evaluate()
        paper_fill(self.card, journal_path=self.journal, fills_path=self.fills)
        self.fills.unlink()
        state = reconcile(
            self.card["idempotency_key"],
            journal_path=self.journal,
            fills_path=self.fills,
        )
        self.assertEqual(state["action"], "repair_fill_from_journal")
        recovered = recover_after_restart(
            self.card, journal_path=self.journal, fills_path=self.fills
        )
        self.assertEqual(recovered["action"], "already_filled")
        again = paper_fill(self.card, journal_path=self.journal, fills_path=self.fills)
        self.assertTrue(again["duplicate"])
        rows = [json.loads(line) for line in self.fills.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()

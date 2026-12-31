#!/usr/bin/env python3
import json
import unittest
from pathlib import Path

from desk.loss_memory_gate import check, load_rules, missed_setup_record
from trading_team.journal import validate_record

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = ROOT / "rules" / "loss_memory.jsonl"
SCHEMA_FILE = ROOT / "rules" / "loss_memory.schema.json"


def _proposed(**overrides):
    trade = {
        "setup_id": "btc-paper-setup-9",
        "ts": "2026-12-26T18:00:00Z",
        "asset": "BTC",
        "side": "long",
        "ask": 62.10,
        "entry": 61.81,
        "stop": 58,
        "target": 70,
        "R": 2.0,
        "max_entry": 61.81,
        "size_pct": 8,
    }
    trade.update(overrides)
    return trade


def _rule(pattern_id, trigger, approved=True):
    return {
        "pattern_id": pattern_id,
        "rule": "test rule",
        "trigger": trigger,
        "source_trade_ids": ["paper-001", "paper-002"],
        "added_on": "2026-12-26T12:00:00Z",
        "approved_by_bryan": approved,
    }


class LossMemoryGateTests(unittest.TestCase):
    def test_committed_rules_file_starts_empty(self):
        self.assertTrue(RULES_FILE.is_file())
        self.assertEqual(RULES_FILE.read_text(encoding="utf-8").strip(), "")
        self.assertEqual(load_rules(RULES_FILE), [])
        schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
        self.assertEqual(
            schema["required"],
            ["pattern_id", "rule", "trigger", "source_trade_ids", "added_on", "approved_by_bryan"],
        )

    def test_reentry_within_n_hours_after_stopped_paper_loss(self):
        rules = [
            _rule(
                "reentry-btc-4h",
                {"type": "reentry_after_stop", "asset": "BTC", "within_hours": 4},
            )
        ]
        recent = [
            {
                "trade_id": "paper-001",
                "asset": "BTC",
                "closed_at": "2026-12-26T16:30:00Z",
                "exit_reason": "stop",
                "pnl": -1.25,
            }
        ]
        allowed, blocked_by = check(_proposed(), recent, rules)
        self.assertFalse(allowed)
        self.assertEqual(blocked_by, ["reentry-btc-4h"])

        later = _proposed(ts="2026-12-26T21:00:00Z")
        allowed_later, blocked_later = check(later, recent, rules)
        self.assertTrue(allowed_later)
        self.assertEqual(blocked_later, [])

    def test_oversizing_after_two_losses_in_a_day(self):
        rules = [
            _rule(
                "size-cap-after-2-losses",
                {
                    "type": "size_above_fixed_pct_after_losses",
                    "losses_today": 2,
                    "max_pct": 5,
                },
            )
        ]
        recent = [
            {
                "trade_id": "paper-010",
                "asset": "ETH",
                "closed_at": "2026-12-26T10:00:00Z",
                "exit_reason": "stop",
                "pnl": -0.8,
            },
            {
                "trade_id": "paper-011",
                "asset": "SOL",
                "closed_at": "2026-12-26T14:00:00Z",
                "exit_reason": "stop",
                "pnl": -1.1,
            },
        ]
        allowed, blocked_by = check(_proposed(size_pct=8), recent, rules)
        self.assertFalse(allowed)
        self.assertEqual(blocked_by, ["size-cap-after-2-losses"])

        allowed_small, blocked_small = check(_proposed(size_pct=5), recent, rules)
        self.assertTrue(allowed_small)
        self.assertEqual(blocked_small, [])

    def test_unapproved_rules_are_ignored(self):
        rules = [
            _rule(
                "unapproved-reentry",
                {"type": "reentry_after_stop", "asset": "BTC", "within_hours": 4},
                approved=False,
            )
        ]
        recent = [
            {
                "trade_id": "paper-001",
                "asset": "BTC",
                "closed_at": "2026-12-26T16:30:00Z",
                "exit_reason": "stop",
                "pnl": -1.25,
            }
        ]
        allowed, blocked_by = check(_proposed(), recent, rules)
        self.assertTrue(allowed)
        self.assertEqual(blocked_by, [])

    def test_block_writes_missed_setup_journal_record(self):
        record = missed_setup_record(_proposed(), ["reentry-btc-4h"])
        self.assertEqual(record["killed_by"], "loss_memory")
        self.assertIn("reentry-btc-4h", record["reason"])
        self.assertEqual(validate_record(record), [])


if __name__ == "__main__":
    unittest.main()

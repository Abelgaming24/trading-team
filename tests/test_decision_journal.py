#!/usr/bin/env python3
import json
import tempfile
import unittest
from pathlib import Path

from desk.paper_pipeline import evaluate_and_journal, paper_fill, record_followup
from tests.helpers_candidate import valid_trade_card
from trading_team.decision_journal import (
    append_record,
    audit_recent_decisions,
    check_append_integrity,
    read_records,
    validate_decision,
)
from trading_team.journal import iter_jsonl, validate_record


class DecisionJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.journal = root / "decision_journal.jsonl"
        self.missed = root / "missed_setups.jsonl"
        self.fills = root / "paper_fills.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, card, **kwargs):
        return evaluate_and_journal(
            card,
            recent_paper_trades=[],
            loss_memory_rules=[],
            journal_path=self.journal,
            missed_path=self.missed,
            fills_path=self.fills,
            **kwargs,
        )

    def test_passed_candidate_is_appended(self):
        out = self._run(valid_trade_card())
        self.assertFalse(out["replayed"])
        self.assertEqual(out["result"]["outcome"], "passed")
        records = read_records(self.journal)
        self.assertEqual(len(records), 1)
        self.assertEqual(validate_decision(records[0]), [])
        self.assertEqual(records[0]["rules_version"], valid_trade_card()["rules_version"])
        self.assertEqual(check_append_integrity(self.journal), [])

    def test_blocked_max_entry_links_missed_setup(self):
        card = valid_trade_card()
        card["ask"] = card["max_entry"] + 0.05
        card["entry"] = card["ask"]
        out = self._run(card)
        self.assertEqual(out["result"]["outcome"], "blocked_max_entry")
        missed = list(iter_jsonl(self.missed))
        self.assertEqual(len(missed), 1)
        self.assertEqual(validate_record(missed[0]), [])
        self.assertEqual(missed[0]["killed_by"], "max_entry")
        self.assertEqual(missed[0]["decision_id"], out["journal"]["decision_id"])
        self.assertEqual(out["journal"]["missed_setup_id"], missed[0]["setup_id"])

    def test_devils_advocate_reject_is_journaled(self):
        card = valid_trade_card()
        card["devils_advocate"]["blocks"] = True
        out = self._run(card)
        self.assertEqual(out["result"]["outcome"], "rejected_devils_advocate")
        missed = list(iter_jsonl(self.missed))
        self.assertEqual(missed[0]["killed_by"], "devils_advocate")

    def test_append_only_seq_and_no_rewrite(self):
        self._run(valid_trade_card())
        first = self.journal.read_text(encoding="utf-8")
        second = valid_trade_card(
            candidate_id="btc-paper-2026-12-31-002",
            idempotency_key="btc-paper-2026-12-31-002-v1",
        )
        self._run(second)
        text = self.journal.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(first))
        records = read_records(self.journal)
        self.assertEqual([row["seq"] for row in records], [1, 2])

    def test_duplicate_seq_is_rejected(self):
        self._run(valid_trade_card())
        bad = dict(read_records(self.journal)[0])
        with self.assertRaises(ValueError):
            append_record(self.journal, bad)

    def test_truncated_last_line_fails_integrity(self):
        self._run(valid_trade_card())
        raw = self.journal.read_bytes().rstrip(b"\n")
        self.journal.write_bytes(raw)
        problems = check_append_integrity(self.journal)
        self.assertTrue(problems)

    def test_followup_is_a_new_line(self):
        card = valid_trade_card()
        self._run(card)
        record_followup(
            card,
            {
                "high": 66.0,
                "low": 60.0,
                "which_hit_first": "target",
                "hindsight_R": 1.2,
                "verdict": "pass was right",
            },
            journal_path=self.journal,
        )
        records = read_records(self.journal)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["event"], "evaluated")
        self.assertEqual(records[1]["event"], "followup_24h")
        self.assertEqual(records[1]["followup_24h"]["verdict"], "pass was right")
        self.assertIsNone(records[0]["followup_24h"])

    def test_audit_joins_rejected_and_approved_after_window(self):
        for idx in range(3):
            card = valid_trade_card(
                candidate_id=f"btc-paper-{idx}",
                idempotency_key=f"btc-paper-{idx}-v1",
            )
            if idx == 1:
                card["devils_advocate"]["blocks"] = True
            self._run(card)
        report = audit_recent_decisions(
            30, journal_path=self.journal, missed_path=self.missed
        )
        self.assertEqual(report["window"], 3)
        self.assertEqual(report["counts"]["passed"], 2)
        self.assertEqual(report["counts"]["rejected_devils_advocate"], 1)
        blocked = [row for row in report["rows"] if row["outcome"] != "passed"]
        self.assertIsNotNone(blocked[0]["missed_setup"])

    def test_paper_fill_journals_second_event(self):
        card = valid_trade_card()
        self._run(card)
        filled = paper_fill(card, journal_path=self.journal, fills_path=self.fills)
        self.assertTrue(filled["filled"])
        records = read_records(self.journal)
        self.assertEqual(records[-1]["outcome"], "paper_filled")
        self.assertEqual(records[-1]["rules_version"], card["rules_version"])


if __name__ == "__main__":
    unittest.main()

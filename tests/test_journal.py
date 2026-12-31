#!/usr/bin/env python3
import json
import unittest
from pathlib import Path

from trading_team.journal import (
    KILLED_BY,
    MissedSetup,
    load_schema,
    validate_record,
)

SCHEMA = Path(__file__).resolve().parents[1] / "paper-desk" / "journal" / "missed_setups.schema.json"


class JournalSchemaTests(unittest.TestCase):
    def test_schema_file_lists_doc_fields(self):
        schema = load_schema()
        self.assertTrue(SCHEMA.is_file())
        required = set(schema["required"])
        for field in (
            "setup_id",
            "ts",
            "asset",
            "side",
            "ask",
            "entry",
            "stop",
            "target",
            "R",
            "max_entry",
            "killed_by",
            "reason",
        ):
            self.assertIn(field, required)
        self.assertEqual(tuple(schema["properties"]["killed_by"]["enum"]), KILLED_BY)

    def test_valid_record(self):
        rec = MissedSetup(
            setup_id="btc-2026-12-26-001",
            ts="2026-12-26T20:00:00Z",
            asset="BTC",
            side="long",
            ask=62.10,
            entry=None,
            stop=58,
            target=70,
            R=2.0,
            max_entry=61.81,
            killed_by="max_entry",
            reason="ENTRY TOO EXPENSIVE — PASS",
        )
        payload = json.loads(rec.to_json_line())
        self.assertEqual(validate_record(payload), [])

    def test_rejects_unknown_kill_reason(self):
        rec = {
            "setup_id": "x",
            "ts": "2026-12-26T20:00:00Z",
            "asset": "ETH",
            "side": "short",
            "ask": 1,
            "entry": 1,
            "stop": 2,
            "target": 0.5,
            "R": 2,
            "max_entry": 1.1,
            "killed_by": "because",
            "reason": "nope",
        }
        errors = validate_record(rec)
        self.assertTrue(any("killed_by" in e for e in errors))


if __name__ == "__main__":
    unittest.main()

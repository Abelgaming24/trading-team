#!/usr/bin/env python3
import os
import unittest
from unittest import mock

from desk.candidate_card_gate import build_approval_card, evaluate_card
from tests.helpers_candidate import valid_model_card, valid_trade_card
from trading_team.candidate_card import load_schema, validate_card
from trading_team.desk_limits import allowed_assets, rules_version
from trading_team.max_entry import max_entry_long


def _eval(card, recent=None, rules=None):
    return evaluate_card(
        card,
        recent_paper_trades=[] if recent is None else recent,
        loss_memory_rules=[] if rules is None else rules,
    )


class CandidateCardSchemaTests(unittest.TestCase):
    def test_schema_lists_required_fields(self):
        schema = load_schema()
        required = set(schema["required"])
        for field in (
            "asset",
            "venue",
            "direction",
            "observed_trigger",
            "packet_sources",
            "thesis_summary",
            "devils_advocate",
            "unresolved_fields",
            "blocking_conditions",
            "rules_version",
        ):
            self.assertIn(field, required)

    def test_valid_trade_card_matches_schema(self):
        self.assertEqual(validate_card(valid_trade_card()), [])

    def test_valid_model_card_matches_schema(self):
        self.assertEqual(validate_card(valid_model_card()), [])

    def test_missing_thesis_is_rejected(self):
        card = valid_trade_card()
        del card["thesis_summary"]
        errors = validate_card(card)
        self.assertTrue(any("thesis_summary" in item for item in errors))

    def test_empty_devils_advocate_objection_is_rejected(self):
        card = valid_trade_card()
        card["devils_advocate"]["strongest_objection"] = "   "
        errors = validate_card(card)
        self.assertTrue(any("strongest_objection" in item for item in errors))

    def test_cvd_trigger_is_excluded(self):
        card = valid_trade_card()
        card["observed_trigger"]["family"] = "CVD"
        errors = validate_card(card)
        self.assertTrue(any("CVD" in item for item in errors))

    def test_rules_version_must_match_desk_stamp(self):
        card = valid_trade_card(rules_version="not-this-desk")
        errors = validate_card(card)
        self.assertTrue(any("rules_version" in item for item in errors))

    def test_asset_list_is_configurable(self):
        card = valid_trade_card(asset="DOGE")
        self.assertTrue(any("asset" in item for item in validate_card(card)))
        with mock.patch.dict(os.environ, {"CANDIDATE_ASSETS": "BTC,ETH,SOL,DOGE"}):
            self.assertIn("DOGE", allowed_assets())
            self.assertEqual(validate_card(card), [])


class CandidateCardGateTests(unittest.TestCase):
    def test_valid_trade_passes_and_builds_approval_card(self):
        card = valid_trade_card()
        result = _eval(card)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.outcome, "passed")
        approval = build_approval_card(card, result)
        self.assertEqual(approval["mode"], "paper")
        self.assertFalse(approval["live_trading"])
        self.assertEqual(approval["rules_version"], rules_version())

    def test_valid_model_candidate_passes_without_trade_math(self):
        result = _eval(valid_model_card())
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.outcome, "passed")

    def test_stale_packet_is_hard_rejected(self):
        card = valid_trade_card(evaluated_at="2026-12-31T16:30:00Z")
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "rejected_schema")
        self.assertIn("stale", result.reason)

    def test_missing_loss_memory_inputs_fail_closed(self):
        result = evaluate_card(valid_trade_card())
        self.assertFalse(result.ok)
        self.assertIn("fail closed", result.reason)

    def test_max_entry_too_expensive_blocks(self):
        limit = max_entry_long(70, 58, 2, 0.003)
        card = valid_trade_card(ask=float(limit) + 0.01, entry=float(limit) + 0.01)
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_max_entry")
        self.assertEqual(result.killed_by, "max_entry")

    def test_claimed_max_entry_must_match_calculator(self):
        card = valid_trade_card(max_entry=99.99)
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "rejected_schema")
        self.assertIn("does not match calculator", result.reason)

    def test_risk_budget_block(self):
        card = valid_trade_card()
        card["risk_budget"]["max_loss_usd"] = 1.0
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_risk")

    def test_leverage_above_permanent_ceiling_blocks(self):
        card = valid_trade_card(venue="kamino", leverage=1.6, ltv=0.3)
        card["risk_budget"]["proposed_risk_usd"] = 999
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_risk")
        self.assertIn("1.0x-1.5x", result.reason)

    def test_leverage_above_hard_two_x_still_blocks(self):
        card = valid_trade_card(venue="kamino", leverage=2.1, ltv=0.4)
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_risk")

    def test_ltv_above_fifty_percent_blocks(self):
        card = valid_trade_card(venue="kamino", leverage=1.5, ltv=0.51)
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_risk")
        self.assertIn("LTV", result.reason)

    def test_kamino_within_ceiling_can_pass(self):
        card = valid_trade_card(venue="kamino", leverage=1.5, ltv=0.33)
        result = _eval(card)
        self.assertTrue(result.ok, result.reason)

    def test_loss_memory_block_is_recorded(self):
        rules = [
            {
                "pattern_id": "reentry-btc-4h",
                "rule": "test rule",
                "trigger": {"type": "reentry_after_stop", "asset": "BTC", "within_hours": 4},
                "source_trade_ids": ["paper-001"],
                "added_on": "2026-12-31T12:00:00Z",
                "approved_by_bryan": True,
            }
        ]
        recent = [
            {
                "trade_id": "paper-001",
                "asset": "BTC",
                "closed_at": "2026-12-31T12:30:00Z",
                "exit_reason": "stop",
                "pnl": -1.25,
            }
        ]
        result = _eval(valid_trade_card(), recent=recent, rules=rules)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_loss_memory")
        self.assertEqual(result.killed_by, "loss_memory")

    def test_unapproved_loss_memory_rule_does_not_block(self):
        rules = [
            {
                "pattern_id": "unapproved-reentry",
                "rule": "test rule",
                "trigger": {"type": "reentry_after_stop", "asset": "BTC", "within_hours": 4},
                "source_trade_ids": ["paper-001"],
                "added_on": "2026-12-31T12:00:00Z",
                "approved_by_bryan": False,
            }
        ]
        recent = [
            {
                "trade_id": "paper-001",
                "asset": "BTC",
                "closed_at": "2026-12-31T12:30:00Z",
                "exit_reason": "stop",
                "pnl": -1.25,
            }
        ]
        result = _eval(valid_trade_card(), recent=recent, rules=rules)
        self.assertTrue(result.ok, result.reason)

    def test_devils_advocate_block_rejects(self):
        card = valid_trade_card()
        card["devils_advocate"]["blocks"] = True
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "rejected_devils_advocate")

    def test_unresolved_fields_hard_reject(self):
        card = valid_trade_card(unresolved_fields=["packet.oi"])
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "rejected_schema")

    def test_blocking_conditions_block(self):
        card = valid_trade_card(blocking_conditions=["daily loss halt"])
        result = _eval(card)
        self.assertFalse(result.ok)
        self.assertEqual(result.outcome, "blocked_risk")

    def test_approval_card_refused_when_gate_fails(self):
        card = valid_trade_card()
        card["devils_advocate"]["blocks"] = True
        result = _eval(card)
        with self.assertRaises(ValueError):
            build_approval_card(card, result)


if __name__ == "__main__":
    unittest.main()

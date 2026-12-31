"""Shared Candidate Card fixtures for unit tests. Paper numbers only."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from desk.candidate_card_gate import compute_max_entry, compute_proposed_risk_usd
from trading_team.desk_limits import rules_version


def valid_trade_card(**overrides: Any) -> dict[str, Any]:
    card: dict[str, Any] = {
        "candidate_id": "btc-paper-2026-12-31-001",
        "idempotency_key": "btc-paper-2026-12-31-001-v1",
        "candidate_kind": "trade",
        "rules_version": rules_version(),
        "asset": "BTC",
        "venue": "coinbase_advanced",
        "direction": "long",
        "observed_trigger": {
            "name": "spot_minus_perp_imbalance",
            "family": "imbalance",
            "observed_at": "2026-12-31T14:00:00Z",
            "detail": "spot imbalance above perp over the last window",
        },
        "packet_sources": [
            {"name": "market_packet", "observed_at": "2026-12-31T14:00:00Z"},
        ],
        "thesis_summary": "Spot demand is leading perp demand after a pullback into support.",
        "devils_advocate": {
            "strongest_objection": "The pullback may be the start of a larger breakdown.",
            "blocks": False,
        },
        "unresolved_fields": [],
        "blocking_conditions": [],
        "evaluated_at": "2026-12-31T14:05:00Z",
        "entry": 61.50,
        "ask": 61.50,
        "stop": 58,
        "target": 70,
        "R": 2.0,
        "cost": 0.003,
        "size_pct": 5.0,
        "paper_equity_usd": 10000.0,
        "leverage": 1.0,
        "ltv": 0.0,
    }
    card.update(overrides)
    if card.get("candidate_kind") == "trade" and "max_entry" not in overrides:
        card["max_entry"] = float(compute_max_entry(card))
    if card.get("candidate_kind") == "trade" and "risk_budget" not in overrides:
        risk = float(compute_proposed_risk_usd(card))
        card["risk_budget"] = {"max_loss_usd": 200.0, "proposed_risk_usd": risk}
    return card


def valid_model_card(**overrides: Any) -> dict[str, Any]:
    card = {
        "candidate_id": "model-imbalance-v2",
        "idempotency_key": "model-imbalance-v2-eval",
        "candidate_kind": "model",
        "rules_version": rules_version(),
        "asset": "ETH",
        "venue": "coinbase_advanced",
        "direction": "long",
        "observed_trigger": {
            "name": "imbalance_model_refresh",
            "family": "imbalance",
            "observed_at": "2026-12-31T14:00:00Z",
        },
        "packet_sources": [
            {"name": "market_packet", "observed_at": "2026-12-31T14:00:00Z"},
        ],
        "thesis_summary": "Refresh the imbalance exit model on this desk's own paper sample.",
        "devils_advocate": {
            "strongest_objection": "The sample may be too short to change exit weights.",
            "blocks": False,
        },
        "unresolved_fields": [],
        "blocking_conditions": [],
        "evaluated_at": "2026-12-31T14:05:00Z",
        "model_id": "imbalance-exit-v2",
    }
    card.update(overrides)
    return card


def clone(card: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(card)

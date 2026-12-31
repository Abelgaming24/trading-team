"""Paper-only candidate pipeline: gate, journal, approval card, fill, recover.

Nothing here signs, broadcasts, or places a live order. Before any retry
after a timeout or restart, reconcile() reads the decision journal and the
paper fill ledger so a paper fill cannot double-fire.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from desk.candidate_card_gate import GateResult, build_approval_card, evaluate_card
from desk.loss_memory_gate import missed_setup_record
from desk.stage_machine import StageError, replay, transition
from trading_team.candidate_card import validate_card
from trading_team.decision_journal import (
    append_missed_setup,
    append_record,
    events_for_key,
    latest_evaluation,
    next_seq,
    read_records,
)
from trading_team.desk_limits import load_limits, rules_version
from trading_team.journal import iter_jsonl
from trading_team.paths import (
    decision_journal_path,
    missed_setups_path,
    paper_fills_path,
)

LIVE_MODES = frozenset({"live", "mainnet", "real"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decision_id(card: Mapping[str, Any]) -> str:
    return f"dec-{card['candidate_id']}"


def read_fills(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return list(iter_jsonl(path))


def append_fill(path: Path, fill: Mapping[str, Any]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(dict(fill), separators=(",", ":"), sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return dict(fill)


def fills_for_key(path: Path, idempotency_key: str) -> list[dict[str, Any]]:
    return [row for row in read_fills(path) if row.get("idempotency_key") == idempotency_key]


def _missed_from_card(card: Mapping[str, Any], result: GateResult, decision_id: str) -> dict[str, Any] | None:
    needed = ("asset", "direction", "stop", "target", "R", "max_entry")
    if any(card.get(key) is None for key in needed):
        return None
    price = card.get("ask") if card.get("direction") == "long" else card.get("bid")
    if price is None:
        price = card.get("entry")
    if price is None:
        return None
    record = {
        "setup_id": str(card.get("candidate_id")),
        "ts": str(card.get("evaluated_at") or _utc_now()),
        "asset": str(card.get("asset")),
        "side": str(card.get("direction")),
        "ask": price,
        "entry": card.get("entry"),
        "stop": card.get("stop"),
        "target": card.get("target"),
        "R": card.get("R"),
        "max_entry": card.get("max_entry"),
        "killed_by": result.killed_by or "gate",
        "reason": result.reason,
        "decision_id": decision_id,
        "rules_version": card.get("rules_version"),
    }
    if result.outcome == "blocked_loss_memory":
        blocked_by = result.checks.get("loss_memory_blocked_by") or []
        built = missed_setup_record(
            {
                "setup_id": card.get("candidate_id"),
                "ts": card.get("evaluated_at"),
                "asset": card.get("asset"),
                "side": card.get("direction"),
                "ask": price,
                "entry": card.get("entry"),
                "stop": card.get("stop"),
                "target": card.get("target"),
                "R": card.get("R"),
                "max_entry": card.get("max_entry"),
            },
            blocked_by,
        )
        built["decision_id"] = decision_id
        built["rules_version"] = card.get("rules_version")
        return built
    return record


def _stage_history_for_result(card: Mapping[str, Any], result: GateResult) -> list[str]:
    history = ["proposed"]
    schema_errors = validate_card(card)
    if schema_errors:
        history.append(transition("proposed", "rejected"))
        return history
    history.append(transition("proposed", "schema_validated"))
    if result.outcome == "rejected_schema":
        history.append(transition("schema_validated", "rejected"))
        return history
    history.append(transition("schema_validated", "checks_complete"))
    if result.outcome in {"blocked_risk", "blocked_max_entry", "blocked_loss_memory"}:
        history.append(transition("checks_complete", "blocked"))
        return history
    if result.outcome == "rejected_devils_advocate":
        history.append(transition("checks_complete", "rejected"))
        return history
    history.append(transition("checks_complete", "approval_card_ready"))
    return history


def reconcile(
    idempotency_key: str,
    *,
    journal_path: Path | None = None,
    fills_path: Path | None = None,
) -> dict[str, Any]:
    """Inspect journal + fill ledger before any retry. Never places an order."""
    journal = read_records(journal_path or decision_journal_path())
    fills = fills_for_key(fills_path or paper_fills_path(), idempotency_key)
    events = events_for_key(journal, idempotency_key)
    evaluation = latest_evaluation(journal, idempotency_key)
    paper_events = [
        row
        for row in events
        if row.get("event") in {"paper_filled", "recovered"} and row.get("paper_fill")
    ]
    if fills and paper_events:
        return {
            "action": "already_filled",
            "idempotency_key": idempotency_key,
            "fill": fills[0],
            "evaluation": evaluation,
        }
    if fills and not paper_events:
        return {
            "action": "repair_journal_from_fill",
            "idempotency_key": idempotency_key,
            "fill": fills[0],
            "evaluation": evaluation,
        }
    if paper_events and not fills:
        return {
            "action": "repair_fill_from_journal",
            "idempotency_key": idempotency_key,
            "fill": paper_events[0].get("paper_fill"),
            "evaluation": evaluation,
        }
    if evaluation is None:
        return {
            "action": "not_seen",
            "idempotency_key": idempotency_key,
            "fill": None,
            "evaluation": None,
        }
    outcome = evaluation.get("outcome")
    if outcome == "passed":
        return {
            "action": "may_fill_once",
            "idempotency_key": idempotency_key,
            "fill": None,
            "evaluation": evaluation,
        }
    return {
        "action": "do_not_execute",
        "idempotency_key": idempotency_key,
        "fill": None,
        "evaluation": evaluation,
    }


def evaluate_and_journal(
    card: Mapping[str, Any],
    *,
    recent_paper_trades: Sequence[Mapping[str, Any]] | None = None,
    loss_memory_rules: Sequence[Mapping[str, Any]] | None = None,
    journal_path: Path | None = None,
    missed_path: Path | None = None,
    fills_path: Path | None = None,
    limits: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a card, append the decision, and refuse a second evaluation."""
    key = str(card.get("idempotency_key") or "")
    journal_file = journal_path or decision_journal_path()
    fills_file = fills_path or paper_fills_path()
    missed_file = missed_path or missed_setups_path()
    if key:
        prior = reconcile(key, journal_path=journal_file, fills_path=fills_file)
        if prior["action"] != "not_seen":
            return {
                "replayed": True,
                "reconcile": prior,
                "result": prior.get("evaluation"),
                "approval_card": None,
            }

    result = evaluate_card(
        card,
        recent_paper_trades=recent_paper_trades,
        loss_memory_rules=loss_memory_rules,
        limits=limits,
    )
    history = _stage_history_for_result(card, result)
    stage = replay(history)
    decision_id = _decision_id(card) if card.get("candidate_id") else "dec-unknown"
    data = dict(limits) if limits is not None else load_limits()
    version = str(card.get("rules_version") or rules_version(data))
    record = {
        "seq": next_seq(journal_file),
        "event": "evaluated",
        "decision_id": decision_id,
        "candidate_id": str(card.get("candidate_id") or "unknown"),
        "idempotency_key": key or "missing-key",
        "ts": str(card.get("evaluated_at") or _utc_now()),
        "rules_version": version,
        "outcome": result.outcome,
        "stage": stage,
        "candidate_kind": card.get("candidate_kind"),
        "asset": card.get("asset"),
        "venue": card.get("venue"),
        "direction": card.get("direction"),
        "reason": result.reason,
        "killed_by": result.killed_by,
        "missed_setup_id": None,
        "checks": result.checks,
        "followup_24h": None,
        "paper_fill": None,
    }
    missed = None
    if not result.ok:
        missed = _missed_from_card(card, result, decision_id)
        if missed is not None:
            record["missed_setup_id"] = missed["setup_id"]
            append_missed_setup(missed_file, missed)
    append_record(journal_file, record)
    approval = None
    if result.ok:
        approval = build_approval_card(card, result)
    return {
        "replayed": False,
        "reconcile": None,
        "result": result.to_dict(),
        "journal": record,
        "approval_card": approval,
        "stage_history": history,
        "missed_setup": missed,
    }


def paper_fill(
    card: Mapping[str, Any],
    *,
    mode: str = "paper",
    journal_path: Path | None = None,
    fills_path: Path | None = None,
) -> dict[str, Any]:
    """Record one paper fill. Live mode is refused. Duplicate keys do not refill."""
    if mode.strip().lower() in LIVE_MODES or mode.strip().lower() != "paper":
        raise ValueError("paper pipeline refuses live trading")
    key = str(card["idempotency_key"])
    journal_file = journal_path or decision_journal_path()
    fills_file = fills_path or paper_fills_path()
    state = reconcile(key, journal_path=journal_file, fills_path=fills_file)
    if state["action"] == "already_filled":
        return {"filled": False, "duplicate": True, "fill": state["fill"], "reconcile": state}
    if state["action"] == "repair_journal_from_fill":
        _append_fill_event(card, state["fill"], journal_file, recovered=True)
        return {"filled": False, "duplicate": True, "fill": state["fill"], "reconcile": state}
    if state["action"] == "repair_fill_from_journal":
        fill = dict(state["fill"] or {})
        if fill:
            append_fill(fills_file, fill)
        return {"filled": False, "duplicate": True, "fill": fill, "reconcile": state}
    if state["action"] != "may_fill_once":
        raise ValueError(f"paper fill refused: {state['action']}")
    if card.get("candidate_kind") != "trade":
        raise ValueError("only trade candidates can be paper-filled")

    evaluation = state["evaluation"] or {}
    current = str(evaluation.get("stage") or "")
    if current != "approval_card_ready":
        raise StageError(f"paper fill requires approval_card_ready, currently {current}")
    transition(current, "paper_filled")

    fill = {
        "fill_id": f"paper-{key}",
        "idempotency_key": key,
        "candidate_id": card["candidate_id"],
        "decision_id": evaluation.get("decision_id"),
        "ts": _utc_now(),
        "mode": "paper",
        "asset": card["asset"],
        "venue": card["venue"],
        "direction": card["direction"],
        "entry": card["entry"],
        "size_pct": card["size_pct"],
        "leverage": card["leverage"],
        "rules_version": card["rules_version"],
        "live_trading": False,
    }
    append_fill(fills_file, fill)
    _append_fill_event(card, fill, journal_file, recovered=False)
    return {"filled": True, "duplicate": False, "fill": fill, "reconcile": state}


def _append_fill_event(
    card: Mapping[str, Any],
    fill: Mapping[str, Any],
    journal_file: Path,
    *,
    recovered: bool,
) -> dict[str, Any]:
    record = {
        "seq": next_seq(journal_file),
        "event": "recovered" if recovered else "paper_filled",
        "decision_id": _decision_id(card),
        "candidate_id": card["candidate_id"],
        "idempotency_key": card["idempotency_key"],
        "ts": _utc_now(),
        "rules_version": card["rules_version"],
        "outcome": "recovered" if recovered else "paper_filled",
        "stage": "paper_filled",
        "candidate_kind": card.get("candidate_kind"),
        "asset": card.get("asset"),
        "venue": card.get("venue"),
        "direction": card.get("direction"),
        "reason": "reconciled paper fill from ledger" if recovered else "paper fill recorded",
        "killed_by": None,
        "missed_setup_id": None,
        "checks": {},
        "followup_24h": None,
        "paper_fill": dict(fill),
    }
    return append_record(journal_file, record)


def record_followup(
    card: Mapping[str, Any],
    followup: Mapping[str, Any],
    *,
    journal_path: Path | None = None,
    current_stage: str | None = None,
) -> dict[str, Any]:
    journal_file = journal_path or decision_journal_path()
    events = events_for_key(read_records(journal_file), str(card["idempotency_key"]))
    if not events:
        raise ValueError("cannot record follow-up for an unseen candidate")
    stage = current_stage or str(events[-1].get("stage"))
    transition(stage, "followup_recorded")
    record = {
        "seq": next_seq(journal_file),
        "event": "followup_24h",
        "decision_id": _decision_id(card),
        "candidate_id": card["candidate_id"],
        "idempotency_key": card["idempotency_key"],
        "ts": _utc_now(),
        "rules_version": card["rules_version"],
        "outcome": "followup_recorded",
        "stage": "followup_recorded",
        "candidate_kind": card.get("candidate_kind"),
        "asset": card.get("asset"),
        "venue": card.get("venue"),
        "direction": card.get("direction"),
        "reason": "24h follow-up appended",
        "killed_by": None,
        "missed_setup_id": None,
        "checks": {},
        "followup_24h": dict(followup),
        "paper_fill": None,
    }
    return append_record(journal_file, record)


def recover_after_restart(
    card: Mapping[str, Any],
    *,
    journal_path: Path | None = None,
    fills_path: Path | None = None,
) -> dict[str, Any]:
    """Reconcile first, then repair a one-sided write. Never double-fills."""
    key = str(card["idempotency_key"])
    journal_file = journal_path or decision_journal_path()
    fills_file = fills_path or paper_fills_path()
    state = reconcile(key, journal_path=journal_file, fills_path=fills_file)
    if state["action"] == "repair_journal_from_fill":
        _append_fill_event(card, state["fill"], journal_file, recovered=True)
        state = reconcile(key, journal_path=journal_file, fills_path=fills_file)
    elif state["action"] == "repair_fill_from_journal":
        fill = dict(state["fill"] or {})
        if fill:
            append_fill(fills_file, fill)
        state = reconcile(key, journal_path=journal_file, fills_path=fills_file)
    return state

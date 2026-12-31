"""Executable Candidate Card gate.

Every proposed paper trade or model candidate must pass this gate before
paper execution or approval-card generation. Checks are deterministic math
and schema rules. No AI judgment can override a reject or a block.

The loss-memory gate is called as-is. This module does not change its
behavior; it only feeds it a proposed paper trade and records the result.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

from desk.loss_memory_gate import check as loss_memory_check
from trading_team.candidate_card import parse_ts, validate_card
from trading_team.desk_limits import load_limits, packet_staleness_seconds, rules_version
from trading_team.max_entry import entry_too_expensive, max_entry_long, min_entry_short

CENT = Decimal("0.01")
RISK_TOLERANCE = Decimal("0.01")


@dataclass
class GateResult:
    ok: bool
    outcome: str
    stage: str
    reason: str
    killed_by: str | None
    checks: dict[str, Any] = field(default_factory=dict)
    schema_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "outcome": self.outcome,
            "stage": self.stage,
            "reason": self.reason,
            "killed_by": self.killed_by,
            "checks": self.checks,
            "schema_errors": list(self.schema_errors),
        }


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT)


def _age_seconds(observed, evaluated) -> float:
    return (evaluated - observed).total_seconds()


def _stale_errors(card: Mapping[str, Any], limits: Mapping[str, Any]) -> list[str]:
    evaluated = parse_ts(card.get("evaluated_at"))
    if evaluated is None:
        return ["evaluated_at is missing or invalid"]
    cutoff = packet_staleness_seconds(dict(limits))
    errors: list[str] = []
    trigger = card.get("observed_trigger") or {}
    trigger_ts = parse_ts(trigger.get("observed_at") if isinstance(trigger, Mapping) else None)
    if trigger_ts is None:
        errors.append("observed_trigger.observed_at is missing or invalid")
    else:
        age = _age_seconds(trigger_ts, evaluated)
        if age < 0:
            errors.append("observed_trigger.observed_at is after evaluated_at")
        elif age > cutoff:
            errors.append(
                f"observed_trigger is stale: age {int(age)}s exceeds cutoff {cutoff}s"
            )
    sources = card.get("packet_sources") or []
    if isinstance(sources, list):
        for idx, source in enumerate(sources):
            if not isinstance(source, Mapping):
                continue
            stamp = parse_ts(source.get("observed_at"))
            if stamp is None:
                errors.append(f"packet_sources[{idx}].observed_at is missing or invalid")
                continue
            age = _age_seconds(stamp, evaluated)
            name = source.get("name") or f"source-{idx}"
            if age < 0:
                errors.append(f"packet source {name} is after evaluated_at")
            elif age > cutoff:
                errors.append(
                    f"packet source {name} is stale: age {int(age)}s exceeds cutoff {cutoff}s"
                )
    return errors


def compute_max_entry(card: Mapping[str, Any]) -> Decimal:
    side = str(card["direction"])
    target = card["target"]
    stop = card["stop"]
    reward = card["R"]
    cost = card["cost"]
    if side == "long":
        return max_entry_long(target, stop, reward, cost)
    if side == "short":
        return min_entry_short(target, stop, reward, cost)
    raise ValueError("direction must be long or short")


def executable_price(card: Mapping[str, Any]) -> Decimal:
    if card["direction"] == "long":
        return _dec(card["ask"])
    return _dec(card["bid"])


def compute_proposed_risk_usd(card: Mapping[str, Any]) -> Decimal:
    equity = _dec(card["paper_equity_usd"])
    size_pct = _dec(card["size_pct"])
    leverage = _dec(card["leverage"])
    entry = _dec(card["entry"])
    stop = _dec(card["stop"])
    if entry <= 0:
        raise ValueError("entry must be positive")
    notional = equity * (size_pct / Decimal("100")) * leverage
    stop_frac = abs(entry - stop) / entry
    return _money(notional * stop_frac)


def _proposed_trade_for_loss_memory(card: Mapping[str, Any], max_entry: Decimal) -> dict[str, Any]:
    price = executable_price(card) if card.get("candidate_kind") == "trade" else None
    return {
        "setup_id": card.get("candidate_id"),
        "ts": card.get("evaluated_at"),
        "asset": card.get("asset"),
        "side": card.get("direction"),
        "ask": float(price) if price is not None else card.get("ask"),
        "entry": card.get("entry"),
        "stop": card.get("stop"),
        "target": card.get("target"),
        "R": card.get("R"),
        "max_entry": float(max_entry) if card.get("candidate_kind") == "trade" else card.get("max_entry"),
        "size_pct": card.get("size_pct"),
    }


def evaluate_card(
    card: Mapping[str, Any],
    *,
    recent_paper_trades: Sequence[Mapping[str, Any]] | None = None,
    loss_memory_rules: Sequence[Mapping[str, Any]] | None = None,
    limits: Mapping[str, Any] | None = None,
) -> GateResult:
    """Hard-reject or block a candidate. ok=True only when every check passes."""
    data = dict(limits) if limits is not None else load_limits()
    schema_errors = validate_card(card, limits=data)
    if schema_errors:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason="; ".join(schema_errors),
            killed_by="gate",
            schema_errors=schema_errors,
            checks={"schema": False},
        )

    stale = _stale_errors(card, data)
    if stale:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason="; ".join(stale),
            killed_by="gate",
            schema_errors=stale,
            checks={"schema": True, "freshness": False},
        )

    unresolved = [item for item in card.get("unresolved_fields") or [] if str(item).strip()]
    blocking = [item for item in card.get("blocking_conditions") or [] if str(item).strip()]
    if unresolved:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason="unresolved_fields is not empty: " + ", ".join(unresolved),
            killed_by="hard_rule",
            checks={"schema": True, "freshness": True, "unresolved_fields": unresolved},
        )
    if blocking:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason="blocking_conditions is not empty: " + ", ".join(blocking),
            killed_by="hard_rule",
            checks={"schema": True, "freshness": True, "blocking_conditions": blocking},
        )

    advocate = card["devils_advocate"]
    if advocate.get("blocks") is True:
        return GateResult(
            ok=False,
            outcome="rejected_devils_advocate",
            stage="rejected",
            reason="devil's advocate blocked: " + str(advocate.get("strongest_objection")),
            killed_by="devils_advocate",
            checks={"schema": True, "freshness": True, "devils_advocate_blocks": True},
        )

    checks: dict[str, Any] = {
        "schema": True,
        "freshness": True,
        "rules_version": rules_version(data),
        "devils_advocate_blocks": False,
    }

    if card.get("candidate_kind") == "model":
        checks["model"] = True
        return GateResult(
            ok=True,
            outcome="passed",
            stage="passed",
            reason="model candidate passed schema and narrative checks",
            killed_by=None,
            checks=checks,
        )

    leverage = _dec(card["leverage"])
    ltv = _dec(card["ltv"])
    floor = _dec(data["leverage_floor"])
    ceiling = _dec(data["leverage_ceiling"])
    kamino_hard = _dec(data["kamino_hard_leverage_max"])
    ltv_max = _dec(data["ltv_max"])
    venue = card["venue"]

    checks["leverage"] = float(leverage)
    checks["ltv"] = float(ltv)
    checks["leverage_floor"] = float(floor)
    checks["leverage_ceiling"] = float(ceiling)
    checks["kamino_hard_leverage_max"] = float(kamino_hard)
    checks["ltv_max"] = float(ltv_max)

    if leverage < floor or leverage > ceiling:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason=(
                f"leverage {leverage} is outside the permanent "
                f"{floor}x-{ceiling}x ceiling"
            ),
            killed_by="hard_rule",
            checks=checks,
        )
    if leverage > kamino_hard:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason=f"leverage {leverage} exceeds the hard {kamino_hard}x cap",
            killed_by="hard_rule",
            checks=checks,
        )
    if ltv > ltv_max:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason=f"LTV {ltv} exceeds the hard {ltv_max} cap",
            killed_by="hard_rule",
            checks=checks,
        )
    if venue == "kamino" and ltv < 0:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason="Kamino LTV cannot be negative",
            killed_by="hard_rule",
            checks=checks,
        )
    if venue != "kamino" and ltv != 0:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason="LTV must be 0 on Coinbase Advanced venues",
            killed_by="hard_rule",
            checks=checks,
        )
    if venue == "coinbase_advanced" and leverage != floor:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason="Coinbase Advanced spot must stay at 1.0x leverage",
            killed_by="hard_rule",
            checks=checks,
        )

    try:
        recomputed = compute_max_entry(card)
    except (ValueError, ArithmeticError) as exc:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason=f"max-entry calculator rejected inputs: {exc}",
            killed_by="gate",
            checks=checks,
        )
    claimed = _dec(card["max_entry"])
    checks["max_entry"] = float(recomputed)
    checks["claimed_max_entry"] = float(claimed)
    if claimed != recomputed:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason=f"card max_entry {claimed} does not match calculator {recomputed}",
            killed_by="gate",
            checks=checks,
        )
    price = executable_price(card)
    checks["executable_price"] = float(price)
    if entry_too_expensive(str(card["direction"]), price, recomputed):
        return GateResult(
            ok=False,
            outcome="blocked_max_entry",
            stage="blocked",
            reason="ENTRY TOO EXPENSIVE — PASS",
            killed_by="max_entry",
            checks=checks,
        )
    entry = _dec(card["entry"])
    if card["direction"] == "long" and entry > recomputed:
        return GateResult(
            ok=False,
            outcome="blocked_max_entry",
            stage="blocked",
            reason="proposed long entry is above max_entry",
            killed_by="max_entry",
            checks=checks,
        )
    if card["direction"] == "short" and entry < recomputed:
        return GateResult(
            ok=False,
            outcome="blocked_max_entry",
            stage="blocked",
            reason="proposed short entry is below min_entry",
            killed_by="max_entry",
            checks=checks,
        )

    equity = _dec(card["paper_equity_usd"])
    size_pct = _dec(card["size_pct"])
    max_size = _dec(data["max_size_pct"])
    max_risk_pct = _dec(data["max_risk_pct_of_equity"])
    if equity <= 0:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason="paper_equity_usd must be positive",
            killed_by="hard_rule",
            checks=checks,
        )
    if size_pct <= 0 or size_pct > max_size:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason=f"size_pct {size_pct} is outside (0, {max_size}]",
            killed_by="hard_rule",
            checks=checks,
        )
    try:
        recomputed_risk = compute_proposed_risk_usd(card)
    except (ValueError, ArithmeticError) as exc:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason=f"risk calculator rejected inputs: {exc}",
            killed_by="gate",
            checks=checks,
        )
    budget = card["risk_budget"]
    claimed_risk = _money(_dec(budget["proposed_risk_usd"]))
    max_loss = _money(_dec(budget["max_loss_usd"]))
    desk_risk_cap = _money(equity * (max_risk_pct / Decimal("100")))
    checks["proposed_risk_usd"] = float(recomputed_risk)
    checks["claimed_risk_usd"] = float(claimed_risk)
    checks["max_loss_usd"] = float(max_loss)
    checks["desk_risk_cap_usd"] = float(desk_risk_cap)
    if abs(claimed_risk - recomputed_risk) > RISK_TOLERANCE:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason=(
                f"risk_budget.proposed_risk_usd {claimed_risk} does not match "
                f"calculator {recomputed_risk}"
            ),
            killed_by="gate",
            checks=checks,
        )
    if max_loss <= 0 or max_loss > desk_risk_cap:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason=(
                f"risk_budget.max_loss_usd {max_loss} exceeds desk cap {desk_risk_cap}"
            ),
            killed_by="hard_rule",
            checks=checks,
        )
    if recomputed_risk > max_loss:
        return GateResult(
            ok=False,
            outcome="blocked_risk",
            stage="blocked",
            reason=f"proposed risk {recomputed_risk} exceeds hard budget {max_loss}",
            killed_by="hard_rule",
            checks=checks,
        )

    if recent_paper_trades is None or loss_memory_rules is None:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason="loss-memory inputs missing; fail closed",
            killed_by="gate",
            checks=checks,
        )
    proposed = _proposed_trade_for_loss_memory(card, recomputed)
    allowed, blocked_by = loss_memory_check(proposed, recent_paper_trades, loss_memory_rules)
    checks["loss_memory_allowed"] = allowed
    checks["loss_memory_blocked_by"] = list(blocked_by)
    claimed_allowed = card.get("claimed_loss_memory_allowed")
    if claimed_allowed is not None and claimed_allowed is not allowed:
        return GateResult(
            ok=False,
            outcome="rejected_schema",
            stage="rejected",
            reason="claimed_loss_memory_allowed does not match the loss-memory gate",
            killed_by="gate",
            checks=checks,
        )
    if not allowed:
        pattern_ids = ", ".join(blocked_by)
        return GateResult(
            ok=False,
            outcome="blocked_loss_memory",
            stage="blocked",
            reason=f"loss-memory gate blocked by pattern_id={pattern_ids}",
            killed_by="loss_memory",
            checks=checks,
        )

    return GateResult(
        ok=True,
        outcome="passed",
        stage="passed",
        reason="candidate passed every deterministic check",
        killed_by=None,
        checks=checks,
    )


def build_approval_card(card: Mapping[str, Any], result: GateResult) -> dict[str, Any]:
    """Build a paper approval card. Refuses unless the gate passed."""
    if not result.ok:
        raise ValueError("approval card refused: candidate did not pass the gate")
    return {
        "kind": "APPROVAL NEEDED",
        "mode": "paper",
        "candidate_id": card["candidate_id"],
        "idempotency_key": card["idempotency_key"],
        "candidate_kind": card["candidate_kind"],
        "asset": card["asset"],
        "venue": card["venue"],
        "direction": card["direction"],
        "thesis_summary": card["thesis_summary"],
        "devils_advocate_objection": card["devils_advocate"]["strongest_objection"],
        "rules_version": card["rules_version"],
        "checks": result.checks,
        "live_trading": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paper-only Candidate Card gate")
    parser.add_argument("--card", required=True, help="path to candidate card JSON")
    parser.add_argument("--recent-trades", help="optional JSON list of recent paper trades")
    parser.add_argument("--rules", help="optional JSON list of loss-memory rules")
    args = parser.parse_args(argv)
    card = json.loads(Path(args.card).read_text(encoding="utf-8"))
    recent = []
    rules = []
    if args.recent_trades:
        recent = json.loads(Path(args.recent_trades).read_text(encoding="utf-8"))
    if args.rules:
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8"))
    result = evaluate_card(card, recent_paper_trades=recent, loss_memory_rules=rules)
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())

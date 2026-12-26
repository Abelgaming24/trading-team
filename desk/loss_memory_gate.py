"""Paper-only loss-memory gate.

check(proposed_trade, recent_paper_trades, rules) -> (allowed, blocked_by)

The gate can only block. It never sizes a trade, never places an order, and
never talks to a wallet or exchange. Only rules with approved_by_bryan=true
are enforced. Unapproved proposals are ignored.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

RULES_PATH = Path(__file__).resolve().parents[1] / "rules" / "loss_memory.jsonl"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "rules" / "loss_memory.schema.json"


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _as_mapping(value: Any) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _approved(rule: Mapping[str, Any]) -> bool:
    return rule.get("approved_by_bryan") is True


def _asset_matches(rule_asset: Any, trade_asset: Any) -> bool:
    if not isinstance(trade_asset, str) or not trade_asset:
        return False
    if rule_asset in (None, "", "*"):
        return True
    return isinstance(rule_asset, str) and rule_asset.upper() == trade_asset.upper()


def _trade_closed_at(trade: Mapping[str, Any]) -> datetime | None:
    return _parse_ts(trade.get("closed_at") or trade.get("ts"))


def _is_stopped_loss(trade: Mapping[str, Any]) -> bool:
    if trade.get("stopped_out") is True:
        return True
    reason = str(trade.get("exit_reason") or "").strip().lower()
    if reason == "stop":
        pnl = trade.get("pnl")
        if pnl is None:
            return True
        return isinstance(pnl, (int, float)) and not isinstance(pnl, bool) and pnl < 0
    return False


def _is_loss(trade: Mapping[str, Any]) -> bool:
    pnl = trade.get("pnl")
    if isinstance(pnl, (int, float)) and not isinstance(pnl, bool):
        return pnl < 0
    return _is_stopped_loss(trade)


def _proposed_ts(proposed: Mapping[str, Any]) -> datetime | None:
    return _parse_ts(proposed.get("ts") or proposed.get("opened_at"))


def _matches_reentry_after_stop(
    trigger: Mapping[str, Any],
    proposed: Mapping[str, Any],
    recent: Sequence[Mapping[str, Any]],
) -> bool:
    within_hours = trigger.get("within_hours")
    if not isinstance(within_hours, (int, float)) or isinstance(within_hours, bool) or within_hours <= 0:
        return False
    if not _asset_matches(trigger.get("asset"), proposed.get("asset")):
        return False
    proposed_at = _proposed_ts(proposed)
    if proposed_at is None:
        return False
    window_sec = float(within_hours) * 3600.0
    for trade in recent:
        if not _asset_matches(proposed.get("asset"), trade.get("asset")):
            continue
        if not _is_stopped_loss(trade):
            continue
        closed_at = _trade_closed_at(trade)
        if closed_at is None:
            continue
        delta = (proposed_at - closed_at).total_seconds()
        if 0 <= delta <= window_sec:
            return True
    return False


def _matches_size_after_losses(
    trigger: Mapping[str, Any],
    proposed: Mapping[str, Any],
    recent: Sequence[Mapping[str, Any]],
) -> bool:
    losses_today = trigger.get("losses_today")
    max_pct = trigger.get("max_pct")
    size_pct = proposed.get("size_pct")
    if not isinstance(losses_today, int) or isinstance(losses_today, bool) or losses_today < 1:
        return False
    if not isinstance(max_pct, (int, float)) or isinstance(max_pct, bool) or max_pct <= 0:
        return False
    if not isinstance(size_pct, (int, float)) or isinstance(size_pct, bool):
        return False
    proposed_at = _proposed_ts(proposed)
    if proposed_at is None:
        return False
    day = proposed_at.date()
    loss_count = 0
    for trade in recent:
        closed_at = _trade_closed_at(trade)
        if closed_at is None or closed_at.date() != day:
            continue
        if _is_loss(trade):
            loss_count += 1
    return loss_count >= losses_today and float(size_pct) > float(max_pct)


def _rule_matches(
    rule: Mapping[str, Any],
    proposed: Mapping[str, Any],
    recent: Sequence[Mapping[str, Any]],
) -> bool:
    trigger = _as_mapping(rule.get("trigger"))
    if trigger is None:
        return False
    kind = trigger.get("type")
    if kind == "reentry_after_stop":
        return _matches_reentry_after_stop(trigger, proposed, recent)
    if kind == "size_above_fixed_pct_after_losses":
        return _matches_size_after_losses(trigger, proposed, recent)
    return False


def check(
    proposed_trade: Mapping[str, Any],
    recent_paper_trades: Sequence[Mapping[str, Any]],
    rules: Sequence[Mapping[str, Any]],
) -> tuple[bool, list[str]]:
    """Return (allowed, blocked_by pattern ids). Never mutates size or executes."""
    blocked_by: list[str] = []
    recent = [t for t in recent_paper_trades if isinstance(t, Mapping)]
    for rule in rules:
        if not isinstance(rule, Mapping) or not _approved(rule):
            continue
        pattern_id = rule.get("pattern_id")
        if not isinstance(pattern_id, str) or not pattern_id:
            continue
        if _rule_matches(rule, proposed_trade, recent):
            blocked_by.append(pattern_id)
    return (len(blocked_by) == 0, blocked_by)


def missed_setup_record(
    proposed_trade: Mapping[str, Any],
    blocked_by: Sequence[str],
) -> dict[str, Any]:
    """Build a missed-setup journal record for a loss-memory block."""
    pattern_ids = ", ".join(blocked_by)
    ts = proposed_trade.get("ts") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "setup_id": str(proposed_trade.get("setup_id") or proposed_trade.get("trade_id") or "unknown"),
        "ts": str(ts),
        "asset": str(proposed_trade.get("asset") or ""),
        "side": str(proposed_trade.get("side") or "long"),
        "ask": proposed_trade.get("ask"),
        "entry": proposed_trade.get("entry"),
        "stop": proposed_trade.get("stop"),
        "target": proposed_trade.get("target"),
        "R": proposed_trade.get("R"),
        "max_entry": proposed_trade.get("max_entry"),
        "killed_by": "loss_memory",
        "reason": f"loss-memory gate blocked by pattern_id={pattern_ids}",
    }


def load_rules(path: Path | None = None) -> list[dict[str, Any]]:
    rules_path = path or RULES_PATH
    if not rules_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    with rules_path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            text = line.strip()
            if not text:
                continue
            obj = json.loads(text)
            if not isinstance(obj, dict):
                raise ValueError(f"{rules_path}:{line_no}: each line must be a JSON object")
            records.append(obj)
    return records


def iter_approved(rules: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [rule for rule in rules if isinstance(rule, Mapping) and _approved(rule)]

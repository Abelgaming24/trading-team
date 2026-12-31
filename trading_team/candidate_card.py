"""Stdlib validator for Candidate Card JSON.

Style matches trading_team/journal.py: return a list of problems, empty means
the card matches the schema. Deterministic trade math lives in the gate, not
here. This module only checks shape, required fields, and CVD exclusion.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from trading_team.desk_limits import allowed_assets, load_limits, rules_version

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "paper-desk"
    / "journal"
    / "candidate_card.schema.json"
)

REQUIRED_FIELDS = (
    "candidate_id",
    "idempotency_key",
    "candidate_kind",
    "rules_version",
    "asset",
    "venue",
    "direction",
    "observed_trigger",
    "packet_sources",
    "thesis_summary",
    "devils_advocate",
    "unresolved_fields",
    "blocking_conditions",
    "evaluated_at",
)

TRADE_REQUIRED_FIELDS = (
    "entry",
    "stop",
    "target",
    "R",
    "cost",
    "max_entry",
    "size_pct",
    "paper_equity_usd",
    "risk_budget",
    "leverage",
    "ltv",
)

ALLOWED_TOP_LEVEL = {
    "candidate_id",
    "idempotency_key",
    "candidate_kind",
    "rules_version",
    "asset",
    "venue",
    "direction",
    "observed_trigger",
    "packet_sources",
    "thesis_summary",
    "devils_advocate",
    "unresolved_fields",
    "blocking_conditions",
    "evaluated_at",
    "entry",
    "ask",
    "bid",
    "stop",
    "target",
    "R",
    "cost",
    "max_entry",
    "size_pct",
    "paper_equity_usd",
    "risk_budget",
    "leverage",
    "ltv",
    "claimed_max_entry",
    "claimed_loss_memory_allowed",
    "model_id",
    "notes",
}

TRIGGER_KEYS = {"name", "family", "observed_at", "detail"}
PACKET_KEYS = {"name", "observed_at"}
DA_KEYS = {"strongest_objection", "blocks"}
RISK_KEYS = {"max_loss_usd", "proposed_risk_usd"}


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_ts(value: Any) -> datetime | None:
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


def _contains_excluded_token(text: str, tokens: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(token in lowered for token in tokens)


def _walk_strings(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            found.append(str(key))
            found.extend(_walk_strings(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_walk_strings(item))
    return found


def excluded_tokens(limits: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    data = limits if limits is not None else load_limits()
    raw = data.get("excluded_signal_tokens") or ["cvd"]
    return tuple(str(item).lower() for item in raw)


def validate_card(
    card: Mapping[str, Any],
    *,
    limits: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return schema problems. Empty list means the card is well-formed."""
    errors: list[str] = []
    if not isinstance(card, Mapping):
        return ["card must be a JSON object"]

    data = dict(limits) if limits is not None else load_limits()
    assets = allowed_assets(data)
    venues = tuple(data.get("venues") or ())
    directions = tuple(data.get("directions") or ("long", "short"))
    kinds = tuple(data.get("candidate_kinds") or ("trade", "model"))
    tokens = excluded_tokens(data)
    expected_version = rules_version(data)

    for key in REQUIRED_FIELDS:
        if key not in card:
            errors.append(f"missing required field: {key}")

    extra = [key for key in card.keys() if key not in ALLOWED_TOP_LEVEL]
    for key in extra:
        errors.append(f"unknown field: {key}")

    for blob in _walk_strings(card):
        if _contains_excluded_token(blob, tokens):
            errors.append("CVD and other excluded signal tokens are not allowed on a candidate card")
            break

    if "candidate_id" in card and not _nonempty_str(card["candidate_id"]):
        errors.append("candidate_id must be a non-empty string")
    if "idempotency_key" in card and not _nonempty_str(card["idempotency_key"]):
        errors.append("idempotency_key must be a non-empty string")
    if "candidate_kind" in card and card["candidate_kind"] not in kinds:
        errors.append(f"candidate_kind must be one of {kinds}")
    if "rules_version" in card:
        if not _nonempty_str(card["rules_version"]):
            errors.append("rules_version must be a non-empty string")
        elif card["rules_version"] != expected_version:
            errors.append(
                f"rules_version {card['rules_version']!r} does not match desk stamp {expected_version!r}"
            )
    if "asset" in card:
        asset = card["asset"]
        if not _nonempty_str(asset):
            errors.append("asset must be a non-empty string")
        elif str(asset).upper() not in assets:
            errors.append(f"asset must be one of {assets}")
    if "venue" in card and card["venue"] not in venues:
        errors.append(f"venue must be one of {venues}")
    if "direction" in card and card["direction"] not in directions:
        errors.append(f"direction must be one of {directions}")
    if "thesis_summary" in card and not _nonempty_str(card["thesis_summary"]):
        errors.append("thesis_summary must be a non-empty string")
    if "evaluated_at" in card and parse_ts(card["evaluated_at"]) is None:
        errors.append("evaluated_at must be an ISO-8601 timestamp")

    trigger = card.get("observed_trigger")
    if "observed_trigger" in card:
        if not isinstance(trigger, Mapping):
            errors.append("observed_trigger must be an object")
        else:
            for key in trigger:
                if key not in TRIGGER_KEYS:
                    errors.append(f"observed_trigger unknown field: {key}")
            if not _nonempty_str(trigger.get("name")):
                errors.append("observed_trigger.name must be a non-empty string")
            if not _nonempty_str(trigger.get("family")):
                errors.append("observed_trigger.family must be a non-empty string")
            if parse_ts(trigger.get("observed_at")) is None:
                errors.append("observed_trigger.observed_at must be an ISO-8601 timestamp")
            if "detail" in trigger and not isinstance(trigger.get("detail"), str):
                errors.append("observed_trigger.detail must be a string")

    sources = card.get("packet_sources")
    if "packet_sources" in card:
        if not isinstance(sources, list) or not sources:
            errors.append("packet_sources must be a non-empty list")
        else:
            for idx, source in enumerate(sources):
                if not isinstance(source, Mapping):
                    errors.append(f"packet_sources[{idx}] must be an object")
                    continue
                for key in source:
                    if key not in PACKET_KEYS:
                        errors.append(f"packet_sources[{idx}] unknown field: {key}")
                if not _nonempty_str(source.get("name")):
                    errors.append(f"packet_sources[{idx}].name must be a non-empty string")
                if parse_ts(source.get("observed_at")) is None:
                    errors.append(f"packet_sources[{idx}].observed_at must be an ISO-8601 timestamp")

    advocate = card.get("devils_advocate")
    if "devils_advocate" in card:
        if not isinstance(advocate, Mapping):
            errors.append("devils_advocate must be an object")
        else:
            for key in advocate:
                if key not in DA_KEYS:
                    errors.append(f"devils_advocate unknown field: {key}")
            objection = advocate.get("strongest_objection")
            if not _nonempty_str(objection):
                errors.append("devils_advocate.strongest_objection must be a non-empty string")
            if not isinstance(advocate.get("blocks"), bool):
                errors.append("devils_advocate.blocks must be a boolean")

    for list_key in ("unresolved_fields", "blocking_conditions"):
        if list_key in card:
            value = card[list_key]
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                errors.append(f"{list_key} must be a list of strings")

    kind = card.get("candidate_kind")
    if kind == "trade":
        for key in TRADE_REQUIRED_FIELDS:
            if key not in card:
                errors.append(f"missing required trade field: {key}")
        direction = card.get("direction")
        if direction == "long" and "ask" not in card:
            errors.append("missing required trade field: ask")
        if direction == "short" and "bid" not in card:
            errors.append("missing required trade field: bid")
        for key in (
            "entry",
            "ask",
            "bid",
            "stop",
            "target",
            "R",
            "cost",
            "max_entry",
            "size_pct",
            "paper_equity_usd",
            "leverage",
            "ltv",
            "claimed_max_entry",
        ):
            if key in card and card[key] is not None and not _is_number(card[key]):
                errors.append(f"{key} must be a number")
        budget = card.get("risk_budget")
        if "risk_budget" in card:
            if not isinstance(budget, Mapping):
                errors.append("risk_budget must be an object")
            else:
                for key in budget:
                    if key not in RISK_KEYS:
                        errors.append(f"risk_budget unknown field: {key}")
                for key in ("max_loss_usd", "proposed_risk_usd"):
                    if key not in budget:
                        errors.append(f"risk_budget missing {key}")
                    elif not _is_number(budget[key]):
                        errors.append(f"risk_budget.{key} must be a number")
        if "claimed_loss_memory_allowed" in card and not isinstance(
            card["claimed_loss_memory_allowed"], bool
        ):
            errors.append("claimed_loss_memory_allowed must be a boolean")
    elif kind == "model":
        if "model_id" in card and not _nonempty_str(card.get("model_id")):
            errors.append("model_id must be a non-empty string when present")

    if "notes" in card and not isinstance(card["notes"], str):
        errors.append("notes must be a string")
    return errors

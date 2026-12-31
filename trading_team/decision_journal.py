"""Append-only decision journal for paper-desk/journal/decision_journal.jsonl.

Every evaluated candidate is written as one JSON line. Follow-up outcomes are
new lines, never in-place edits. Missed setups stay in missed_setups.jsonl and
are linked by decision_id.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from trading_team.journal import iter_jsonl, validate_record
from trading_team.paths import decision_journal_path, missed_setups_path

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "paper-desk"
    / "journal"
    / "decision_journal.schema.json"
)

EVENTS = ("evaluated", "paper_filled", "followup_24h", "recovered")
OUTCOMES = (
    "passed",
    "paper_filled",
    "blocked_risk",
    "blocked_max_entry",
    "blocked_loss_memory",
    "rejected_devils_advocate",
    "rejected_schema",
    "followup_recorded",
    "recovered",
)
HIT_FIRST = ("target", "stop")
REQUIRED_FIELDS = (
    "seq",
    "event",
    "decision_id",
    "candidate_id",
    "idempotency_key",
    "ts",
    "rules_version",
    "outcome",
    "stage",
)
ALLOWED_FIELDS = {
    "seq",
    "event",
    "decision_id",
    "candidate_id",
    "idempotency_key",
    "ts",
    "rules_version",
    "outcome",
    "stage",
    "candidate_kind",
    "asset",
    "venue",
    "direction",
    "reason",
    "killed_by",
    "missed_setup_id",
    "checks",
    "followup_24h",
    "paper_fill",
}


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_decision(record: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(record, Mapping):
        return ["record must be a JSON object"]
    for key in REQUIRED_FIELDS:
        if key not in record:
            errors.append(f"missing required field: {key}")
    extra = [key for key in record.keys() if key not in ALLOWED_FIELDS]
    for key in extra:
        errors.append(f"unknown field: {key}")
    seq = record.get("seq")
    if "seq" in record and (not isinstance(seq, int) or isinstance(seq, bool) or seq < 1):
        errors.append("seq must be an integer >= 1")
    if "event" in record and record["event"] not in EVENTS:
        errors.append(f"event must be one of {EVENTS}")
    if "outcome" in record and record["outcome"] not in OUTCOMES:
        errors.append(f"outcome must be one of {OUTCOMES}")
    for key in (
        "decision_id",
        "candidate_id",
        "idempotency_key",
        "ts",
        "rules_version",
        "stage",
    ):
        if key in record and (not isinstance(record[key], str) or not record[key].strip()):
            errors.append(f"{key} must be a non-empty string")
    if "reason" in record and not isinstance(record["reason"], str):
        errors.append("reason must be a string")
    follow = record.get("followup_24h")
    if follow is not None:
        if not isinstance(follow, Mapping):
            errors.append("followup_24h must be an object")
        else:
            for key in ("high", "low", "hindsight_R"):
                if key in follow and not _is_number(follow[key]):
                    errors.append(f"followup_24h.{key} must be a number")
            hit = follow.get("which_hit_first")
            if hit is not None and hit not in HIT_FIRST:
                errors.append("followup_24h.which_hit_first must be target, stop, or null")
            verdict = follow.get("verdict")
            if verdict is not None and not isinstance(verdict, str):
                errors.append("followup_24h.verdict must be a string")
    return errors


def read_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return list(iter_jsonl(path))


def next_seq(path: Path) -> int:
    records = read_records(path)
    if not records:
        return 1
    last = records[-1].get("seq")
    if not isinstance(last, int) or isinstance(last, bool):
        raise ValueError(f"{path}: last record is missing a valid seq")
    return last + 1


def append_record(path: Path, record: Mapping[str, Any]) -> dict[str, Any]:
    """Append one validated JSON line. Never rewrites earlier lines."""
    payload = dict(record)
    errors = validate_decision(payload)
    if errors:
        raise ValueError("decision journal record failed validation: " + "; ".join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_records(path)
    expected = 1 if not existing else int(existing[-1]["seq"]) + 1
    if payload["seq"] != expected:
        raise ValueError(f"seq must be {expected}, got {payload['seq']}")
    line = json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return payload


def append_missed_setup(path: Path, record: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(record)
    errors = validate_record(payload)
    if errors:
        raise ValueError("missed setup record failed validation: " + "; ".join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return payload


def check_append_integrity(path: Path) -> list[str]:
    """Return problems with seq order, JSON shape, or a truncated last line."""
    problems: list[str] = []
    if not path.is_file():
        return problems
    raw = path.read_bytes()
    if raw and not raw.endswith(b"\n"):
        problems.append("journal does not end with a newline; last write may be truncated")
    try:
        records = read_records(path)
    except ValueError as exc:
        return [str(exc)]
    expected = 1
    seen_eval: set[str] = set()
    for record in records:
        problems.extend(validate_decision(record))
        seq = record.get("seq")
        if seq != expected:
            problems.append(f"seq {seq!r} is out of order; expected {expected}")
        expected += 1
        if record.get("event") == "evaluated":
            key = str(record.get("idempotency_key"))
            if key in seen_eval:
                problems.append(f"duplicate evaluated event for idempotency_key={key}")
            seen_eval.add(key)
    return problems


def events_for_key(records: Iterable[Mapping[str, Any]], idempotency_key: str) -> list[dict[str, Any]]:
    return [dict(item) for item in records if item.get("idempotency_key") == idempotency_key]


def latest_evaluation(records: Iterable[Mapping[str, Any]], idempotency_key: str) -> dict[str, Any] | None:
    found = None
    for item in records:
        if item.get("idempotency_key") == idempotency_key and item.get("event") == "evaluated":
            found = dict(item)
    return found


def audit_recent_decisions(
    n: int = 30,
    *,
    journal_path: Path | None = None,
    missed_path: Path | None = None,
) -> dict[str, Any]:
    """Join the last n evaluated candidates with follow-ups and missed setups."""
    decisions = read_records(journal_path or decision_journal_path())
    missed = []
    missed_file = missed_path or missed_setups_path()
    if missed_file.is_file():
        missed = list(iter_jsonl(missed_file))
    evaluated = [row for row in decisions if row.get("event") == "evaluated"]
    window = evaluated[-n:]
    followups = {
        row.get("decision_id"): row.get("followup_24h")
        for row in decisions
        if row.get("event") == "followup_24h"
    }
    missed_by_id = {
        row.get("decision_id"): row
        for row in missed
        if isinstance(row.get("decision_id"), str)
    }
    counts: dict[str, int] = {}
    joined: list[dict[str, Any]] = []
    for row in window:
        outcome = str(row.get("outcome"))
        counts[outcome] = counts.get(outcome, 0) + 1
        decision_id = row.get("decision_id")
        joined.append(
            {
                "decision_id": decision_id,
                "candidate_id": row.get("candidate_id"),
                "outcome": outcome,
                "rules_version": row.get("rules_version"),
                "followup_24h": followups.get(decision_id),
                "missed_setup": missed_by_id.get(decision_id),
            }
        )
    return {
        "window": len(window),
        "requested": n,
        "counts": counts,
        "rows": joined,
    }

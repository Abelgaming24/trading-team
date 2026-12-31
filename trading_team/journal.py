"""Placeholder journal schema for paper-desk/journal/missed_setups.jsonl.

Matches docs/MAX_ENTRY_AND_JOURNAL.md. Validation uses the standard library
so CI does not need extra packages.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

KILLED_BY = (
    "gate",
    "devils_advocate",
    "max_entry",
    "batch_rejected",
    "batch_expired",
    "hard_rule",
    "loss_memory",
)
SIDES = ("long", "short")
HIT_FIRST = ("target", "stop")

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "paper-desk"
    / "journal"
    / "missed_setups.schema.json"
)

REQUIRED_FIELDS = (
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
)


@dataclass
class FollowUp24h:
    high: float
    low: float
    which_hit_first: Optional[str]
    hindsight_R: float
    verdict: str


@dataclass
class MissedSetup:
    setup_id: str
    ts: str
    asset: str
    side: str
    ask: float
    entry: Optional[float]
    stop: float
    target: float
    R: float
    max_entry: float
    killed_by: str
    reason: str
    followup_24h: Optional[FollowUp24h] = field(default=None)

    def to_json_line(self) -> str:
        payload = asdict(self)
        if payload["followup_24h"] is None:
            del payload["followup_24h"]
        return json.dumps(payload, separators=(",", ":"))


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_record(record: Mapping[str, Any]) -> list[str]:
    """Return a list of problems; empty means the record matches the schema."""
    errors: list[str] = []
    if not isinstance(record, Mapping):
        return ["record must be a JSON object"]

    for key in REQUIRED_FIELDS:
        if key not in record:
            errors.append(f"missing required field: {key}")

    if "setup_id" in record and not isinstance(record["setup_id"], str):
        errors.append("setup_id must be a string")
    if "ts" in record and not isinstance(record["ts"], str):
        errors.append("ts must be a string")
    if "asset" in record and not isinstance(record["asset"], str):
        errors.append("asset must be a string")
    if "side" in record and record["side"] not in SIDES:
        errors.append("side must be 'long' or 'short'")
    if "killed_by" in record and record["killed_by"] not in KILLED_BY:
        errors.append(f"killed_by must be one of {KILLED_BY}")
    if "reason" in record and not isinstance(record["reason"], str):
        errors.append("reason must be a string")

    for key in ("ask", "stop", "target", "R", "max_entry"):
        if key in record and not _is_number(record[key]):
            errors.append(f"{key} must be a number")
    if "entry" in record and record["entry"] is not None and not _is_number(record["entry"]):
        errors.append("entry must be a number or null")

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


def iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON ({exc})") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"{path}:{line_no}: each line must be a JSON object")
            yield obj

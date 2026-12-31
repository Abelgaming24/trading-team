"""Fail-closed stage transitions for a paper candidate.

Only the allowlisted edges below are legal. Skipped, reversed, or unknown
stages are rejected. The machine never places an order.
"""
from __future__ import annotations

from typing import Iterable

STAGES = (
    "proposed",
    "schema_validated",
    "checks_complete",
    "approval_card_ready",
    "paper_filled",
    "blocked",
    "rejected",
    "passed",
    "followup_recorded",
)

ALLOWED_TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("proposed", "schema_validated"),
        ("proposed", "rejected"),
        ("schema_validated", "checks_complete"),
        ("schema_validated", "rejected"),
        ("checks_complete", "approval_card_ready"),
        ("checks_complete", "blocked"),
        ("checks_complete", "rejected"),
        ("approval_card_ready", "paper_filled"),
        ("approval_card_ready", "passed"),
        ("paper_filled", "followup_recorded"),
        ("blocked", "followup_recorded"),
        ("rejected", "followup_recorded"),
        ("passed", "followup_recorded"),
        ("approval_card_ready", "followup_recorded"),
    }
)

TERMINAL_STAGES = frozenset({"followup_recorded"})


class StageError(ValueError):
    """Raised when a transition is not on the allowlist."""


def is_allowed(current: str, nxt: str) -> bool:
    return (current, nxt) in ALLOWED_TRANSITIONS


def transition(current: str, nxt: str) -> str:
    if current not in STAGES:
        raise StageError(f"unknown current stage: {current}")
    if nxt not in STAGES:
        raise StageError(f"unknown next stage: {nxt}")
    if current in TERMINAL_STAGES:
        raise StageError(f"stage {current} is terminal")
    if not is_allowed(current, nxt):
        raise StageError(f"transition {current} -> {nxt} is not allowed")
    return nxt


def replay(stages: Iterable[str]) -> str:
    """Replay a stage history. The first stage must be proposed."""
    history = list(stages)
    if not history:
        raise StageError("stage history is empty")
    if history[0] != "proposed":
        raise StageError("stage history must start at proposed")
    current = history[0]
    for nxt in history[1:]:
        current = transition(current, nxt)
    return current

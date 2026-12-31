"""Load this desk's own paper limits and rules_version stamp.

Values live in rules/desk_limits.json. Asset list and packet staleness can be
overridden with environment variables so the same gate can run on any machine.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from trading_team.paths import repo_root

LIMITS_PATH = repo_root() / "rules" / "desk_limits.json"


def limits_path() -> Path:
    override = os.environ.get("DESK_LIMITS_PATH")
    if override:
        return Path(override).expanduser()
    return repo_root() / "rules" / "desk_limits.json"


def load_limits(path: Path | None = None) -> dict[str, Any]:
    target = path or limits_path()
    with target.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{target}: desk limits must be a JSON object")
    return data


def rules_version(limits: dict[str, Any] | None = None) -> str:
    data = limits if limits is not None else load_limits()
    version = data.get("rules_version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("desk limits missing rules_version")
    return version.strip()


def allowed_assets(limits: dict[str, Any] | None = None) -> tuple[str, ...]:
    env = os.environ.get("CANDIDATE_ASSETS", "").strip()
    if env:
        assets = tuple(part.strip().upper() for part in env.split(",") if part.strip())
        if not assets:
            raise ValueError("CANDIDATE_ASSETS is set but empty")
        return assets
    data = limits if limits is not None else load_limits()
    raw = data.get("assets")
    if not isinstance(raw, list) or not raw:
        raise ValueError("desk limits missing assets list")
    return tuple(str(item).upper() for item in raw)


def packet_staleness_seconds(limits: dict[str, Any] | None = None) -> int:
    env = os.environ.get("PACKET_STALENESS_SECONDS", "").strip()
    if env:
        value = int(env)
        if value <= 0:
            raise ValueError("PACKET_STALENESS_SECONDS must be positive")
        return value
    data = limits if limits is not None else load_limits()
    value = data.get("packet_staleness_seconds")
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError("desk limits missing packet_staleness_seconds")
    return value

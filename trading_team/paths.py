"""Configurable filesystem locations for the paper/backtest desk.

Defaults are relative to the repository root. Override with environment
variables so the same scripts can run on any machine without hardcoded
box paths.
"""
from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    env = os.environ.get("TRADING_TEAM_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def env_path(name: str, default: Path | str) -> Path:
    raw = os.environ.get(name)
    if raw:
        return Path(raw).expanduser()
    return Path(default)


def rdr_dir() -> Path:
    return env_path("RDR_DIR", repo_root() / "data" / "rdr")


def rdr_buckets_dir(asset: str = "BTC") -> Path:
    explicit = os.environ.get("RDR_BUCKETS_DIR")
    if explicit:
        return Path(explicit).expanduser()
    base = rdr_dir()
    if asset.upper() == "BTC":
        return base / "buckets"
    return base / f"buckets_{asset.lower()}"


def rdr_tmp_dir() -> Path:
    return env_path("RDR_TMP_DIR", Path("/tmp/rdr_dl"))


def monitor_dir() -> Path:
    return env_path("MONITOR_DIR", repo_root() / "monitor")


def cryptogamma_token_file() -> Path:
    return env_path(
        "CRYPTOGAMMA_TOKEN_FILE",
        repo_root() / "secrets" / "cryptogamma_token",
    )


def packet_state_dir() -> Path:
    return env_path("PACKET_STATE_DIR", repo_root() / "data" / "packet-state")


def journal_dir() -> Path:
    return env_path("JOURNAL_DIR", repo_root() / "paper-desk" / "journal")


def decision_journal_path() -> Path:
    return env_path("DECISION_JOURNAL_PATH", journal_dir() / "decision_journal.jsonl")


def missed_setups_path() -> Path:
    return env_path("MISSED_SETUPS_PATH", journal_dir() / "missed_setups.jsonl")


def paper_state_dir() -> Path:
    return env_path("PAPER_STATE_DIR", repo_root() / "paper-desk" / "state")


def paper_fills_path() -> Path:
    return env_path("PAPER_FILLS_PATH", paper_state_dir() / "paper_fills.jsonl")


def load_cryptogamma_token() -> str:
    """Read the CryptoGamma token from env or a gitignored local file.

    Never logs or returns a placeholder that could be mistaken for a real token.
    """
    env_tok = os.environ.get("CRYPTOGAMMA_TOKEN", "").strip()
    if env_tok:
        return env_tok
    path = cryptogamma_token_file()
    if not path.is_file():
        raise FileNotFoundError(
            "CryptoGamma token not found. Set CRYPTOGAMMA_TOKEN or "
            "CRYPTOGAMMA_TOKEN_FILE, or create the gitignored file "
            f"{path}."
        )
    return path.read_text(encoding="utf-8").strip()

#!/usr/bin/env python3
"""CI guard: no hardcoded box paths or secret-looking files in the tree."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "data"}
FORBIDDEN_SNIPPETS = (
    "/workspace/btc-sol-backtest",
    "/workspace/paper-desk",
    "/workspace/btc-gex",
    "/workspace/btc-gex/.cryptogamma_token",
)
FORBIDDEN_NAMES = {
    ".cryptogamma_token",
    "cryptogamma_token",
}
TEXT_SUFFIXES = {".py", ".mjs", ".sh", ".md", ".html", ".json", ".jsonl", ".yml", ".yaml", ".txt", ".bat", ".example"}


def iter_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


def main() -> int:
    problems: list[str] = []
    for path in iter_files():
        rel = path.relative_to(ROOT).as_posix()
        if path.name in FORBIDDEN_NAMES and rel != "secrets/README.md":
            problems.append(f"secret-looking file committed: {rel}")
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {".gitignore", ".env.example"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if rel == "tests/check_repo_hygiene.py":
            continue
        for snippet in FORBIDDEN_SNIPPETS:
            if snippet in text:
                problems.append(f"{rel} still contains hardcoded path {snippet}")
        if "BEGIN " in text and "PRIVATE KEY" in text:
            problems.append(f"{rel} looks like it contains a private key")
    if problems:
        print("hygiene check failed:")
        for item in problems:
            print(" -", item)
        return 1
    print("hygiene check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

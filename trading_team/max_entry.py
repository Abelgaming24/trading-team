"""Max-entry calculator from docs/MAX_ENTRY_AND_JOURNAL.md.

Long:  E_max = (T + R*S) / ((1 + R) * (1 + c)), rounded DOWN to the cent.
Short: E_min = (T + R*S) / ((1 + R) * (1 - c)), rounded UP to the cent.

T is the target, S the stop, R the minimum reward:risk (default 2.0),
and c the round-trip cost fraction (default 0.15%).
"""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from typing import Union

Number = Union[Decimal, int, float, str]

DEFAULT_R = Decimal("2.0")
DEFAULT_C = Decimal("0.0015")
CENT = Decimal("0.01")


def _dec(value: Number) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _validate(T: Decimal, S: Decimal, R: Decimal, c: Decimal, *, short: bool) -> None:
    if T <= 0 or S <= 0:
        raise ValueError("target T and stop S must be positive")
    if R <= 0:
        raise ValueError("reward:risk R must be positive")
    if c < 0:
        raise ValueError("cost fraction c must be >= 0")
    if short and c >= 1:
        raise ValueError("cost fraction c must be < 1 for a short")


def max_entry_long(
    T: Number,
    S: Number,
    R: Number = DEFAULT_R,
    c: Number = DEFAULT_C,
) -> Decimal:
    """Highest long entry that still clears R after round-trip cost c."""
    Td, Sd, Rd, cd = _dec(T), _dec(S), _dec(R), _dec(c)
    _validate(Td, Sd, Rd, cd, short=False)
    raw = (Td + Rd * Sd) / ((1 + Rd) * (1 + cd))
    return raw.quantize(CENT, rounding=ROUND_DOWN)


def min_entry_short(
    T: Number,
    S: Number,
    R: Number = DEFAULT_R,
    c: Number = DEFAULT_C,
) -> Decimal:
    """Lowest short entry that still clears R after round-trip cost c."""
    Td, Sd, Rd, cd = _dec(T), _dec(S), _dec(R), _dec(c)
    _validate(Td, Sd, Rd, cd, short=True)
    raw = (Td + Rd * Sd) / ((1 + Rd) * (1 - cd))
    return raw.quantize(CENT, rounding=ROUND_UP)


def entry_too_expensive(side: str, price: Number, limit: Number) -> bool:
    """True when a long ask is above E_max or a short bid is below E_min."""
    px, lim = _dec(price), _dec(limit)
    side_n = side.strip().lower()
    if side_n == "long":
        return px > lim
    if side_n == "short":
        return px < lim
    raise ValueError("side must be 'long' or 'short'")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Paper-desk max-entry calculator")
    ap.add_argument("--side", choices=("long", "short"), required=True)
    ap.add_argument("--target", required=True, help="T")
    ap.add_argument("--stop", required=True, help="S")
    ap.add_argument("--r", default=str(DEFAULT_R), help="minimum reward:risk R")
    ap.add_argument("--cost", default=str(DEFAULT_C), help="round-trip cost fraction c")
    ap.add_argument("--price", help="current ask (long) or bid (short)")
    args = ap.parse_args(argv)

    if args.side == "long":
        limit = max_entry_long(args.target, args.stop, args.r, args.cost)
        label = "E_max"
    else:
        limit = min_entry_short(args.target, args.stop, args.r, args.cost)
        label = "E_min"

    print(f"{label}={limit}")
    if args.price is not None and entry_too_expensive(args.side, args.price, limit):
        print("ENTRY TOO EXPENSIVE — PASS")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

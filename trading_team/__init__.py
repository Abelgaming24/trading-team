"""Paper-trading helpers for the trading-team desk. No live execution."""

__all__ = ["max_entry_long", "min_entry_short"]


def __getattr__(name):
    if name in __all__:
        from trading_team.max_entry import max_entry_long, min_entry_short

        return {"max_entry_long": max_entry_long, "min_entry_short": min_entry_short}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

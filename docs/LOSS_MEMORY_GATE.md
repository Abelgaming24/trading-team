# Loss-memory gate (paper only)

The loss-memory gate remembers repeated paper losses from this desk and can veto a later paper setup. It cannot size a trade, place an order, or touch a wallet.

## Files

- `rules/loss_memory.jsonl` — one JSON object per pattern. The committed file starts empty.
- `rules/loss_memory.schema.json` — record schema.
- `desk/loss_memory_gate.py` — `check(proposed_trade, recent_paper_trades, rules) -> (allowed, blocked_by)`.

## Record fields

Each line has `pattern_id`, `rule` (plain English), `trigger` (structured condition), `source_trade_ids` (paper trade ids), `added_on`, and `approved_by_bryan`.

Supported triggers:

- `{ "type": "reentry_after_stop", "asset": "BTC", "within_hours": 4 }` — block a new paper entry on that asset if a stopped-out paper loss closed within N hours.
- `{ "type": "size_above_fixed_pct_after_losses", "losses_today": 2, "max_pct": 5 }` — block a proposed `size_pct` above the cap after that many paper losses already closed today.

## How a pattern is added

1. Propose a pattern only from this desk's own repeated paper losses. Do not import patterns, thresholds, or code from outside articles, posts, or repositories.
2. Write the proposal with `approved_by_bryan: false` and the paper `source_trade_ids` that motivated it.
3. Bryan reviews the proposal. Only after he sets `approved_by_bryan: true` does the gate enforce it.
4. Unapproved records stay in the file for review and are ignored by `check()`.

## When a setup is blocked

The gate returns `allowed=false` and the matching `pattern_id` values. The desk logs a missed-setup journal line with `killed_by="loss_memory"` and the pattern id in `reason`. Risk & Exit can still veto; this gate never opens or resizes a trade.

The Candidate Card gate calls `check()` and records the result. It does not change loss-memory matching, approval, or block-only behavior.

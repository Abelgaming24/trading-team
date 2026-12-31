# Max-entry calculator and missed-setup journal (draft)
Long: E_max = (T + R*S) / ((1 + R)(1 + c)), round DOWN to the cent.
Short: E_min = (T + R*S) / ((1 + R)(1 - c)), round UP.
T target, S stop, R minimum reward:risk (default 2.0), c round-trip cost fraction (fees + conservative slippage, default max(0.15%, volume-implied); optional Kamino borrow-cost cushion).
Example: T=70, S=58, R=2, c=0.30% -> E_max = 61.81 (2.00R net).
If current ask > E_max: card shows "ENTRY TOO EXPENSIVE — PASS", no Approve button, logged to journal.

Journal: paper-desk/journal/missed_setups.jsonl, one JSON line per skipped/killed setup:
setup_id, ts, asset, side, ask, entry, stop, target, R, max_entry, killed_by (gate | devils_advocate | max_entry | batch_rejected | batch_expired | hard_rule | loss_memory), reason.
24h follow-up (event-driven): high, low, which hit first (target/stop), hindsight R, verdict "pass was right" / "pass cost X R".
Weekly totals by kill reason; rule changes need Bryan's approval. Devil's Advocate has read-only access.

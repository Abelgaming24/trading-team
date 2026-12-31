# Candidate Card gate and decision journal

Paper and backtest only. The gate never signs, broadcasts, or places a live order.

Every proposed paper trade or new model candidate must pass `desk/candidate_card_gate.py` before paper execution or approval-card generation. Checks are schema rules and deterministic math. A later narrative cannot override a reject or a block.

## Candidate Card

Schema: `paper-desk/journal/candidate_card.schema.json`.
Stdlib validator: `trading_team/candidate_card.py`.
Executable gate: `desk/candidate_card_gate.py`.

A card must carry:

- `asset` (default allowlist BTC / ETH / SOL; override with `CANDIDATE_ASSETS`)
- `venue` (`coinbase_advanced`, `coinbase_advanced_us_perp`, or `kamino`)
- `direction`, observed trigger, and packet source timestamps
- `thesis_summary` and a non-empty devil's-advocate strongest objection
- explicit `unresolved_fields` and `blocking_conditions` lists
- `rules_version` matching `rules/desk_limits.json`

Trade cards also carry max-entry inputs, a hard risk budget, leverage, and LTV.

Hard rejects and blocks:

- missing or unknown fields, empty objection, CVD (or any token listed in `excluded_signal_tokens`)
- packet or trigger timestamps older than the staleness cutoff (default 3600 seconds)
- non-empty `unresolved_fields` or `blocking_conditions`
- devil's-advocate `blocks: true`
- max-entry calculator mismatch or entry too expensive (`trading_team/max_entry.py`)
- proposed risk above the card budget or the desk cap
- leverage outside the permanent 1.0x–1.5x ceiling
- leverage above the hard 2.0x cap, or LTV above 50%
- loss-memory veto from `desk/loss_memory_gate.py` (that module is unchanged)

Desk limits live in `rules/desk_limits.json`. They are this desk's own paper numbers.

## Decision journal

Runtime file: `paper-desk/journal/decision_journal.jsonl` (gitignored, append-only).

Each evaluated candidate writes one line with `rules_version` and an outcome:

- `passed`
- `paper_filled` (later event)
- `blocked_risk` / `blocked_max_entry` / `blocked_loss_memory`
- `rejected_devils_advocate` / `rejected_schema`

24h follow-up fields are appended as a new `followup_24h` line. Earlier lines are never edited.

Killed setups still write `missed_setups.jsonl`. The two journals share `decision_id` so rejected and approved setups can be audited together. `audit_recent_decisions(30)` joins the last 30 evaluations with follow-ups and missed setups.

## Stages and recovery

`desk/stage_machine.py` allows only the documented transitions. Skipped or reversed stages fail closed.

`desk/paper_pipeline.py` journals the evaluation, builds a paper approval card only after a pass, and records a paper fill. Before any retry after a timeout or restart, `reconcile()` reads the decision journal and `paper-desk/state/paper_fills.jsonl`. If a fill already exists, the pipeline repairs a one-sided write and refuses to fill again. Live mode is refused.

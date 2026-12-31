# trading-team

Paper and backtest desk for Bryan Ford. Nothing in this repository signs, broadcasts, or places a live trade. There are no wallet connectors, exchange keys, or signing helpers.

## Layout

| Path | Purpose |
|---|---|
| `docs/` | Standing rules, max-entry/journal spec, Candidate Card gate, loss-memory gate, imbalance backtest spec, Kamino paper-team notes |
| `backtest/` | Real Demand Ratio / imbalance ingest, scoring, Coinbase backfill, websocket smoke test, queue runner |
| `monitor/` | Local-only backtest monitor page and `serve.py` |
| `packets/` | On-demand BTC / SOL / ETH market packet builder |
| `trading_team/` | Max-entry calculator, Candidate Card validator, decision-journal helpers, configurable paths |
| `desk/` | Paper-only gates: Candidate Card, loss-memory veto, stage machine, paper pipeline |
| `rules/` | Loss-memory patterns (`loss_memory.jsonl` starts empty), schema, and desk limits |
| `paper-desk/journal/` | Missed-setup, Candidate Card, and decision-journal schemas (runtime `.jsonl` files are gitignored) |
| `tests/` | Unit tests and a CI hygiene check |
| `secrets/` | Gitignored local token files; only the README is committed |

## Paper / backtest only

- Paper trading until Bryan explicitly approves live mode for a session.
- No bot holds keys, seed phrases, or wallet exports.
- Do not commit `.env`, token files, downloaded trade files, bucket CSVs, logs, PIDs, or results JSON.

## Local monitor

From the repository root:

```bash
python monitor/serve.py
```

Then open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). The server binds to `127.0.0.1` only. On Windows you can also run `monitor/Start Monitor.bat`.

The page reads `monitor/status.json` and `monitor/backtest.log`, which the backtest scripts write through `MONITOR_DIR` (default: `monitor/`).

## Path configuration

Hardcoded machine paths were replaced with environment variables and CLI flags. Defaults are relative to the repository root:

| Variable | Default | Used by |
|---|---|---|
| `TRADING_TEAM_ROOT` | repository root | all path helpers |
| `RDR_DIR` | `data/rdr` | ingest, scoring, queue, Coinbase backfill |
| `RDR_BUCKETS_DIR` | `$RDR_DIR/buckets` (BTC) | ingest / monitor |
| `RDR_TMP_DIR` | `/tmp/rdr_dl` | ingest download scratch |
| `MONITOR_DIR` | `monitor` | status writer and monitor page |
| `MONITOR_PORT` | `8765` | `monitor/serve.py` |
| `COINBASE_OUT_DIR` | `$RDR_DIR/buckets/coinbase_spot` | Coinbase backfill |
| `PACKET_STATE_DIR` | `data/packet-state` | packet output guards |
| `JOURNAL_DIR` | `paper-desk/journal` | decision and missed-setup journals |
| `PAPER_STATE_DIR` | `paper-desk/state` | paper fill ledger |
| `CANDIDATE_ASSETS` | `BTC,ETH,SOL` | Candidate Card asset allowlist |
| `PACKET_STALENESS_SECONDS` | `3600` | packet/trigger freshness cutoff |
| `CRYPTOGAMMA_TOKEN` | unset | packet builder |
| `CRYPTOGAMMA_TOKEN_FILE` | `secrets/cryptogamma_token` | packet builder |

CLI flags such as `--out-dir`, `--buckets-dir`, and `--out-prefix` still override the defaults.

## CryptoGamma token

The packet builder never stores a token in git. Provide it in one of these ways:

1. `export CRYPTOGAMMA_TOKEN=...`
2. `export CRYPTOGAMMA_TOKEN_FILE=/path/to/token`
3. Write the token to the gitignored file `secrets/cryptogamma_token`

## Max-entry calculator

```bash
python -m trading_team.max_entry --side long --target 70 --stop 58 --r 2 --cost 0.003
```

Worked example from `docs/MAX_ENTRY_AND_JOURNAL.md`: `T=70`, `S=58`, `R=2`, `c=0.30%` → `E_max = 61.81`.

## Candidate Card gate

Every proposed paper trade or model candidate must pass the Candidate Card gate before paper execution or approval-card generation:

```bash
python -m desk.candidate_card_gate --card path/to/card.json
```

The gate hard-rejects missing or stale fields, CVD inputs, max-entry mismatches, risk/LTV/leverage breaches, and loss-memory vetoes. See `docs/CANDIDATE_CARD_AND_DECISION_JOURNAL.md`.

## Loss-memory gate

`desk/loss_memory_gate.py` can only block a proposed paper trade. It never sizes or executes. `check(proposed_trade, recent_paper_trades, rules)` returns `(allowed, blocked_by)`.

Patterns live in `rules/loss_memory.jsonl` and must match `rules/loss_memory.schema.json`. Propose a new pattern only from this desk's own repeated paper losses. Leave `approved_by_bryan` false until Bryan approves it. Unapproved records are ignored. A block is journaled as a missed setup with `killed_by="loss_memory"` and the `pattern_id` in `reason`. The Candidate Card gate calls this check and does not change its behavior. See `docs/LOSS_MEMORY_GATE.md`.

## Backtest (local, large downloads)

Do not run the full ingest/score pipeline in CI. Locally, after installing `requirements.txt`:

```bash
python backtest/ingest_bulk.py --symbol BTCUSDT --out-dir data/rdr/buckets
python backtest/build_and_backtest.py --asset BTC --buckets-dir data/rdr/buckets --out-prefix data/rdr/btc_rdr
```

## Tests

```bash
python -m unittest discover -s tests -v
python tests/check_repo_hygiene.py
```

GitHub Actions runs the same lint/syntax checks and unit tests on pull requests and `main`. The workflow uses no secrets and makes no trading calls.

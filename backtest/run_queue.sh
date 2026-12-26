#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RDR="${RDR_DIR:-$REPO_ROOT/data/rdr}"
MON="${MONITOR_DIR:-$REPO_ROOT/monitor}"
export RDR_DIR="$RDR"
export MONITOR_DIR="$MON"
mkdir -p "$RDR" "$MON"

echo "[QUEUE] Waiting for BTC bulk PID $(cat $RDR/bulk.pid) to finish..."
while kill -0 "$(cat $RDR/bulk.pid)" 2>/dev/null; do
  sleep 10
done
echo "[QUEUE] BTC bulk finished at $(date -u +%H:%M:%S)"

# Stop BTC watcher if still alive
if [ -f $RDR/monitor.pid ]; then
  kill "$(cat $RDR/monitor.pid)" 2>/dev/null || true
fi

echo "[QUEUE] Scoring BTC..."
python3 -u "$SCRIPT_DIR/build_and_backtest.py" --asset BTC --buckets-dir "$RDR/buckets" --out-prefix "$RDR/btc_rdr" > "$RDR/btc_score.log" 2>&1
echo "[QUEUE] BTC scored at $(date -u +%H:%M:%S)"

# --- SOL ---
echo "[QUEUE] Starting SOL ingest..."
python3 -u "$SCRIPT_DIR/ingest_bulk.py" --symbol SOLUSDT --out-dir "$RDR/buckets_sol" --workers 6 > "$RDR/sol_bulk.log" 2>&1 &
echo $! > "$RDR/sol_bulk.pid"
python3 -u "$SCRIPT_DIR/monitor_status.py" watch SOL "$RDR/buckets_sol" 1270 "$RDR/sol_bulk.pid" > "$RDR/sol_monitor.log" 2>&1 &
echo $! > "$RDR/monitor.pid"
wait "$(cat $RDR/sol_bulk.pid)"
kill "$(cat $RDR/monitor.pid)" 2>/dev/null || true
echo "[QUEUE] Scoring SOL..."
python3 -u "$SCRIPT_DIR/build_and_backtest.py" --asset SOL --buckets-dir "$RDR/buckets_sol" --out-prefix "$RDR/sol_rdr" > "$RDR/sol_score.log" 2>&1
echo "[QUEUE] SOL scored at $(date -u +%H:%M:%S)"

# --- ETH ---
echo "[QUEUE] Starting ETH ingest..."
python3 -u "$SCRIPT_DIR/ingest_bulk.py" --symbol ETHUSDT --out-dir "$RDR/buckets_eth" --workers 6 > "$RDR/eth_bulk.log" 2>&1 &
echo $! > "$RDR/eth_bulk.pid"
python3 -u "$SCRIPT_DIR/monitor_status.py" watch ETH "$RDR/buckets_eth" 1270 "$RDR/eth_bulk.pid" > "$RDR/eth_monitor.log" 2>&1 &
echo $! > "$RDR/monitor.pid"
wait "$(cat $RDR/eth_bulk.pid)"
kill "$(cat $RDR/monitor.pid)" 2>/dev/null || true
echo "[QUEUE] Scoring ETH..."
python3 -u "$SCRIPT_DIR/build_and_backtest.py" --asset ETH --buckets-dir "$RDR/buckets_eth" --out-prefix "$RDR/eth_rdr" > "$RDR/eth_score.log" 2>&1
echo "[QUEUE] ETH scored at $(date -u +%H:%M:%S)"

echo "[QUEUE] ALL DONE (BTC, SOL, ETH) at $(date -u +%H:%M:%S)"

#!/usr/bin/env python3
import os
import sys
import json
import time
import glob
from datetime import datetime, timezone, timedelta

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from trading_team.paths import monitor_dir, rdr_buckets_dir, rdr_dir

EST = timezone(timedelta(hours=-5))
MON_DIR = str(monitor_dir())
STATUS_PATH = os.path.join(MON_DIR, "status.json")
LOG_PATH = os.path.join(MON_DIR, "backtest.log")
os.makedirs(MON_DIR, exist_ok=True)


def now_est_iso():
    return datetime.now(EST).isoformat(timespec="seconds")


def load_status():
    if os.path.exists(STATUS_PATH):
        try:
            with open(STATUS_PATH) as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def default_asset_entry(status="queued", files_total=1270):
    return {
        "status": status,
        "year": "2024-2026",
        "files_done": 0,
        "files_total": files_total,
        "signals_found": 0,
        "kills": 0,
        "pass_count": 0,
        "fail_count": 0,
        "last_result": "queued" if status == "queued" else "",
    }


def write_status(
    phase, asset, year, window, files_done, files_total,
    signals_found, kills, pass_count, fail_count, last_result,
    asset_status="running", log_line=None
):
    cur = load_status()
    assets = cur.get("assets", {})
    for a in ["BTC", "SOL", "ETH"]:
        if a not in assets:
            assets[a] = default_asset_entry("queued", 1270)

    assets[asset] = {
        "status": asset_status,
        "year": str(year),
        "files_done": int(files_done),
        "files_total": int(files_total),
        "signals_found": int(signals_found),
        "kills": int(kills),
        "pass_count": int(pass_count),
        "fail_count": int(fail_count),
        "last_result": str(last_result),
    }

    payload = {
        "updated_at": now_est_iso(),
        "phase": phase,
        "asset": asset,
        "year": str(year),
        "window": str(window),
        "files_done": int(files_done),
        "files_total": int(files_total),
        "signals_found": int(signals_found),
        "kills": int(kills),
        "pass_count": int(pass_count),
        "fail_count": int(fail_count),
        "last_result": str(last_result),
        "assets": assets,
    }
    tmp = STATUS_PATH + f".tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")
    os.replace(tmp, STATUS_PATH)
    if log_line:
        with open(LOG_PATH, "a") as f:
            f.write(f"{payload['updated_at']} {log_line}\n")


def count_files(base_dir, venues):
    total = 0
    per = {}
    for v in venues:
        n = len(glob.glob(os.path.join(base_dir, v, "*.csv")))
        per[v] = n
        total += n
    return total, per


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "once"
    asset = sys.argv[2] if len(sys.argv) > 2 else "BTC"
    base_dir = sys.argv[3] if len(sys.argv) > 3 else str(rdr_buckets_dir(asset))
    files_total = int(sys.argv[4]) if len(sys.argv) > 4 else 1270
    venues = ["binance_spot", "binance_perp", "bybit_spot", "bybit_perp"]

    if mode == "once":
        done, per = count_files(base_dir, venues)
        msg = f"{asset} ingest: {done}/{files_total} ({', '.join(f'{k}={v}' for k,v in per.items())})"
        write_status("ingest", asset, "2024-2026", "2024-01-01..2026-12-25", done, files_total, 0, 0, 0, 0, msg, asset_status="running", log_line=msg)
        print(msg)
    elif mode == "watch":
        pid_file = sys.argv[5] if len(sys.argv) > 5 else str(rdr_dir() / "bulk.pid")
        last_done = -1
        while True:
            done, per = count_files(base_dir, venues)
            alive = False
            if os.path.exists(pid_file):
                try:
                    pid = int(open(pid_file).read().strip())
                    os.kill(pid, 0)
                    alive = True
                except Exception:
                    alive = False
            msg = f"{asset} ingest: {done}/{files_total} ({', '.join(f'{k}={v}' for k,v in per.items())})"
            log_line = msg if done != last_done else None
            write_status(
                "ingest" if alive else "ingest_done",
                asset, "2024-2026", "2024-01-01..2026-12-25",
                done, files_total, 0, 0, 0, 0, msg,
                asset_status="running",
                log_line=log_line,
            )
            last_done = done
            if not alive:
                break
            time.sleep(45)

#!/usr/bin/env python3
import os
import sys
import time
import zipfile
import argparse
from datetime import date, timedelta
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from trading_team.paths import rdr_buckets_dir, rdr_tmp_dir

TMP_DIR = str(rdr_tmp_dir())
os.makedirs(TMP_DIR, exist_ok=True)


def date_range(d0: date, d1: date):
    cur = d0
    while cur <= d1:
        yield cur
        cur += timedelta(days=1)


def month_list(y0, m0, y1, m1):
    res = []
    y, m = y0, m0
    while (y, m) <= (y1, m1):
        res.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return res


def download_file(url: str, dst: str, retries: int = 4) -> bool:
    for attempt in range(retries):
        try:
            with requests.get(url, stream=True, timeout=(15, 180)) as r:
                if r.status_code == 404:
                    return False
                r.raise_for_status()
                with open(dst, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
            return True
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
    return False


def merge_agg(acc: dict, df_agg: pd.DataFrame):
    for row in df_agg.itertuples(index=True):
        b = int(row.Index)
        if b not in acc:
            acc[b] = [
                float(row.buy_usd),
                float(row.sell_usd),
                float(row.vol_base),
                int(row.trades),
                float(row.open),
                float(row.high),
                float(row.low),
                float(row.close),
                float(row.first_ts),
                float(row.last_ts),
            ]
        else:
            cur = acc[b]
            cur[0] += float(row.buy_usd)
            cur[1] += float(row.sell_usd)
            cur[2] += float(row.vol_base)
            cur[3] += int(row.trades)
            if float(row.high) > cur[5]:
                cur[5] = float(row.high)
            if float(row.low) < cur[6]:
                cur[6] = float(row.low)
            if float(row.first_ts) < cur[8]:
                cur[8] = float(row.first_ts)
                cur[4] = float(row.open)
            if float(row.last_ts) >= cur[9]:
                cur[9] = float(row.last_ts)
                cur[7] = float(row.close)


def agg_chunk(ts_arr, price_arr, qty_arr, is_taker_buy_arr):
    ts_f = ts_arr.astype(np.float64)
    ts_sec = np.where(ts_f > 1e14, ts_f / 1e6, np.where(ts_f > 1e11, ts_f / 1e3, ts_f))
    bucket = (np.floor(ts_sec / 300.0).astype(np.int64)) * 300
    notional = price_arr * qty_arr
    buy_usd = np.where(is_taker_buy_arr, notional, 0.0)
    sell_usd = np.where(is_taker_buy_arr, 0.0, notional)

    df = pd.DataFrame({
        "bucket": bucket,
        "buy_usd": buy_usd,
        "sell_usd": sell_usd,
        "vol_base": qty_arr,
        "price": price_arr,
        "ts_sec": ts_sec,
    })
    g = df.groupby("bucket", sort=False)
    return pd.DataFrame({
        "buy_usd": g["buy_usd"].sum(),
        "sell_usd": g["sell_usd"].sum(),
        "vol_base": g["vol_base"].sum(),
        "trades": g["price"].count(),
        "open": g["price"].first(),
        "high": g["price"].max(),
        "low": g["price"].min(),
        "close": g["price"].last(),
        "first_ts": g["ts_sec"].first(),
        "last_ts": g["ts_sec"].last(),
    })


def write_buckets(acc: dict, out_path: str):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    keys = sorted(acc.keys())
    tmp = out_path + ".tmp"
    with open(tmp, "w") as f:
        f.write("bucket_ts,buy_usd,sell_usd,vol_btc,trades,open,high,low,close,first_ts,last_ts\n")
        for b in keys:
            v = acc[b]
            f.write(
                f"{b},{v[0]:.4f},{v[1]:.4f},{v[2]:.8f},{v[3]},"
                f"{v[4]:.4f},{v[5]:.4f},{v[6]:.4f},{v[7]:.4f},{v[8]:.3f},{v[9]:.3f}\n"
            )
    os.replace(tmp, out_path)


def process_binance(base_dir: str, venue: str, url: str, key: str):
    out_path = os.path.join(base_dir, venue, f"{key}.csv")
    if os.path.exists(out_path) and os.path.getsize(out_path) > 50:
        return (venue, key, "skipped", 0)

    tmp_zip = os.path.join(TMP_DIR, f"{venue}_{key}_{os.getpid()}.zip")
    try:
        if not download_file(url, tmp_zip):
            return (venue, key, "404", 0)

        acc = {}
        total_rows = 0
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            csv_names = [n for n in zf.namelist() if n.endswith(".csv")]
            if not csv_names:
                return (venue, key, "empty_zip", 0)
            with zf.open(csv_names[0], "r") as fh:
                first_line = fh.readline().decode("utf-8", errors="ignore")
                has_header = not first_line[0].isdigit()

            with zf.open(csv_names[0], "r") as fh:
                reader = pd.read_csv(
                    fh,
                    header=0 if has_header else None,
                    usecols=[1, 2, 5, 6],
                    names=["price", "qty", "ts", "is_buyer_maker"] if not has_header else None,
                    chunksize=2_000_000,
                    dtype={1: np.float64, 2: np.float64, 5: np.float64, 6: str} if not has_header else None,
                    low_memory=False,
                )
                for chunk in reader:
                    if has_header:
                        chunk.columns = ["price", "qty", "ts", "is_buyer_maker"]
                    total_rows += len(chunk)
                    price = chunk["price"].to_numpy(dtype=np.float64)
                    qty = chunk["qty"].to_numpy(dtype=np.float64)
                    ts = chunk["ts"].to_numpy(dtype=np.float64)
                    ibm = chunk["is_buyer_maker"]
                    if ibm.dtype == bool:
                        is_taker_buy = ~ibm.to_numpy()
                    else:
                        is_taker_buy = ibm.astype(str).str.lower().to_numpy() != "true"
                    merge_agg(acc, agg_chunk(ts, price, qty, is_taker_buy))

        write_buckets(acc, out_path)
        return (venue, key, "ok", total_rows)
    except Exception as e:
        return (venue, key, f"err:{e}", 0)
    finally:
        if os.path.exists(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass


def process_bybit_spot(base_dir: str, url: str, key: str):
    venue = "bybit_spot"
    out_path = os.path.join(base_dir, venue, f"{key}.csv")
    if os.path.exists(out_path) and os.path.getsize(out_path) > 50:
        return (venue, key, "skipped", 0)

    tmp_gz = os.path.join(TMP_DIR, f"{venue}_{key}_{os.getpid()}.csv.gz")
    try:
        if not download_file(url, tmp_gz):
            return (venue, key, "404", 0)

        acc = {}
        total_rows = 0
        # Bybit spot monthly files from 2025-04 onward have a 5-col header but 6-col data rows (extra trailing rpi column).
        # Reading by positional index with skiprows=1, header=None handles both 5-col and 6-col files cleanly!
        # Columns: 0=id, 1=timestamp, 2=price, 3=volume, 4=side[, 5=rpi]
        reader = pd.read_csv(
            tmp_gz,
            compression="gzip",
            skiprows=1,
            header=None,
            usecols=[1, 2, 3, 4],
            names=["timestamp", "price", "volume", "side"],
            chunksize=2_000_000,
            dtype={1: np.float64, 2: np.float64, 3: np.float64, 4: str},
            low_memory=False,
        )
        for chunk in reader:
            total_rows += len(chunk)
            ts = chunk["timestamp"].to_numpy(dtype=np.float64)
            price = chunk["price"].to_numpy(dtype=np.float64)
            qty = chunk["volume"].to_numpy(dtype=np.float64)
            is_taker_buy = chunk["side"].astype(str).str.lower().to_numpy() == "buy"
            merge_agg(acc, agg_chunk(ts, price, qty, is_taker_buy))

        write_buckets(acc, out_path)
        return (venue, key, "ok", total_rows)
    except Exception as e:
        return (venue, key, f"err:{e}", 0)
    finally:
        if os.path.exists(tmp_gz):
            try:
                os.remove(tmp_gz)
            except OSError:
                pass


def process_bybit_perp(base_dir: str, url: str, key: str):
    venue = "bybit_perp"
    out_path = os.path.join(base_dir, venue, f"{key}.csv")
    if os.path.exists(out_path) and os.path.getsize(out_path) > 50:
        return (venue, key, "skipped", 0)

    tmp_gz = os.path.join(TMP_DIR, f"{venue}_{key}_{os.getpid()}.csv.gz")
    try:
        if not download_file(url, tmp_gz):
            return (venue, key, "404", 0)

        acc = {}
        total_rows = 0
        # Columns: 0=timestamp, 1=symbol, 2=side, 3=size, 4=price, ...
        reader = pd.read_csv(
            tmp_gz,
            compression="gzip",
            skiprows=1,
            header=None,
            usecols=[0, 2, 3, 4],
            names=["timestamp", "side", "size", "price"],
            chunksize=2_000_000,
            dtype={0: np.float64, 2: str, 3: np.float64, 4: np.float64},
            low_memory=False,
        )
        for chunk in reader:
            total_rows += len(chunk)
            ts = chunk["timestamp"].to_numpy(dtype=np.float64)
            price = chunk["price"].to_numpy(dtype=np.float64)
            qty = chunk["size"].to_numpy(dtype=np.float64)
            is_taker_buy = chunk["side"].astype(str).str.lower().to_numpy() == "buy"
            merge_agg(acc, agg_chunk(ts, price, qty, is_taker_buy))

        write_buckets(acc, out_path)
        return (venue, key, "ok", total_rows)
    except Exception as e:
        return (venue, key, f"err:{e}", 0)
    finally:
        if os.path.exists(tmp_gz):
            try:
                os.remove(tmp_gz)
            except OSError:
                pass


def worker(task):
    kind, base_dir, venue, url, key = task
    if kind == "binance":
        return process_binance(base_dir, venue, url, key)
    elif kind == "bybit_spot":
        return process_bybit_spot(base_dir, url, key)
    elif kind == "bybit_perp":
        return process_bybit_perp(base_dir, url, key)
    return (venue, key, "unknown", 0)


def build_tasks(symbol: str, base_dir: str, venues):
    tasks = []
    months = month_list(2024, 1, 2026, 11)
    dec_days = [d.strftime("%Y-%m-%d") for d in date_range(date(2026, 12, 1), date(2026, 12, 25))]
    all_days = [d.strftime("%Y-%m-%d") for d in date_range(date(2024, 1, 1), date(2026, 12, 25))]

    if "binance_spot" in venues:
        for m in months:
            tasks.append(("binance", base_dir, "binance_spot", f"https://data.binance.vision/data/spot/monthly/aggTrades/{symbol}/{symbol}-aggTrades-{m}.zip", m))
        for d in dec_days:
            tasks.append(("binance", base_dir, "binance_spot", f"https://data.binance.vision/data/spot/daily/aggTrades/{symbol}/{symbol}-aggTrades-{d}.zip", d))

    if "binance_perp" in venues:
        for m in months:
            tasks.append(("binance", base_dir, "binance_perp", f"https://data.binance.vision/data/futures/um/monthly/aggTrades/{symbol}/{symbol}-aggTrades-{m}.zip", m))
        for d in dec_days:
            tasks.append(("binance", base_dir, "binance_perp", f"https://data.binance.vision/data/futures/um/daily/aggTrades/{symbol}/{symbol}-aggTrades-{d}.zip", d))

    if "bybit_spot" in venues:
        for m in months:
            tasks.append(("bybit_spot", base_dir, "bybit_spot", f"https://public.bybit.com/spot/{symbol}/{symbol}-{m}.csv.gz", m))
        for d in dec_days:
            tasks.append(("bybit_spot", base_dir, "bybit_spot", f"https://public.bybit.com/spot/{symbol}/{symbol}_{d}.csv.gz", d))

    if "bybit_perp" in venues:
        for d in all_days:
            tasks.append(("bybit_perp", base_dir, "bybit_perp", f"https://public.bybit.com/trading/{symbol}/{symbol}{d}.csv.gz", d))

    return tasks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--out-dir", default=str(rdr_buckets_dir("BTC")))
    ap.add_argument("--venues", default="binance_spot,binance_perp,bybit_spot,bybit_perp")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    venues = [v.strip() for v in args.venues.split(",") if v.strip()]
    tasks = build_tasks(args.symbol, args.out_dir, venues)
    t0 = time.time()
    print(f"[{args.symbol}] Starting {len(tasks)} tasks across {args.workers} workers (venues={venues})", flush=True)

    counts = {"ok": 0, "skipped": 0, "404": 0, "err": 0}
    total_rows = 0
    done = 0

    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(worker, t) for t in tasks]
        for fut in as_completed(futs):
            venue, key, status, rows = fut.result()
            done += 1
            total_rows += rows
            if status in counts:
                counts[status] += 1
            else:
                counts["err"] += 1
                print(f"[ERR] {venue}/{key}: {status}", flush=True)
            if done % 25 == 0 or done == len(tasks):
                el = time.time() - t0
                print(f"[{args.symbol} {done}/{len(tasks)}] {el:.1f}s ok={counts['ok']} skip={counts['skipped']} 404={counts['404']} err={counts['err']} rows={total_rows:,} last={venue}/{key}:{status}", flush=True)

    print(f"[{args.symbol}] DONE in {time.time()-t0:.1f}s: {counts}, total_rows={total_rows:,}", flush=True)


if __name__ == "__main__":
    main()

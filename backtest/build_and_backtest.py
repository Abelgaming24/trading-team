#!/usr/bin/env python3
import os
import sys
import glob
import json
import math
import time
import argparse
from datetime import datetime, timezone

import numpy as np
import pandas as pd

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, ".."))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from monitor_status import write_status
from trading_team.paths import rdr_buckets_dir, rdr_dir

RDR_DIR = str(rdr_dir())

START_TS = 1704067200       # 2024-01-01 00:00:00 UTC
SPLIT_2025_TS = 1735689600  # 2025-01-01 00:00:00 UTC
SPLIT_2026_TS = 1767225600  # 2026-01-01 00:00:00 UTC
END_TS = 1798242900         # 2026-12-25 23:55:00 UTC


def log_comb(n, k):
    if k < 0 or k > n:
        return -math.inf
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def fisher_exact_p(a, b, c, d):
    n1 = a + b
    n2 = c + d
    k_tot = a + c
    N = n1 + n2
    if n1 == 0 or n2 == 0:
        return (1.0, 1.0)
    lo = max(0, k_tot - n2)
    hi = min(n1, k_tot)
    denom = log_comb(N, k_tot)

    def prob(x):
        return math.exp(log_comb(n1, x) + log_comb(n2, k_tot - x) - denom)

    p_obs = prob(a)
    p_greater = sum(prob(x) for x in range(a, hi + 1))
    p_two = sum(prob(x) for x in range(lo, hi + 1) if prob(x) <= p_obs * (1.0 + 1e-12))
    return (min(1.0, p_greater), min(1.0, p_two))


def binom_p_greater(k, n, p0):
    if n == 0:
        return 1.0
    if p0 <= 0.0:
        return 0.0 if k > 0 else 1.0
    if p0 >= 1.0:
        return 1.0 if k <= n else 0.0
    lp = math.log(p0)
    lq = math.log(1.0 - p0)
    total = 0.0
    for x in range(k, n + 1):
        total += math.exp(log_comb(n, x) + x * lp + (n - x) * lq)
    return min(1.0, total)


def load_venue(buckets_dir: str, venue: str, start_ts=START_TS, end_ts=END_TS):
    vdir = os.path.join(buckets_dir, venue)
    files = sorted(glob.glob(os.path.join(vdir, "*.csv")))
    if not files:
        return None, {"files": 0, "buckets": 0}
    dfs = []
    for f in files:
        try:
            df = pd.read_csv(f)
            if len(df) > 0:
                dfs.append(df)
        except Exception as e:
            print(f"[WARN] failed reading {f}: {e}", flush=True)
    if not dfs:
        return None, {"files": len(files), "buckets": 0}
    raw = pd.concat(dfs, ignore_index=True)
    raw = raw[(raw["bucket_ts"] >= start_ts) & (raw["bucket_ts"] <= end_ts)]
    if raw["bucket_ts"].duplicated().any():
        raw = raw.sort_values(["bucket_ts", "first_ts"])
        agg = raw.groupby("bucket_ts", as_index=False).agg(
            buy_usd=("buy_usd", "sum"),
            sell_usd=("sell_usd", "sum"),
            vol_btc=("vol_btc", "sum"),
            trades=("trades", "sum"),
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
        )
    else:
        agg = raw[["bucket_ts", "buy_usd", "sell_usd", "vol_btc", "trades", "open", "high", "low", "close"]].sort_values("bucket_ts")

    agg = agg.set_index("bucket_ts")
    meta = {
        "files": len(files),
        "buckets": int(len(agg)),
        "first_utc": datetime.fromtimestamp(int(agg.index.min()), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "last_utc": datetime.fromtimestamp(int(agg.index.max()), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_trades": int(agg["trades"].sum()),
        "total_vol_usd": float((agg["buy_usd"] + agg["sell_usd"]).sum()),
    }
    return agg, meta


def dedup_indices(mask_arr, step_bars):
    idxs = np.flatnonzero(mask_arr)
    selected = []
    next_allowed = -1
    for i in idxs:
        if i >= next_allowed:
            selected.append(int(i))
            next_allowed = int(i) + step_bars
    return np.array(selected, dtype=np.int64)


def compute_forward_min_low(low_arr, step_bars):
    s = pd.Series(low_arr[::-1])
    rm = s.rolling(window=step_bars, min_periods=step_bars).min().to_numpy()[::-1]
    out = np.full(len(low_arr), np.nan, dtype=np.float64)
    out[:-1] = rm[1:]
    return out


def compute_triggers(df: pd.DataFrame, ratio_col="ratio", p25_col="roll_30d_p25", fixed_p25=None):
    high = df["high"].to_numpy(dtype=np.float64)
    close = df["close"].to_numpy(dtype=np.float64)
    ratio = df[ratio_col].to_numpy(dtype=np.float64)
    p25 = df[p25_col].to_numpy(dtype=np.float64)
    valid = ~np.isnan(ratio)

    prev_24h_high = pd.Series(high).shift(1).rolling(288, min_periods=288).max().to_numpy()
    new_24h_high = high > prev_24h_high

    prior_ratio_peak = pd.Series(ratio).shift(12).rolling(276, min_periods=12).max().to_numpy()
    trig_a = new_24h_high & valid & (~np.isnan(prior_ratio_peak)) & (ratio < prior_ratio_peak)

    peak_4h = pd.Series(ratio).shift(1).rolling(48, min_periods=6).max().to_numpy()
    close_4h_ago = pd.Series(close).shift(48).to_numpy()
    price_up_4h = close > close_4h_ago
    trig_b = valid & (~np.isnan(peak_4h)) & (peak_4h > 0.0) & (ratio <= 0.5 * peak_4h) & price_up_4h

    trig_ab = trig_a | trig_b
    trig_c = valid & (~np.isnan(p25)) & (ratio < p25) & price_up_4h
    trig_c_nh = new_24h_high & valid & (~np.isnan(p25)) & (ratio < p25)
    trig_c_fixed = (valid & (ratio < fixed_p25) & price_up_4h) if fixed_p25 is not None else np.zeros(len(df), dtype=bool)
    baseline = new_24h_high & (~trig_a) & (~trig_b)

    return {
        "trig_a_nh_lower_ratio": trig_a,
        "trig_b_50pct_drop_4h": trig_b,
        "trig_ab_combined": trig_ab,
        "trig_c_collapse_p25": trig_c,
        "trig_c_nh_p25": trig_c_nh,
        "trig_c_fixed2425_p25": trig_c_fixed,
        "baseline_nh_no_div": baseline,
    }


def run_event_study(df: pd.DataFrame, triggers: dict, period_masks: dict):
    close = df["close"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    results = []

    for N_hours in [4, 12, 24]:
        step = N_hours * 12
        fwd_min_low = compute_forward_min_low(low, step)
        fwd_drop_pct = (close - fwd_min_low) / close * 100.0

        for X_pct in [1.5, 3.0]:
            hit_arr = fwd_drop_pct >= X_pct
            valid_outcome = ~np.isnan(fwd_drop_pct)

            base_stats = {}
            for pname, pmask in period_masks.items():
                b_idx = dedup_indices(triggers["baseline_nh_no_div"] & pmask & valid_outcome, step)
                b_n = int(len(b_idx))
                b_hits = int(hit_arr[b_idx].sum()) if b_n > 0 else 0
                b_rate = (b_hits / b_n) if b_n > 0 else float("nan")
                base_stats[pname] = {"n": b_n, "hits": b_hits, "rate": b_rate}

            for tname, tmask in triggers.items():
                if tname == "baseline_nh_no_div":
                    continue
                row = {"trigger": tname, "X_pct": X_pct, "N_hours": N_hours, "periods": {}}
                for pname, pmask in period_masks.items():
                    t_idx = dedup_indices(tmask & pmask & valid_outcome, step)
                    n = int(len(t_idx))
                    hits = int(hit_arr[t_idx].sum()) if n > 0 else 0
                    rate = (hits / n) if n > 0 else float("nan")
                    bs = base_stats[pname]
                    diff = rate - bs["rate"] if (n > 0 and bs["n"] > 0) else float("nan")
                    p_fg, p_f2 = fisher_exact_p(hits, n - hits, bs["hits"], bs["n"] - bs["hits"])
                    p_bin = binom_p_greater(hits, n, bs["rate"]) if (n > 0 and bs["n"] > 0) else 1.0
                    row["periods"][pname] = {
                        "n": n,
                        "hits": hits,
                        "rate": rate,
                        "base_n": bs["n"],
                        "base_hits": bs["hits"],
                        "base_rate": bs["rate"],
                        "diff_pp": diff * 100.0 if not math.isnan(diff) else float("nan"),
                        "fisher_p_greater": p_fg,
                        "fisher_p_two": p_f2,
                        "binom_p_greater": p_bin,
                    }
                if all(k in row["periods"] for k in ("2024", "2025", "2026")):
                    diffs3 = [row["periods"][k]["diff_pp"] for k in ("2024", "2025", "2026")]
                    ps3 = [row["periods"][k]["fisher_p_greater"] for k in ("2024", "2025", "2026")]
                    row["beats_all_3_years"] = bool(all((not math.isnan(d)) and d > 0 for d in diffs3))
                    row["sig_all_3_p05"] = bool(row["beats_all_3_years"] and all(p < 0.05 for p in ps3))
                if "2024-25" in row["periods"] and "2026" in row["periods"]:
                    d1 = row["periods"]["2024-25"]["diff_pp"]
                    d2 = row["periods"]["2026"]["diff_pp"]
                    p1 = row["periods"]["2024-25"]["fisher_p_greater"]
                    p2 = row["periods"]["2026"]["fisher_p_greater"]
                    row["beats_2425_and_26"] = bool((not math.isnan(d1)) and (not math.isnan(d2)) and d1 > 0 and d2 > 0)
                    row["sig_2425_and_26_p05"] = bool(row["beats_2425_and_26"] and p1 < 0.05 and p2 < 0.05)
                results.append(row)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asset", default="BTC", choices=["BTC", "SOL", "ETH"])
    ap.add_argument("--buckets-dir", default=None)
    ap.add_argument("--out-prefix", default=None)
    args = ap.parse_args()

    asset = args.asset
    buckets_dir = args.buckets_dir or str(rdr_buckets_dir(asset))
    out_prefix = args.out_prefix or os.path.join(RDR_DIR, f"{asset.lower()}_rdr")

    t0 = time.time()
    write_status("scoring", asset, "2024-2026", "2024-01-01..2026-12-25", 1270, 1270, 0, 0, 0, 0, f"{asset}: loading 5m buckets", asset_status="running", log_line=f"{asset} scoring started")

    bn_spot, m_bn_spot = load_venue(buckets_dir, "binance_spot")
    bn_perp, m_bn_perp = load_venue(buckets_dir, "binance_perp")
    by_spot, m_by_spot = load_venue(buckets_dir, "bybit_spot")
    by_perp, m_by_perp = load_venue(buckets_dir, "bybit_perp")
    cb_spot, m_cb_spot = load_venue(buckets_dir, "coinbase_spot", start_ts=START_TS, end_ts=END_TS + 86400 * 2)

    coverage = {
        "binance_spot": m_bn_spot,
        "binance_perp": m_bn_perp,
        "bybit_spot": m_by_spot,
        "bybit_perp": m_by_perp,
        "coinbase_spot": m_cb_spot,
    }

    grid = pd.Index(np.arange(START_TS, END_TS + 1, 300, dtype=np.int64), name="bucket_ts")
    panel = pd.DataFrame(index=grid)

    for name, df in [("bn_spot", bn_spot), ("bn_perp", bn_perp), ("by_spot", by_spot), ("by_perp", by_perp)]:
        if df is not None:
            panel[f"{name}_buy"] = df["buy_usd"].reindex(grid).fillna(0.0)
            panel[f"{name}_sell"] = df["sell_usd"].reindex(grid).fillna(0.0)
            panel[f"{name}_delta"] = panel[f"{name}_buy"] - panel[f"{name}_sell"]
            panel[f"{name}_present"] = df["trades"].reindex(grid).notna()
        else:
            panel[f"{name}_buy"] = 0.0
            panel[f"{name}_sell"] = 0.0
            panel[f"{name}_delta"] = 0.0
            panel[f"{name}_present"] = False

    panel["open"] = bn_perp["open"].reindex(grid).combine_first(by_perp["open"].reindex(grid)).ffill()
    panel["high"] = bn_perp["high"].reindex(grid).combine_first(by_perp["high"].reindex(grid)).ffill()
    panel["low"] = bn_perp["low"].reindex(grid).combine_first(by_perp["low"].reindex(grid)).ffill()
    panel["close"] = bn_perp["close"].reindex(grid).combine_first(by_perp["close"].reindex(grid)).ffill()

    missing_summary = {}
    for name in ["bn_spot", "bn_perp", "by_spot", "by_perp"]:
        missing_summary[name] = {
            "total_grid": int(len(panel)),
            "present": int(panel[f"{name}_present"].sum()),
            "missing": int((~panel[f"{name}_present"]).sum()),
            "pct_coverage": round(100.0 * panel[f"{name}_present"].mean(), 4),
        }

    panel["spot_delta_5m"] = panel["bn_spot_delta"] + panel["by_spot_delta"]
    panel["perp_delta_5m"] = panel["bn_perp_delta"] + panel["by_perp_delta"]
    panel["spot_delta_1h"] = panel["spot_delta_5m"].rolling(12, min_periods=12).sum()
    panel["perp_delta_1h"] = panel["perp_delta_5m"].rolling(12, min_periods=12).sum()
    panel["total_delta_1h"] = panel["spot_delta_1h"] + panel["perp_delta_1h"]

    panel["ratio_valid"] = panel["total_delta_1h"] > 0.0
    panel["ratio"] = np.where(panel["ratio_valid"], panel["spot_delta_1h"] / panel["total_delta_1h"], np.nan)

    r_shifted = panel["ratio"].shift(1)
    panel["roll_30d_med"] = r_shifted.rolling(8640, min_periods=288).median()
    panel["roll_30d_p25"] = r_shifted.rolling(8640, min_periods=288).quantile(0.25)

    mask_2024 = (panel.index >= START_TS) & (panel.index < SPLIT_2025_TS)
    mask_2025 = (panel.index >= SPLIT_2025_TS) & (panel.index < SPLIT_2026_TS)
    mask_2425 = (panel.index >= START_TS) & (panel.index < SPLIT_2026_TS)
    mask_2026 = (panel.index >= SPLIT_2026_TS) & (panel.index <= END_TS)

    def qstats(m):
        s = panel.loc[m, "ratio"].dropna()
        return {
            "n_valid": int(len(s)),
            "pct_valid": round(100.0 * len(s) / int(m.sum()), 2),
            "p10": float(s.quantile(0.10)),
            "p25": float(s.quantile(0.25)),
            "median": float(s.quantile(0.50)),
            "p75": float(s.quantile(0.75)),
            "p90": float(s.quantile(0.90)),
        }

    calib_2425 = qstats(mask_2425)
    year_stats = {"2024": qstats(mask_2024), "2025": qstats(mask_2025), "2024-25": calib_2425, "2026": qstats(mask_2026)}

    triggers = compute_triggers(panel, fixed_p25=calib_2425["p25"])
    results_full = run_event_study(
        panel,
        triggers,
        {"2024": mask_2024, "2025": mask_2025, "2024-25": mask_2425, "2026": mask_2026},
    )

    # Aggregate monitor metrics across the 36 tests (6 triggers x 2 X x 3 N)
    pass_count = sum(1 for r in results_full if r.get("beats_all_3_years"))
    fail_count = len(results_full) - pass_count
    sig_count = sum(1 for r in results_full if r.get("sig_all_3_p05"))
    # Total de-duplicated signals & kills across 2024+2025+2026 for primary combined trigger (a|b) at X=1.5%, N=12h (and sum across grid)
    total_signals = sum(r["periods"][y]["n"] for r in results_full for y in ("2024", "2025", "2026"))
    total_kills = sum(r["periods"][y]["hits"] for r in results_full for y in ("2024", "2025", "2026"))

    # Coinbase 3-venue overlap analysis (if available)
    cb_analysis = {"available": False}
    if cb_spot is not None and len(cb_spot) >= 24:
        cb_min = int(cb_spot.index.min())
        cb_max = int(min(cb_spot.index.max(), END_TS))
        overlap_grid = panel.index[(panel.index >= cb_min) & (panel.index <= cb_max)]
        if len(overlap_grid) >= 24:
            sub = panel.loc[overlap_grid].copy()
            sub["cb_spot_buy"] = cb_spot["buy_usd"].reindex(overlap_grid).fillna(0.0)
            sub["cb_spot_sell"] = cb_spot["sell_usd"].reindex(overlap_grid).fillna(0.0)
            sub["cb_spot_delta"] = sub["cb_spot_buy"] - sub["cb_spot_sell"]
            sub["cb_spot_delta_1h"] = sub["cb_spot_delta"].rolling(12, min_periods=12).sum()
            sub["bn_spot_delta_1h"] = sub["bn_spot_delta"].rolling(12, min_periods=12).sum()
            sub["by_spot_delta_1h"] = sub["by_spot_delta"].rolling(12, min_periods=12).sum()
            sub["spot_delta_1h_3v"] = sub["spot_delta_1h"] + sub["cb_spot_delta_1h"]
            sub["total_delta_1h_3v"] = sub["spot_delta_1h_3v"] + sub["perp_delta_1h"]
            sub["ratio_3v"] = np.where(sub["total_delta_1h_3v"] > 0.0, sub["spot_delta_1h_3v"] / sub["total_delta_1h_3v"], np.nan)

            corr_bn = float(sub["cb_spot_delta_1h"].corr(sub["bn_spot_delta_1h"]))
            corr_by = float(sub["cb_spot_delta_1h"].corr(sub["by_spot_delta_1h"]))
            corr_ratio = float(sub["ratio"].corr(sub["ratio_3v"]))
            cb_vol = float((sub["cb_spot_buy"] + sub["cb_spot_sell"]).sum())
            bn_vol = float((sub["bn_spot_buy"] + sub["bn_spot_sell"]).sum())
            by_vol = float((sub["by_spot_buy"] + sub["by_spot_sell"]).sum())
            tot_spot_vol = cb_vol + bn_vol + by_vol

            tr_3v = compute_triggers(sub, ratio_col="ratio_3v", p25_col="roll_30d_p25", fixed_p25=calib_2425["p25"])
            res_3v = run_event_study(sub, tr_3v, {"cb_overlap": np.ones(len(sub), dtype=bool)})

            cb_analysis = {
                "available": True,
                "overlap_start_utc": datetime.fromtimestamp(int(overlap_grid.min()), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "overlap_end_utc": datetime.fromtimestamp(int(overlap_grid.max()), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "overlap_buckets": int(len(overlap_grid)),
                "overlap_days": round(len(overlap_grid) / 288.0, 2),
                "cb_share_of_spot_vol_pct": round(100.0 * cb_vol / tot_spot_vol, 2) if tot_spot_vol > 0 else 0.0,
                "corr_cb_vs_bn_spot_1h": round(corr_bn, 4) if not math.isnan(corr_bn) else None,
                "corr_cb_vs_by_spot_1h": round(corr_by, 4) if not math.isnan(corr_by) else None,
                "corr_ratio_2v_vs_3v": round(corr_ratio, 4) if not math.isnan(corr_ratio) else None,
                "latest_3v_bucket_utc": datetime.fromtimestamp(int(sub.index[-1]), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "latest_3v_price": float(sub["close"].iloc[-1]),
                "latest_3v_spot_delta_1h": float(sub["spot_delta_1h_3v"].iloc[-1]),
                "latest_3v_perp_delta_1h": float(sub["perp_delta_1h"].iloc[-1]),
                "latest_3v_total_delta_1h": float(sub["total_delta_1h_3v"].iloc[-1]),
                "latest_3v_ratio": None if math.isnan(sub["ratio_3v"].iloc[-1]) else float(sub["ratio_3v"].iloc[-1]),
                "event_study_3v": res_3v,
            }

    last_row = panel.iloc[-1]
    last_valid_rows = panel[panel["ratio_valid"]].tail(1)
    latest_valid = None
    if len(last_valid_rows) > 0:
        r = last_valid_rows.iloc[0]
        latest_valid = {
            "bucket_utc": datetime.fromtimestamp(int(last_valid_rows.index[0]), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "close": float(r["close"]),
            "spot_delta_1h": float(r["spot_delta_1h"]),
            "perp_delta_1h": float(r["perp_delta_1h"]),
            "total_delta_1h": float(r["total_delta_1h"]),
            "ratio": float(r["ratio"]),
            "roll_30d_med": float(r["roll_30d_med"]),
            "roll_30d_p25": float(r["roll_30d_p25"]),
        }

    latest_read = {
        "latest_bucket_utc": datetime.fromtimestamp(int(panel.index[-1]), timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "close": float(last_row["close"]),
        "spot_delta_1h": float(last_row["spot_delta_1h"]),
        "perp_delta_1h": float(last_row["perp_delta_1h"]),
        "total_delta_1h": float(last_row["total_delta_1h"]),
        "ratio_valid": bool(last_row["ratio_valid"]),
        "ratio": None if math.isnan(last_row["ratio"]) else float(last_row["ratio"]),
        "roll_30d_med": float(last_row["roll_30d_med"]),
        "roll_30d_p25": float(last_row["roll_30d_p25"]),
        "latest_valid_bucket": latest_valid,
    }

    out_panel_cols = [
        "open", "high", "low", "close",
        "bn_spot_delta", "by_spot_delta", "bn_perp_delta", "by_perp_delta",
        "spot_delta_1h", "perp_delta_1h", "total_delta_1h",
        "ratio_valid", "ratio", "roll_30d_med", "roll_30d_p25",
    ]
    panel_path = f"{out_prefix}_5m_panel.csv.gz"
    panel[out_panel_cols].to_csv(panel_path, compression="gzip", float_format="%.6f")

    summary = {
        "asset": asset,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "elapsed_sec": round(time.time() - t0, 1),
        "coverage": coverage,
        "missing_summary": missing_summary,
        "year_stats": year_stats,
        "latest_read_2v": latest_read,
        "coinbase_3v": cb_analysis,
        "pass_count_3yr": pass_count,
        "fail_count_3yr": fail_count,
        "sig_count_3yr_p05": sig_count,
        "results_full_2v": results_full,
    }
    res_path = f"{out_prefix}_results.json"
    with open(res_path, "w") as f:
        json.dump(summary, f, indent=2)

    last_msg = f"{asset} done: {pass_count}/{len(results_full)} beat baseline all 3 yrs (p<0.05 all 3: {sig_count}), med24-25={calib_2425['median']:.3f} p25={calib_2425['p25']:.3f}"
    write_status(
        "done", asset, "2024,2025,2026", "2024-01-01..2026-12-25",
        1270, 1270, total_signals, total_kills, pass_count, fail_count, last_msg,
        asset_status="done", log_line=last_msg,
    )
    print(f"[{asset}] Saved {panel_path} and {res_path} in {time.time()-t0:.1f}s | {last_msg}", flush=True)


if __name__ == "__main__":
    main()

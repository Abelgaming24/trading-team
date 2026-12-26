#!/usr/bin/env python3
"""On-demand BTC / SOL / ETH market packet builder (written from scratch, Dec 26 2026).

Sections, in order: BTC (CryptoGamma), SOL (Deribit-based note, RV30 bands, liq tiers),
ETH (CryptoGamma, DVOL + RV30 bands, liq tiers). Market data only. No trading.

Usage:
  python3 build_market_packet.py --out /path/packet.md [--json /path/packet.json]

Safety:
  - The CryptoGamma token is read from CRYPTOGAMMA_TOKEN, CRYPTOGAMMA_TOKEN_FILE, or
    the gitignored local file secrets/cryptogamma_token. It is never printed, logged
    or written.
  - CryptoGamma is requested for BTC and ETH only. SOL is never requested there.
  - Refuses to write to the hourly card, card JSON, configs or saved evaluator packets.
"""
import argparse, datetime as dt, json, math, os, re, statistics as st, sys, time
import urllib.request, urllib.error
from zoneinfo import ZoneInfo

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from trading_team.paths import load_cryptogamma_token, packet_state_dir

EST = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
CG_SNAPSHOT = "https://cryptogamma.io/api/public/snapshot/?asset={a}"
CG_DASHBOARD = "https://cryptogamma.io/dashboard/?asset={a}"
CG_ALLOWED = ("BTC", "ETH")
UA = {"User-Agent": "Mozilla/5.0"}

# Tier-1 maintenance margin. BTC 0.4% and SOL 0.5% are the standing values.
# ETH 0.4% was read from Binance's public USD-M bracket table on Dec 26 2026.
MMR = {"BTC": 0.004, "SOL": 0.005, "ETH": 0.004}
MMR_NOTE = {
    "BTC": "Binance tier-1 MMR 0.4% (standing)",
    "SOL": "Binance tier-1 MMR 0.5% (standing)",
    "ETH": "Binance tier-1 MMR 0.4% (Binance public USD-M bracket table, checked Dec 26 2026)",
}
LEVERAGES = (3, 5, 10, 25, 50, 100)
HORIZONS = (1, 2, 3, 7)

def _packet_root():
    return os.path.realpath(str(packet_state_dir()))


def _protected_paths():
    root = _packet_root()
    return {
        os.path.join(root, "consolidated_card.txt"),
        os.path.join(root, "consolidated_card.json"),
        os.path.join(root, "card_live.json"),
        os.path.join(root, "cryptogamma_source_config.json"),
        os.path.join(root, "evaluator_cryptogamma_config.json"),
        os.path.join(root, "solana_bot_cryptogamma_config.json"),
    }


def http_get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def http_post_json(url, payload, timeout=30):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def est_label(t):
    return t.astimezone(EST).strftime("%a %b %-d, %Y, %-I:%M %p EST")


def parse_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------------- CryptoGamma ----------------
def cryptogamma(asset):
    if asset not in CG_ALLOWED:
        raise ValueError("CryptoGamma is allowed for BTC and ETH only")
    tok = load_cryptogamma_token()
    out = {"asset": asset, "ok": False}
    try:
        code, body = http_get(CG_SNAPSHOT.format(a=asset), {"Authorization": "Bearer " + tok, "Accept": "application/json"})
        body = body.replace(tok, "[redacted]") if tok else body
        d = json.loads(body)
        out.update(ok=True, http=code, snapshot=d)
    except urllib.error.HTTPError as e:
        out.update(http=e.code, error=f"HTTP {e.code}")
    except Exception as e:
        out.update(error=type(e).__name__)
    finally:
        tok = None
    try:
        _, html = http_get(CG_DASHBOARD.format(a=asset))
        out["grid"] = parse_grid(html)
    except Exception as e:
        out["grid"] = {"ok": False, "error": type(e).__name__}
    return out


def parse_grid(html):
    """Rebuild the dashboard strike-by-expiry grid from the page's streamed payload."""
    pushes = re.findall(r'self\.__next_f\.push\(\[1,(".*?")\]\)', html, flags=re.S)
    text = "".join(json.loads(p) for p in pushes)
    head = re.search(r'"children":"Strike"\}\],\[(.*?)\]\]\]\]', text, flags=re.S)
    expiries = [int(x) for x in re.findall(r'"children":\[(\d+),"d"\]', head.group(1))] if head else []
    parts = re.split(r'\["\$","div","(\d+)",\{"className":"flex","children":\[\["\$","div",null,\{"className":"w-20', text)
    rows = {}
    for k in range(1, len(parts), 2):
        strike = int(parts[k])
        vals = re.findall(r'"children":"(-?[\d.,]+[KM]?)"\}', parts[k + 1])
        nums = []
        for v in vals:
            mult = 1.0
            if v.endswith("K"):
                mult, v = 1e3, v[:-1]
            elif v.endswith("M"):
                mult, v = 1e6, v[:-1]
            nums.append(float(v.replace(",", "")) * mult)
        if expiries and len(nums) != len(expiries):
            continue
        rows[strike] = nums
    if not rows:
        return {"ok": False, "error": "grid not found"}
    totals = {k: sum(v) for k, v in rows.items()}
    return {"ok": True, "expiries_days": expiries, "rows": rows, "strike_totals": totals}


def key_strikes(grid, spot):
    if not grid or not grid.get("ok"):
        return None
    tot = grid["strike_totals"]
    pos = sorted([(k, v) for k, v in tot.items() if v > 0], key=lambda kv: kv[1], reverse=True)
    neg = sorted([(k, v) for k, v in tot.items() if v < 0], key=lambda kv: kv[1])
    top_abs = sorted(tot.items(), key=lambda kv: abs(kv[1]), reverse=True)[:5]
    return {
        "largest_positive": pos[:3],
        "largest_negative": neg[:3],
        "top_abs": top_abs,
        "above_spot_largest_positive": next(((k, v) for k, v in pos if k > spot), None),
        "below_spot_largest_negative": next(((k, v) for k, v in neg if k < spot), None),
    }


# ---------------- prices, vol, bands, tiers ----------------
def binance_spot(sym):
    _, body = http_get(f"https://data-api.binance.vision/api/v3/ticker/price?symbol={sym}")
    return float(json.loads(body)["price"])


def daily_closes(sym, limit=60):
    _, body = http_get(f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=1d&limit={limit}")
    now_ms = time.time() * 1000
    rows = json.loads(body)
    done = [(dt.datetime.fromtimestamp(r[0] / 1000, UTC).date(), float(r[4])) for r in rows if r[6] < now_ms]
    return done


def rv30(sym):
    c = daily_closes(sym)
    rets = [math.log(c[j][1] / c[j - 1][1]) for j in range(len(c) - 30, len(c))]
    return st.pstdev(rets) * math.sqrt(365) * 100, c[-1][0]


def deribit_dvol(cur):
    now = int(time.time())
    url = ("https://www.deribit.com/api/v2/public/get_volatility_index_data"
           f"?currency={cur}&start_timestamp={(now - 3 * 3600) * 1000}&end_timestamp={now * 1000}&resolution=3600")
    _, body = http_get(url)
    data = json.loads(body)["result"]["data"]
    last = data[-1]
    return float(last[4]), dt.datetime.fromtimestamp(last[0] / 1000, UTC)


def deribit_index(name):
    _, body = http_get(f"https://www.deribit.com/api/v2/public/get_index_price?index_name={name}")
    return float(json.loads(body)["result"]["index_price"])


def bands(S, vol_pct):
    out = {}
    for h in HORIZONS:
        sig = vol_pct / 100 * math.sqrt(h / 365)
        out[h] = {m: (S * math.exp(-m * sig), S * math.exp(m * sig), (math.exp(m * sig) - 1) * 100) for m in (1, 2)}
    return out


def tiers(S, mmr):
    return {L: (S * (1 - 1 / L) / (1 - mmr), S * (1 + 1 / L) / (1 + mmr)) for L in LEVERAGES}


def eth_mmr_live():
    """Read ETHUSDT tier-1 MMR from Binance's public bracket table; fall back to 0.4%."""
    try:
        d = http_post_json("https://www.binance.com/bapi/futures/v1/public/future/common/brackets", {})
        for b in d["data"]["brackets"]:
            if b["symbol"] == "ETHUSDT":
                return float(b["riskBrackets"][0]["bracketMaintenanceMarginRate"]), "Binance public USD-M bracket table (live)"
    except Exception:
        pass
    return 0.004, "stored value 0.4% (live bracket table unreachable)"


# ---------------- formatting ----------------
def fp(x, asset):
    if asset == "SOL":
        return f"${x:,.2f}"
    return f"${x:,.2f}" if asset == "ETH" else f"${x:,.0f}"


def fk(x):
    a = abs(x)
    s = "-" if x < 0 else "+"
    if a >= 1e6:
        return f"{s}{a / 1e6:.2f}M"
    if a >= 1e3:
        return f"{s}{a / 1e3:.2f}K"
    return f"{s}{a:,.0f}"


def band_table(b, asset):
    lines = ["| Horizon | ±1σ range | ±2σ range |", "|---|---|---|"]
    names = {1: "1 day", 2: "2 days", 3: "3 days", 7: "Week (7d)"}
    for h in HORIZONS:
        lo1, hi1, p1 = b[h][1]
        lo2, hi2, _ = b[h][2]
        lines.append(f"| {names[h]} | {fp(lo1, asset)}–{fp(hi1, asset)} (±{p1:.1f}%) | {fp(lo2, asset)}–{fp(hi2, asset)} |")
    return lines


def tier_table(t, asset):
    lines = ["| Leverage | Long liq | Short liq |", "|---|---|---|"]
    for L in LEVERAGES:
        lo, hi = t[L]
        lines.append(f"| {L}x | {fp(lo, asset)} | {fp(hi, asset)} |")
    return lines


def gamma_lines(cg, asset):
    L = []
    if not cg.get("ok"):
        L.append(f"- CryptoGamma {asset} snapshot: unavailable ({cg.get('error', 'unknown error')}).")
        return L
    d = cg["snapshot"]
    m, sq = d["metrics"], d["squeezeLevels"]
    gen = parse_iso(d["generatedAt"])
    spot = float(sq["currentPrice"])
    L.append(f"- Source: CryptoGamma {asset} snapshot, generated {est_label(gen)} (15-minute cache). Deribit options.")
    L.append(f"- {asset} spot (CryptoGamma): **{fp(spot, asset)}**")
    L.append(f"- Net gamma: **{fk(m['netGamma'])}** (call {fk(m['callGamma'])}, put {fk(m['putGamma'])})")
    L.append(f"- Bias shown: {str(m['bias']).lower()}, {m['callWeighted']}% call-weighted. Put/call ratio {m['putCallRatio']}.")
    ks = key_strikes(cg.get("grid"), spot)
    if ks:
        pos = ", ".join(f"{fp(k, asset)} {fk(v)}" for k, v in ks["largest_positive"]) or "none"
        neg = ", ".join(f"{fp(k, asset)} {fk(v)}" for k, v in ks["largest_negative"]) or "none"
        top = ", ".join(f"{fp(k, asset)} {fk(v)}" for k, v in ks["top_abs"])
        L.append(f"- Largest positive strikes, summed across the expiry grid: {pos}")
        L.append(f"- Largest negative strikes, summed across the expiry grid: {neg}")
        L.append(f"- Top strikes by absolute gamma: {top}")
    else:
        L.append("- Key strikes: dashboard strike grid unavailable on this pull.")
    L.append(f"- Squeeze support {fp(sq['support'], asset)}, resistance {fp(sq['resistance'], asset)}, breakout {fp(sq['breakout'], asset)}.")
    v, f, r = d.get("volatilityData", {}), d.get("flowData", {}), d.get("riskMetrics", {})
    if v:
        L.append(f"- CryptoGamma vol: realized {v.get('realizedVol')}%, implied {v.get('impliedVol')}%, premium {v.get('volPremium')}.")
    if r:
        L.append(f"- Risk: delta hedging {r.get('deltaHedging')}, squeeze risk {r.get('squeezeRisk')}, pin risk {r.get('pinRisk')}.")
    L.append("- Gamma-flip level: not shown by CryptoGamma.")
    return L


def build():
    now = dt.datetime.now(UTC)
    res = {"built_at_est": est_label(now), "gaps": []}

    # BTC
    btc_cg = cryptogamma("BTC")
    btc_spot = binance_spot("BTCUSDT")
    btc_dvol, btc_dvol_t = deribit_dvol("BTC")
    btc_rv, rv_day = rv30("BTCUSDT")
    res["BTC"] = {
        "cryptogamma": btc_cg, "spot_binance": btc_spot,
        "dvol": btc_dvol, "dvol_time_utc": btc_dvol_t.isoformat(), "rv30": btc_rv,
        "dvol_bands": bands(btc_spot, btc_dvol), "rv_bands": bands(btc_spot, btc_rv),
        "tiers": tiers(btc_spot, MMR["BTC"]), "mmr": MMR["BTC"],
    }

    # SOL (never CryptoGamma)
    sol_spot = binance_spot("SOLUSDT")
    sol_rv, _ = rv30("SOLUSDT")
    res["SOL"] = {
        "spot_binance": sol_spot, "rv30": sol_rv,
        "rv_bands": bands(sol_spot, sol_rv),
        "tiers": tiers(sol_spot, MMR["SOL"]), "mmr": MMR["SOL"],
        "gamma_source": "Deribit-based gamma and liquidation pipeline (CryptoGamma does not support SOL)",
    }

    # ETH
    eth_cg = cryptogamma("ETH")
    eth_spot = binance_spot("ETHUSDT")
    eth_idx = deribit_index("eth_usd")
    eth_dvol, eth_dvol_t = deribit_dvol("ETH")
    eth_rv, _ = rv30("ETHUSDT")
    eth_mmr, eth_mmr_src = eth_mmr_live()
    res["ETH"] = {
        "cryptogamma": eth_cg, "spot_binance": eth_spot, "deribit_index": eth_idx,
        "dvol": eth_dvol, "dvol_time_utc": eth_dvol_t.isoformat(), "rv30": eth_rv,
        "dvol_bands": bands(eth_spot, eth_dvol), "rv_bands": bands(eth_spot, eth_rv),
        "tiers": tiers(eth_spot, eth_mmr), "mmr": eth_mmr, "mmr_source": eth_mmr_src,
    }
    res["rv_last_completed_day"] = rv_day.isoformat()

    md = []
    md.append(f"# BTC / SOL / ETH market packet · {est_label(now)}")
    md.append("")
    md.append("Market data only. Built on demand. Spots are Binance spot via data-api.binance.vision.")
    md.append("")
    md.append("## BTC")
    md.append(f"- BTC spot (Binance): **{fp(btc_spot, 'BTC')}**")
    md += gamma_lines(btc_cg, "BTC")
    md.append(f"- BTC DVOL {btc_dvol:.2f} ({est_label(btc_dvol_t)}); 30d realized vol {btc_rv:.1f}%.")
    md.append("")
    md.append("BTC DVOL bands:")
    md += band_table(res["BTC"]["dvol_bands"], "BTC")
    md.append("")
    md.append(f"BTC liquidation tiers ({MMR_NOTE['BTC']}), formula long = Entry×(1−1/L)/(1−MMR), short = Entry×(1+1/L)/(1+MMR):")
    md += tier_table(res["BTC"]["tiers"], "BTC")
    md.append("")
    md.append("## SOL")
    md.append(f"- SOL spot (Binance): **{fp(sol_spot, 'SOL')}**")
    md.append("- SOL gamma: Deribit-based gamma and liquidation pipeline. CryptoGamma is not used for SOL.")
    md.append(f"- SOL 30d realized vol {sol_rv:.1f}% (through the {rv_day.isoformat()} UTC daily close).")
    md.append("")
    md.append("SOL realized-vol bands (RV30):")
    md += band_table(res["SOL"]["rv_bands"], "SOL")
    md.append("")
    md.append(f"SOL liquidation tiers ({MMR_NOTE['SOL']}):")
    md += tier_table(res["SOL"]["tiers"], "SOL")
    md.append("")
    md.append("## ETH")
    md.append(f"- ETH spot (Binance): **{fp(eth_spot, 'ETH')}**; Deribit ETH index {fp(eth_idx, 'ETH')}.")
    md += gamma_lines(eth_cg, "ETH")
    md.append(f"- ETH DVOL {eth_dvol:.2f} (Deribit, {est_label(eth_dvol_t)}); 30d realized vol {eth_rv:.1f}% (through the {rv_day.isoformat()} UTC daily close).")
    md.append("")
    md.append("ETH DVOL bands:")
    md += band_table(res["ETH"]["dvol_bands"], "ETH")
    md.append("")
    md.append("ETH realized-vol bands (RV30):")
    md += band_table(res["ETH"]["rv_bands"], "ETH")
    md.append("")
    md.append(f"ETH liquidation tiers (MMR {eth_mmr * 100:.2f}%, {eth_mmr_src}), formula long = Entry×(1−1/L)/(1−MMR), short = Entry×(1+1/L)/(1+MMR):")
    md += tier_table(res["ETH"]["tiers"], "ETH")
    md.append("")
    return res, "\n".join(md) + "\n"


def guard(path):
    rp = os.path.realpath(path)
    root = _packet_root()
    history_prefix = os.path.join(root, "history") + os.sep
    packets_prefix = os.path.join(root, "evaluator_packets") + os.sep
    if rp in _protected_paths() or rp.startswith(history_prefix) or history_prefix.rstrip(os.sep) in rp:
        sys.exit(f"refusing to write protected output: {rp}")
    base = os.path.basename(rp)
    if rp.startswith(packets_prefix) and not base.startswith("test_"):
        sys.exit(f"refusing to overwrite saved evaluator packets: {rp}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    guard(a.out)
    if a.json:
        guard(a.json)
    res, md = build()
    tok = load_cryptogamma_token()
    if tok and (tok in md or tok in json.dumps(res, default=str)):
        sys.exit("token leak check failed; nothing written")
    tok = None
    with open(a.out, "w") as f:
        f.write(md)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, indent=1, default=str)
    print(md)
    print(f"written: {a.out}" + (f" and {a.json}" if a.json else ""))


if __name__ == "__main__":
    main()

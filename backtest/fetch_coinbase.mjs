
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = process.env.TRADING_TEAM_ROOT
  ? path.resolve(process.env.TRADING_TEAM_ROOT)
  : path.resolve(SCRIPT_DIR, "..");
const RDR_DIR = process.env.RDR_DIR
  ? path.resolve(process.env.RDR_DIR)
  : path.join(REPO_ROOT, "data", "rdr");
const OUT_DIR = process.env.COINBASE_OUT_DIR
  ? path.resolve(process.env.COINBASE_OUT_DIR)
  : path.join(RDR_DIR, "buckets", "coinbase_spot");
fs.mkdirSync(OUT_DIR, { recursive: true });
const STATE_FILE = path.join(OUT_DIR, "state.json");
const BUCKETS_FILE = path.join(OUT_DIR, "buckets_5m.csv");

const STOP_TS_MS = Date.UTC(2024, 0, 1, 0, 0, 0); // 2024-01-01T00:00:00Z
const TARGET_RPS = 3.5; // stay safely <= 8 req/s
const MIN_INTERVAL_MS = Math.ceil(1000 / TARGET_RPS);

// Map bucket_sec -> { buyUsd, sellUsd, volBtc, count, firstTs, open, high, low, lastTs, close }
const buckets = new Map();

function loadExisting() {
  if (fs.existsSync(BUCKETS_FILE)) {
    const lines = fs.readFileSync(BUCKETS_FILE, "utf8").trim().split("\n");
    for (let i = 1; i < lines.length; i++) {
      const p = lines[i].split(",");
      if (p.length < 10) continue;
      buckets.set(Number(p[0]), {
        buyUsd: Number(p[1]),
        sellUsd: Number(p[2]),
        volBtc: Number(p[3]),
        count: Number(p[4]),
        open: Number(p[5]),
        high: Number(p[6]),
        low: Number(p[7]),
        close: Number(p[8]),
        firstTs: Number(p[9]),
        lastTs: Number(p[10] || p[9]),
      });
    }
  }
  if (fs.existsSync(STATE_FILE)) {
    return JSON.parse(fs.readFileSync(STATE_FILE, "utf8"));
  }
  return { after: null, pages: 0, trades: 0, oldestTime: null, newestTime: null, errors: 0, startedAt: new Date().toISOString() };
}

function saveCheckpoint(state) {
  const keys = [...buckets.keys()].sort((a, b) => a - b);
  const lines = ["bucket_ts,buy_usd,sell_usd,vol_btc,trades,open,high,low,close,first_ts,last_ts"];
  for (const k of keys) {
    const b = buckets.get(k);
    lines.push([k, b.buyUsd.toFixed(4), b.sellUsd.toFixed(4), b.volBtc.toFixed(8), b.count, b.open, b.high, b.low, b.close, b.firstTs, b.lastTs].join(","));
  }
  fs.writeFileSync(BUCKETS_FILE + ".tmp", lines.join("\n") + "\n");
  fs.renameSync(BUCKETS_FILE + ".tmp", BUCKETS_FILE);
  state.updatedAt = new Date().toISOString();
  state.bucketCount = buckets.size;
  fs.writeFileSync(STATE_FILE + ".tmp", JSON.stringify(state, null, 2));
  fs.renameSync(STATE_FILE + ".tmp", STATE_FILE);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function run() {
  const state = loadExisting();
  let lastReqAt = 0;
  let backoffMs = 1000;
  let running = true;

  process.on("SIGTERM", () => { running = false; });
  process.on("SIGINT", () => { running = false; });

  console.log("Starting Coinbase backfill from state:", JSON.stringify(state));

  while (running) {
    const now = Date.now();
    const wait = MIN_INTERVAL_MS - (now - lastReqAt);
    if (wait > 0) await sleep(wait);
    lastReqAt = Date.now();

    const url = state.after
      ? `https://api.exchange.coinbase.com/products/BTC-USD/trades?limit=1000&after=${state.after}`
      : "https://api.exchange.coinbase.com/products/BTC-USD/trades?limit=1000";

    try {
      const resp = await fetch(url, {
        headers: { "User-Agent": "btc-rdr-research/1.0", "Accept": "application/json" },
        signal: AbortSignal.timeout(15000),
      });
      if (resp.status === 429 || resp.status >= 500) {
        state.errors++;
        console.error(`HTTP ${resp.status}, backing off ${backoffMs}ms`);
        await sleep(backoffMs);
        backoffMs = Math.min(backoffMs * 2, 30000);
        continue;
      }
      if (!resp.ok) {
        state.errors++;
        console.error(`Unexpected HTTP ${resp.status}: ${await resp.text()}`);
        await sleep(5000);
        continue;
      }
      backoffMs = 1000;
      const arr = await resp.json();
      if (!Array.isArray(arr) || arr.length === 0) {
        console.log("Empty page reached, stopping.");
        break;
      }

      let minTsMs = Infinity;
      for (const t of arr) {
        const tsMs = Date.parse(t.time);
        if (tsMs < minTsMs) minTsMs = tsMs;
        if (!state.newestTime || t.time > state.newestTime) state.newestTime = t.time;
        if (!state.oldestTime || t.time < state.oldestTime) state.oldestTime = t.time;
        if (tsMs < STOP_TS_MS) continue;

        const price = Number(t.price);
        const size = Number(t.size);
        const notional = price * size;
        const bucketTs = Math.floor(tsMs / 300000) * 300;
        let b = buckets.get(bucketTs);
        if (!b) {
          b = { buyUsd: 0, sellUsd: 0, volBtc: 0, count: 0, open: price, high: price, low: price, close: price, firstTs: tsMs, lastTs: tsMs };
          buckets.set(bucketTs, b);
        }
        // Coinbase: side is MAKER side -> side === "sell" means taker BUY
        if (t.side === "sell") b.buyUsd += notional;
        else b.sellUsd += notional;
        b.volBtc += size;
        b.count += 1;
        if (price > b.high) b.high = price;
        if (price < b.low) b.low = price;
        if (tsMs < b.firstTs) { b.firstTs = tsMs; b.open = price; }
        if (tsMs > b.lastTs) { b.lastTs = tsMs; b.close = price; }
      }

      state.pages++;
      state.trades += arr.length;
      const cbAfter = resp.headers.get("cb-after");
      const oldestId = arr[arr.length - 1].trade_id;
      state.after = cbAfter || String(oldestId);

      if (state.pages % 50 === 0) {
        saveCheckpoint(state);
        console.log(`[CB] pages=${state.pages} trades=${state.trades} oldest=${state.oldestTime} buckets=${buckets.size}`);
      }

      if (minTsMs < STOP_TS_MS) {
        console.log("Reached 2024-01-01! Done.");
        break;
      }
    } catch (e) {
      state.errors++;
      console.error("Fetch error:", e?.message || e);
      await sleep(backoffMs);
      backoffMs = Math.min(backoffMs * 2, 30000);
    }
  }

  saveCheckpoint(state);
  console.log("Coinbase backfill saved and exited cleanly.", JSON.stringify(state));
}

run();

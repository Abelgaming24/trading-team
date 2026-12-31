
const endpoints = [
  {
    name: "binance_spot_main",
    url: "wss://stream.binance.com:9443/ws/btcusdt@aggTrade",
    subscribe: null,
    isTrade: (msg) => msg && msg.e === "aggTrade",
  },
  {
    name: "binance_spot_vision",
    url: "wss://data-stream.binance.vision/ws/btcusdt@aggTrade",
    subscribe: null,
    isTrade: (msg) => msg && msg.e === "aggTrade",
  },
  {
    name: "binance_usdm_perp",
    url: "wss://fstream.binance.com/ws/btcusdt@aggTrade",
    subscribe: null,
    isTrade: (msg) => msg && msg.e === "aggTrade",
  },
  {
    name: "bybit_spot",
    url: "wss://stream.bybit.com/v5/public/spot",
    subscribe: JSON.stringify({ op: "subscribe", args: ["publicTrade.BTCUSDT"] }),
    isTrade: (msg) => msg && msg.topic === "publicTrade.BTCUSDT" && Array.isArray(msg.data),
  },
  {
    name: "bybit_linear",
    url: "wss://stream.bybit.com/v5/public/linear",
    subscribe: JSON.stringify({ op: "subscribe", args: ["publicTrade.BTCUSDT"] }),
    isTrade: (msg) => msg && msg.topic === "publicTrade.BTCUSDT" && Array.isArray(msg.data),
  },
  {
    name: "coinbase_spot",
    url: "wss://ws-feed.exchange.coinbase.com",
    subscribe: JSON.stringify({ type: "subscribe", product_ids: ["BTC-USD"], channels: ["matches"] }),
    isTrade: (msg) => msg && (msg.type === "match" || msg.type === "last_match"),
  },
];

async function testOne(ep, durationMs = 30000) {
  const res = {
    name: ep.name,
    url: ep.url,
    connected: false,
    subscribed: ep.subscribe === null ? "n/a (stream URL)" : false,
    messagesReceived: 0,
    tradesReceived: 0,
    firstTradeSample: null,
    subscribeAck: null,
    closeCode: null,
    closeReason: null,
    error: null,
    elapsedMs: 0,
  };
  const t0 = Date.now();
  return new Promise((resolve) => {
    let done = false;
    let ws;
    const finish = () => {
      if (done) return;
      done = true;
      res.elapsedMs = Date.now() - t0;
      try { if (ws && ws.readyState === WebSocket.OPEN) ws.close(1000, "test done"); } catch {}
      resolve(res);
    };
    const timer = setTimeout(finish, durationMs);
    try {
      ws = new WebSocket(ep.url);
    } catch (e) {
      res.error = String(e?.message || e);
      clearTimeout(timer);
      return finish();
    }
    ws.addEventListener("open", () => {
      res.connected = true;
      if (ep.subscribe) {
        try {
          ws.send(ep.subscribe);
        } catch (e) {
          res.error = "send failed: " + String(e?.message || e);
        }
      }
    });
    ws.addEventListener("message", (ev) => {
      res.messagesReceived++;
      try {
        const data = JSON.parse(typeof ev.data === "string" ? ev.data : ev.data.toString());
        if (ep.subscribe && !res.subscribed) {
          if (data.op === "subscribe" && data.success) {
            res.subscribed = true;
            res.subscribeAck = data;
          } else if (data.type === "subscriptions") {
            res.subscribed = true;
            res.subscribeAck = data;
          }
        }
        if (ep.isTrade(data)) {
          res.tradesReceived++;
          if (!res.firstTradeSample) {
            res.firstTradeSample = data;
          }
        }
      } catch {}
    });
    ws.addEventListener("error", (ev) => {
      const msg = ev?.error?.message || ev?.message || "WebSocket error";
      const cause = ev?.error?.cause ? String(ev.error.cause) : "";
      res.error = cause ? msg + " (" + cause + ")" : msg;
    });
    ws.addEventListener("close", (ev) => {
      res.closeCode = ev.code;
      res.closeReason = ev.reason || "";
      clearTimeout(timer);
      finish();
    });
  });
}

const results = await Promise.all(endpoints.map((ep) => testOne(ep, 30000)));
console.log(JSON.stringify(results, null, 2));

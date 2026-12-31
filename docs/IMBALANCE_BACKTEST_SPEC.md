# Spot-minus-perp imbalance backtest (spec)
Per venue: leg imbalance = taker delta / that venue's total taker volume in the window (bounded -1..+1).
spot leg = volume-weighted across spot venues; perp leg = same across perp venues; signal = spot - perp.
Venues: Binance + Bybit spot and perp (historical trade files); Coinbase spot backfill only with maker-side flip verified (taker buy = side "sell"), else excluded.
Optional liquidation filter by trade size (report with/without).
Scoring: exits only. Divergence = new 24h high with signal lower high, or signal collapse on rising price. X = 1.5%/3%, N = 4/12/24h vs no-divergence baseline. Thresholds calibrated on 2024-25 only, per asset (BTC, SOL, ETH). Score 2024, 2025, 2026 separately; pass only if all beat baseline.
Variant: OI + basis gate (rising OI and basis above 30-day median), gated vs ungated side by side.
No live execution.

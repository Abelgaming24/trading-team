# Kamino Paper Trading Team (draft, not built)
Separate from Bryan's existing position (never read). Fictional balance. Kamino-style Multiply/lending mechanics only.
Members: Paper Desk Lead (ledger, daily report, Risk & Exit seat inside), market feed from Trade-GEX Monitor (BTC/SOL/ETH market data) and public Kamino rates, PaperExecutor (simulated fills vs public prices).
Approval: batch APPROVAL NEEDED card in Grok Bot chat only; 30-min timeout; expired = nothing executes; undelivered card = batch voided. Standing rules only for risk-reducing moves; opening/adding always needs a batch. Rebalance-swap: TP close auto, new entry needs batch unless a named pre-approved setup.
Exits: multi-indicator confluence (Wyckoff, CVD/imbalance, RSI, patterns, options, OI), >=2 families agree, adjustable weights; log alternate thresholds.
Daily report: start/end balance, positions, trades (W/L/vetoed), yield accrued, risk check (max LTV <=50%, lev <=2.0x), equity curve.
Executor interface: PaperExecutor now; LiveKaminoExecutor later only prepares unsigned transactions (Phantom deep link) after Bryan's per-session go-ahead and a dedicated small wallet. Bots never hold keys.

# Trading team standing rules (Bryan Ford)
- Paper trading only until Bryan explicitly approves live mode each session. No bot ever signs or broadcasts a transaction; live trades are prepared as unsigned proposals Bryan signs in his own wallet.
- No private keys, seed phrases, or wallet exports anywhere in this repo, in bot instructions, or in files bots can read.
- No exchange or wallet connectors on trading bots.
- Never copy code, prompts, rules, thresholds, or configs from external articles, posts, or repos. Ideas only; write everything from scratch.
- Bryan's existing Kamino Multiply position is off-limits: no monitoring, evaluation, or reporting. Kamino remains the venue for new (paper or approved-live) trades.
- Risk & Exit can only shrink or veto. Hard rule: never above 2.0x leverage or 50% LTV, paper included.
- Usage: routines wake at most hourly, prefer event triggers; every task has scope, finish line, stop rule.

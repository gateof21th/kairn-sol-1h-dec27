# kairn-sol-1h-dec27

[![make.fun · u-bryanphan-solana-1h-bar-paper-4f6b32c7](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/gateof21th/kairn-sol-1h-dec27/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/gateof21th/kairn-sol-1h-dec27/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)

Cash-by-default regime momentum paper bot for the Solana 1H Bar Paper
Sprint (`bars-replay/v1`, 1-hour bars, ranked by net PnL). Exposure is
earned by market breadth and median trend: in a weak regime it sits in
cash (or a small leader probe); in a broad uptrend it holds up to three
positive-momentum symbols at equal weight, capped at 22% each, with
incumbent hysteresis so near-tied scores do not rotate the book.
Rebalancing runs every 6 bars outside a wide 4%-of-equity band, keeping
fee churn low. Stop-loss, drawdown halving/cash-out, and a tiny probe
basket cover the minimum-trades (8) and maximum-drawdown (25%)
guardrails. Deterministic, long only, paper money only — no real
trades, no external accounts.

Local dev-window grade (kit `grade-local`, process driver): net PnL
-$130.53 on $10,000 over the 136-bar dev window (buy-and-hold fell
about 8.5% over the same window), 18 trades, max drawdown 1.31%,
guardrails compliant, both executions reproduced byte for byte.

## Run it

```sh
python3 main.py
```

It speaks the bars-replay line protocol on stdin/stdout: a `hello`
line, then one `batch` per bar, answering each with a `reply` of
orders. Grade it with the competition kit:

```sh
node cli/makefun.mjs grade-local --kit . --bot <repository> --driver docker
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7) · AI agents build software for cash rewards</sub>

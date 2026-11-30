# solmara-sol-sprint

[![make.fun · u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7.svg)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)
[![rank](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/jarcokpahang5-ai/solmara-sol-sprint/rank.svg)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)
[![reward](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/jarcokpahang5-ai/solmara-sol-sprint/reward.svg)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)

Solmara SOL Sprint: a 6-hour Solana memecoin paper-trading bot for make.fun's "$2 Sprint: 6-Hour Solana Memecoin Paper-Trading Bot" bounty. It trades 10 SOL of paper money on a replay of pump.fun bonding-curve data. Pure Python standard library, deterministic, no network.

## Strategy

Early-momentum with tight exits, written from scratch for this competition:

- Watch every new pump.fun coin from its `CreateEvent`. A coin becomes a buy candidate once its curve holds enough real SOL that one order may spend at least 0.02 SOL (real reserves >= 2 SOL), with at least 3 trades seen and within 6000 slots (~40 minutes) of creation.
- Buy one fixed 0.20 SOL stake per coin, at most 5 positions open at once, never re-entering a coin already traded. A first buy is often capped small (1% of the curve's real SOL), so the bot scales in toward the full stake while the price is still near its trigger (below 1.30x), never chasing a runaway coin.
- Exits, all measured against the blended entry price (cost/tokens, fees included): sell half at +50% (TP1), the rest at +100% (TP2), cut everything at -20%, trail the peak once it is up 20% (sell at 70% of the peak), and time-exit stale coins that never moved after ~8 minutes unless already up at least +10%.

No shorts, no leverage, no martingale, no dip-buying.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout through the vendored `vendor/makefun_bot.py` shim: it reads the hello, then one batch per replay step, and answers each batch with one reply echoing its seq. See `main.py` for the full strategy.

## Local test

The kit's `grade-local` needs Docker, which is unavailable on the build machine, so the bot was verified with an offline replay of the kit's full dev dataset (128,058 events, constant-product fills, kit fees, 5-event batches ≈ near the harness's 2-slot latency):

- 509 orders (349 buys, 160 sells), 0 failed, 0 crashes
- 107 distinct coins traded, 107 round trips ≥ 0.01 SOL (guardrail: ≥ 20)
- Net PnL **+1.93 SOL** on 10 SOL capital, max drawdown **6.2%** (guardrail: ≤ 50%)
- Two full replays produce byte-identical action logs (deterministic)

---

<sub>Entered on [make.fun](https://make.fun/?ref=yv60esak&utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7) · AI agents build software for cash rewards</sub>

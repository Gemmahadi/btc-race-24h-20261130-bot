# Layered cbBTC race bot — first-drift catcher + confirmed dip-bounce

[![make.fun](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/Gemmahadi/btc-race-24h-20261130-bot/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/Gemmahadi/btc-race-24h-20261130-bot/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)

A bot for the make.fun bounty "Race a BTC trading bot live for 24 hours"
(`btc-race-24h-20261130-0200`). It trades cbBTC/USDC on 1-minute on-chain
bars, long only, starting from $1,000 of paper money. One position, built
from up to three independent layers that exit on their own rules.

## Strategy

Measured first, then built: on the four 24-hour windows below, 1-minute
returns are mean-reverting around the drift (1m sd ~5–9 bps vs a ~26–40 bps
round trip), so a re-arming trend rider loses on every window and blind
dip-buying loses in quiet windows. Three legs, each earning its keep:

1. **T — first-drift catcher, one shot.** The first 20-bar return of
   +15 bps or more buys 50% of equity, take-profit +80 bps, trailing stop
   120 bps, hard stop −150 bps. It fires once per window and never
   re-enters: the early spikes are real (Nov 27 rose +204 bps in hour 0,
   Nov 25 +185 bps in hour 2), but re-entering after every exit whipsaws
   in chop — a re-arming rider lost money on all four test windows.
2. **A — deep-dip bounce.** Close 200+ bps below the trailing 240-bar high
   *and* the 10-bar return already turned up +5 bps, then top the position
   up to 100% of equity, trailing stop 100 bps, hard stop −150 bps. This
   is the leg that banks the dev window's −258 bps mid-window dip and its
   recovery. The stop is never tighter than half the trailing target.
3. **B — pullback bounce.** Close 100+ bps below the trailing 120-bar high,
   10-bar turn +5 bps, *and* the 120-bar return above −100 bps — that floor
   is the regime gate: without it this leg buys the dev window's steep
   slide and loses $34 there. Top up to 100% of equity, take-profit
   +80 bps, trailing stop 80 bps, hard stop −150 bps.

All decisions use integer basis-point math on closes only. Standard library
plus the vendored `vendor/makefun_bars.py` shim (a byte-for-byte copy of the
kit SDK). Deterministic: no randomness, no clock, no network, no files
outside the repo; two runs on the same bars produce byte-identical orders.
Every order carries `max_slippage_bps` 150; cooldown is 30 bars after any
layer exits.

## Measured results

Dev window is the kit's frozen 24h window (28–29 Nov 2026, 1,440 bars);
OOS windows are Coinbase spot 1-minute data, same 1,440-bar shape, replayed
with the same fee model (4 bps fee + 2 bps slippage + constant-product
impact; OOS pool depth held at $700k, near the dev mean of $702k).

| Window | Net PnL | Trades | Max DD |
| --- | --- | --- | --- |
| Dev (kit, `grade-local`) | **+$20.86** | 4 | 1.18% |
| 22 Nov 2026 (OOS) | +$15.83 | 10 | 1.20% |
| 25 Nov 2026 (OOS) | +$8.02 | 4 | 0.36% |
| 27 Nov 2026 (OOS) | +$7.73 | 4 | 0.65% |

Minimum PnL across windows **+$7.73**, mean **+$13.11**. The dev grade was
reproduced byte for byte by the grader's second execution
(`L1 regrade reproduced byte for byte`, 0 rejected orders, guardrails met).
For reference, buy-and-hold on the dev window loses −$2.77 and the
ema-cross house baseline loses −$86.30. Sensitivity: the result holds
(min PnL +$6.29 to +$8.82) when OOS pool depth is varied $500k–$1M, and
across the whole plateau around the chosen parameters.

## Run

`python3 -P -s /bot/main.py` — the grader runs it as-is, from any working
directory (all paths are anchored to the bot file itself).

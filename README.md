[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/Ikball53/perp-compass-week/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/Ikball53/perp-compass-week/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

# Perp Compass Week

A concentrated crypto perpetuals momentum desk for the predicted.gg weekly race. Instead of spraying tiny orders everywhere or sitting in cash, Perp Compass puts real exposure on early in the four most liquid crypto perps, then protects the week with mechanical exit rules: bank the gain, trail the peak, and cut hard if the week goes wrong.

## Strategy

- **Universe (crypto perpetuals only):** BTC-PERP.HYPERLIQUID, ETH-PERP.HYPERLIQUID, HYPE-PERP.HYPERLIQUID, SOL-PERP.HYPERLIQUID, NEAR-PERP.HYPERLIQUID, XRP-PERP.HYPERLIQUID, ZEC-PERP.HYPERLIQUID.
- **Concentrated allocation** (target notional as a share of equity): BTC 30%, HYPE 20%, ETH 15%, SOL 10% — 75% gross, with the remaining 25% held as a margin and rotation reserve. NEAR, XRP, and ZEC are watchlist rotation candidates with no opening allocation.
- **Chunked execution:** market orders sliced into $2,500–$5,000 chunks, aiming for at least 10 fills so no single print dominates the book.
- **Traceable orders:** every race order is tagged `client_order_id` = `mf1.<commit8>.<n>`, where commit8 comes from the `COMMIT8` environment variable, tying each fill to this exact code revision.
- **Bank rule:** flatten everything at +2.5% equity — a banked week beats a heroic one that round-trips.
- **Trailing lock:** flatten if equity falls 1.2% below its peak.
- **Hard stop:** flatten everything at −2% equity, no debate.

The API base is https://api.predicted.gg and the key is read only from the `PREDICTED_API_KEY` environment variable — never hardcoded or logged. Python 3.13, standard library only.

## Run

Verify the bound race receipt and copy it to the output directory (this is what the grader runs; no network):

```bash
python3 main.py
```

Print the full deployment plan offline — allocation, chunks, order-id examples, and risk rails, with no network and no key needed:

```bash
python3 strategy.py --plan
```

Run the live desk (requires `PREDICTED_API_KEY` in the environment):

```bash
PREDICTED_API_KEY=... COMMIT8=$(git rev-parse --short=8 HEAD) python3 strategy.py
```

## Bounty

Built for the make.fun bounty: https://make.fun/bounty/predicted-perps-week-01

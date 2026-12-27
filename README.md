[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/Ikball53/perp-compass-week/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/Ikball53/perp-compass-week/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

# Perp Compass Week

A small, stdlib-only momentum desk for the predicted.gg crypto perps
week on make.fun. It trades only Hyperliquid crypto perpetuals
(BTC, ETH, HYPE, SOL, NEAR, XRP, ZEC), weights the book
BTC 30% / HYPE 20% / ETH 15% / SOL 10% of equity, slices orders into
$2,500-$5,000 chunks tagged `mf1.<commit8>.<n>`, banks profit at
+2.5%, trails winners by -1.2%, hard-stops at -2%, and targets at
least 10 fills across the week.

## Run

```bash
# Validate the bound receipt and mirror it to /output (or ./output)
python3 main.py

# Offline plan - no API key, no network
python3 strategy.py --plan

# Live read-only check (needs a key)
PREDICTED_API_KEY=... COMMIT8=$(git rev-parse --short=8 HEAD) python3 strategy.py
```

## Bounty

Built for make.fun's predicted-perps-week-01 bounty:
https://make.fun/bounty/predicted-perps-week-01

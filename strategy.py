#!/usr/bin/env python3
"""Perp Compass - a small momentum desk for predicted.gg crypto perps.

Design notes
------------
Only crypto perpetuals on Hyperliquid are traded, ever.  The book is
split by target weight of equity (BTC heaviest, then HYPE, ETH, SOL),
orders are sliced into modest chunks so a single fill cannot dominate
the week, and every client order id carries a tag that ties fills back
to the exact commit that produced them.

Risk is deliberately boring: bank profits early, trail winners, and
cut anything that runs too far against us.  The desk aims for at least
ten fills across the week so the result reflects a strategy rather
than one lucky ticket.

Run ``python3 strategy.py --plan`` for an offline printout that needs
no API key and touches no network.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_BASE", "https://predicted.gg/api")
API_KEY_ENV = "PREDICTED_API_KEY"
COMMIT_ENV = "COMMIT8"

# Every symbol this desk may touch.  All are crypto perpetuals; the
# asset_class guard below rejects anything else the API might list.
INSTRUMENTS = (
    "BTC-PERP.HYPERLIQUID",
    "ETH-PERP.HYPERLIQUID",
    "HYPE-PERP.HYPERLIQUID",
    "SOL-PERP.HYPERLIQUID",
    "NEAR-PERP.HYPERLIQUID",
    "XRP-PERP.HYPERLIQUID",
    "ZEC-PERP.HYPERLIQUID",
)
ALLOWED_ASSET_CLASS = "crypto"
ALLOWED_KIND = "perp"

# Target share of equity per symbol (percent).  The remainder stays in
# cash as margin buffer; NEAR/XRP/ZEC are watchlist-only this week.
TARGET_WEIGHT_PCT = {
    "BTC-PERP.HYPERLIQUID": 30.0,
    "HYPE-PERP.HYPERLIQUID": 20.0,
    "ETH-PERP.HYPERLIQUID": 15.0,
    "SOL-PERP.HYPERLIQUID": 10.0,
}

CHUNK_MIN_USD = 2500.0
CHUNK_MAX_USD = 5000.0
BANK_PROFIT_PCT = 2.5      # take profit once a position is up this much
TRAILING_STOP_PCT = 1.2    # exit if price retraces this far from the peak
HARD_STOP_PCT = 2.0        # unconditional exit beyond this loss
MIN_FILLS = 10             # minimum fills targeted across the week


def commit_tag():
    """Short commit stamp embedded in every client order id."""
    raw = (os.environ.get(COMMIT_ENV) or "devbuild").strip().lower()
    cleaned = "".join(ch for ch in raw if ch.isalnum()) or "devbuild"
    return cleaned[:8]


def client_order_tag(sequence):
    """Build the mf1.<commit8>.<n> tag for the nth order."""
    return f"mf1.{commit_tag()}.{sequence}"


def is_tradeable(instrument):
    """True only for crypto perps on our allow-list."""
    if not isinstance(instrument, dict):
        return False
    symbol = instrument.get("symbol") or instrument.get("instrument") or ""
    asset_class = str(instrument.get("asset_class") or "").lower()
    kind = str(instrument.get("kind") or instrument.get("type") or "").lower()
    if symbol not in INSTRUMENTS:
        return False
    if asset_class and asset_class != ALLOWED_ASSET_CLASS:
        return False
    if kind and ALLOWED_KIND not in kind:
        return False
    return True


def slice_chunks(notional_usd):
    """Split a target notional into balanced $2,500-$5,000 chunks."""
    if notional_usd < CHUNK_MIN_USD:
        return []
    count = int(-(-float(notional_usd) // CHUNK_MAX_USD))  # ceil
    while count > 1 and notional_usd / count < CHUNK_MIN_USD:
        count -= 1
    each = round(float(notional_usd) / count, 2)
    chunks = [each] * count
    # Absorb rounding drift into the final chunk.
    chunks[-1] = round(float(notional_usd) - each * (count - 1), 2)
    return chunks


def build_plan(equity_usd):
    """Offline plan: weights, notionals and chunking per symbol."""
    rows = []
    sequence = 0
    for symbol, weight in TARGET_WEIGHT_PCT.items():
        notional = equity_usd * weight / 100.0
        chunks = slice_chunks(notional)
        tags = []
        for _ in chunks:
            sequence += 1
            tags.append(client_order_tag(sequence))
        rows.append(
            {
                "symbol": symbol,
                "asset_class": ALLOWED_ASSET_CLASS,
                "kind": ALLOWED_KIND,
                "weight_pct": weight,
                "notional_usd": round(notional, 2),
                "chunks_usd": chunks,
                "client_order_ids": tags,
            }
        )
    return {
        "equity_usd": equity_usd,
        "watchlist": [s for s in INSTRUMENTS if s not in TARGET_WEIGHT_PCT],
        "rows": rows,
        "planned_fills": sequence,
        "min_fills": MIN_FILLS,
        "risk": {
            "bank_profit_pct": BANK_PROFIT_PCT,
            "trailing_stop_pct": TRAILING_STOP_PCT,
            "hard_stop_pct": HARD_STOP_PCT,
            "chunk_min_usd": CHUNK_MIN_USD,
            "chunk_max_usd": CHUNK_MAX_USD,
        },
    }


def exit_signal(entry_price, peak_price, current_price, side="long"):
    """Decide whether an open position should be closed.

    Returns a short reason string, or None to keep holding.  Works for
    longs; shorts mirror the percentages.
    """
    if entry_price <= 0 or current_price <= 0:
        return None
    direction = 1.0 if side == "long" else -1.0
    pnl_pct = direction * (current_price - entry_price) / entry_price * 100.0
    if pnl_pct <= -HARD_STOP_PCT:
        return "hard_stop"
    if pnl_pct >= BANK_PROFIT_PCT:
        return "bank_profit"
    if peak_price and peak_price > 0:
        retrace_pct = direction * (peak_price - current_price) / peak_price * 100.0
        peak_pnl_pct = direction * (peak_price - entry_price) / entry_price * 100.0
        if peak_pnl_pct > 0 and retrace_pct >= TRAILING_STOP_PCT:
            return "trailing_stop"
    return None


class PredictedClient:
    """Thin urllib wrapper around the predicted.gg REST API."""

    def __init__(self, api_key=None, base_url=API_BASE, timeout=20):
        self.api_key = api_key or os.environ.get(API_KEY_ENV, "")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method, path, payload=None):
        if not self.api_key:
            raise RuntimeError(f"set {API_KEY_ENV} before calling the API")
        url = f"{self.base_url}/{path.lstrip('/')}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", f"Bearer {self.api_key}")
        request.add_header("Accept", "application/json")
        if body is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"{method} {path} failed: {exc.reason}") from exc

    def instruments(self):
        """List instruments, filtered to tradeable crypto perps."""
        data = self._request("GET", "/instruments")
        items = data.get("instruments", data) if isinstance(data, dict) else data
        return [item for item in items if is_tradeable(item)]

    def positions(self):
        return self._request("GET", "/positions")

    def equity(self):
        return self._request("GET", "/equity")

    def place_order(self, symbol, side, notional_usd, sequence):
        if symbol not in INSTRUMENTS:
            raise ValueError(f"{symbol} is not on the crypto perp allow-list")
        if not (CHUNK_MIN_USD <= notional_usd <= CHUNK_MAX_USD):
            raise ValueError(
                f"chunk ${notional_usd} outside ${CHUNK_MIN_USD}-${CHUNK_MAX_USD}"
            )
        payload = {
            "symbol": symbol,
            "asset_class": ALLOWED_ASSET_CLASS,
            "kind": ALLOWED_KIND,
            "side": side,
            "notional_usd": notional_usd,
            "client_order_id": client_order_tag(sequence),
        }
        return self._request("POST", "/orders", payload)


def print_plan(equity_usd):
    plan = build_plan(equity_usd)
    print("Perp Compass - offline plan (no network, no key needed)")
    print(f"  equity assumed: ${plan['equity_usd']:,.2f}")
    print(f"  commit tag: mf1.{commit_tag()}.<n>")
    for row in plan["rows"]:
        chunks = ", ".join(f"${c:,.0f}" for c in row["chunks_usd"]) or "below chunk minimum"
        print(
            f"  {row['symbol']:<24} {row['weight_pct']:>4.0f}%  "
            f"${row['notional_usd']:>10,.2f}  chunks: {chunks}"
        )
    print(f"  watchlist only: {', '.join(plan['watchlist'])}")
    risk = plan["risk"]
    print(
        f"  risk: bank +{risk['bank_profit_pct']}%, "
        f"trailing -{risk['trailing_stop_pct']}%, hard -{risk['hard_stop_pct']}%"
    )
    print(f"  planned fills: {plan['planned_fills']} (target >= {plan['min_fills']})")
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description="Perp Compass momentum desk")
    parser.add_argument("--plan", action="store_true", help="offline plan, no API calls")
    parser.add_argument("--equity", type=float, default=100000.0, help="equity for --plan")
    args = parser.parse_args(argv)

    if args.plan:
        print_plan(args.equity)
        return 0

    client = PredictedClient()
    try:
        tradeable = client.instruments()
        print(f"tradeable crypto perps: {len(tradeable)}")
        print(f"equity: {client.equity()}")
        print(f"positions: {client.positions()}")
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

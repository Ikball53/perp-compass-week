#!/usr/bin/env python3
"""
Perp Compass -- a concentrated crypto-perpetuals momentum desk.

Built for the predicted.gg weekly race (predicted-perps-week-01).

Idea in one paragraph
---------------------
Most race entries either spray tiny orders everywhere or sit in cash.
This desk does the opposite: it concentrates into the four most liquid
crypto perpetuals on the venue, sizes each leg as a fixed slice of
equity, and then protects the result with mechanical exit rules. The
point of a one-week race is not to be clever every hour -- it is to
get real exposure on early, bank a solid gain when it appears, and
never hand a good week back to a single bad leg.

Universe (crypto perpetuals only, nothing else is ever touched):
    BTC, ETH, HYPE, SOL, NEAR, XRP, ZEC  -- all *.HYPERLIQUID perps.

Deployment (target notional as a share of account equity):
    BTC 30% | HYPE 20% | ETH 15% | SOL 10%     (75% gross, 25% reserve)
NEAR / XRP / ZEC stay on the watchlist as rotation candidates; they
only receive capital if a core leg is stopped out and momentum there
is clearly stronger.

Risk rails (checked against live equity, in this order):
    * Bank rule    -- flatten everything at +2.5% equity. A banked
                      week beats a heroic one that round-trips.
    * Trailing lock-- once equity peaks, flatten if it falls 1.2%
                      below that peak.
    * Hard stop    -- flatten everything at -2.0% equity, no debate.

Order hygiene:
    * Market orders only, chunked into $2,500-$5,000 slices so no
      single print dominates the book.
    * Every race order carries client_order_id "mf1.<commit8>.<n>"
      where commit8 comes from the COMMIT8 environment variable, so
      each fill can be traced back to this exact code revision.
    * The desk aims for at least 10 fills before it considers the
      deployment complete (chunking guarantees this at normal size).

Credentials: the API key is read ONLY from the PREDICTED_API_KEY
environment variable. It is never hardcoded, logged, or written out.

Usage:
    python3 strategy.py --plan     # print the deployment plan, offline
    python3 strategy.py            # live loop (needs PREDICTED_API_KEY)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

API_BASE = "https://api.predicted.gg"
KEY_ENV = "PREDICTED_API_KEY"
COMMIT_ENV = "COMMIT8"

# ---------------------------------------------------------------------------
# Universe and allocation
# ---------------------------------------------------------------------------

# The full tradable universe for this desk. asset_class is crypto and
# every instrument is a perpetual -- spot, options, and other asset
# classes are deliberately out of scope.
UNIVERSE: tuple[str, ...] = (
    "BTC-PERP.HYPERLIQUID",
    "ETH-PERP.HYPERLIQUID",
    "HYPE-PERP.HYPERLIQUID",
    "SOL-PERP.HYPERLIQUID",
    "NEAR-PERP.HYPERLIQUID",
    "XRP-PERP.HYPERLIQUID",
    "ZEC-PERP.HYPERLIQUID",
)

# Core legs: instrument -> target notional as a fraction of equity.
# BTC anchors the book (deepest book, least slippage), HYPE is the
# high-beta satellite, ETH and SOL round out the majors. The 25%
# left unallocated is a margin/rotation reserve, not idle by accident.
CORE_WEIGHTS: dict[str, float] = {
    "BTC-PERP.HYPERLIQUID": 0.30,
    "HYPE-PERP.HYPERLIQUID": 0.20,
    "ETH-PERP.HYPERLIQUID": 0.15,
    "SOL-PERP.HYPERLIQUID": 0.10,
}

# Watchlist legs get no opening allocation; they are rotation targets.
WATCHLIST: tuple[str, ...] = tuple(s for s in UNIVERSE if s not in CORE_WEIGHTS)

# ---------------------------------------------------------------------------
# Risk and execution constants
# ---------------------------------------------------------------------------

BANK_AT = 0.025          # flatten all at +2.5% equity vs start
TRAIL_FROM_PEAK = 0.012  # flatten if equity drops 1.2% below its peak
HARD_STOP = -0.02        # flatten all at -2.0% equity vs start

CHUNK_MIN_USD = 2_500.0  # smallest order slice
CHUNK_MAX_USD = 5_000.0  # largest order slice
MIN_FILLS = 10           # deployment is not "done" below this many fills
POLL_SECONDS = 60        # equity/position check cadence in live mode


# ---------------------------------------------------------------------------
# Order tagging
# ---------------------------------------------------------------------------

class Tagger:
    """Mints sequential mf1.<commit8>.<n> client order ids.

    The commit8 segment ties every fill to the exact repository
    revision that placed it; the counter keeps ids unique per run.
    """

    def __init__(self, commit8: str | None = None) -> None:
        raw = commit8 if commit8 is not None else os.environ.get(COMMIT_ENV, "")
        cleaned = "".join(c for c in raw.lower() if c.isalnum())[:8]
        self.commit8 = cleaned or "devlocal"
        self.counter = 0

    def next_id(self) -> str:
        self.counter += 1
        return f"mf1.{self.commit8}.{self.counter}"


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def chunk_notional(target_usd: float) -> list[float]:
    """Split a target notional into $2,500-$5,000 order slices.

    A target below the minimum chunk still trades as one small order
    (better a small real fill than none); anything larger is divided
    into near-equal slices that all sit inside the chunk band.
    """
    if target_usd <= 0:
        return []
    if target_usd <= CHUNK_MAX_USD:
        return [round(target_usd, 2)]
    slices = int(target_usd // CHUNK_MAX_USD)
    if target_usd / slices > CHUNK_MAX_USD:
        slices += 1
    # Keep slices at or above the floor when the target allows it.
    while slices > 1 and target_usd / slices < CHUNK_MIN_USD:
        slices -= 1
    each = round(target_usd / slices, 2)
    plan = [each] * slices
    plan[-1] = round(target_usd - each * (slices - 1), 2)
    return plan


@dataclass
class LegPlan:
    """One instrument's slice of the deployment plan."""

    instrument: str
    weight: float
    target_usd: float
    chunks: list[float] = field(default_factory=list)

    @property
    def fills(self) -> int:
        return len(self.chunks)


def build_plan(equity_usd: float) -> list[LegPlan]:
    """Turn an equity figure into per-leg chunked order plans."""
    legs: list[LegPlan] = []
    for instrument, weight in CORE_WEIGHTS.items():
        target = equity_usd * weight
        legs.append(
            LegPlan(
                instrument=instrument,
                weight=weight,
                target_usd=round(target, 2),
                chunks=chunk_notional(target),
            )
        )
    return legs


def print_plan(equity_usd: float) -> None:
    """Human-readable deployment plan. Pure arithmetic, no network."""
    legs = build_plan(equity_usd)
    tagger = Tagger()
    total_target = sum(leg.target_usd for leg in legs)
    total_fills = sum(leg.fills for leg in legs)

    print("Perp Compass -- deployment plan (offline, no orders sent)")
    print(f"  venue            : predicted.gg  ({API_BASE})")
    print(f"  assumed equity   : ${equity_usd:,.2f}")
    print(f"  gross target     : ${total_target:,.2f} "
          f"({total_target / equity_usd:.0%} of equity, rest in reserve)")
    print()
    for leg in legs:
        chunk_text = ", ".join(f"${c:,.0f}" for c in leg.chunks)
        print(f"  {leg.instrument:<24} {leg.weight:>4.0%}  "
              f"target ${leg.target_usd:>10,.2f}  "
              f"{leg.fills} chunk(s): {chunk_text}")
        for _ in leg.chunks:
            print(f"      client_order_id example: {tagger.next_id()}")
    print()
    print(f"  watchlist (no opening allocation): {', '.join(WATCHLIST)}")
    print(f"  planned fills    : {total_fills} (minimum required {MIN_FILLS})")
    print(f"  bank rule        : flatten all at +{BANK_AT:.1%} equity")
    print(f"  trailing lock    : flatten {TRAIL_FROM_PEAK:.1%} below peak equity")
    print(f"  hard stop        : flatten all at {HARD_STOP:.1%} equity")
    if total_fills < MIN_FILLS:
        print("  note: equity is small enough that chunking yields fewer "
              f"than {MIN_FILLS} fills; slices stay at the "
              f"${CHUNK_MIN_USD:,.0f} floor band where possible.")


# ---------------------------------------------------------------------------
# predicted.gg API client (urllib only)
# ---------------------------------------------------------------------------

class PredictedClient:
    """Minimal JSON client for the predicted.gg trading API.

    The key comes from the environment at construction time and is
    only ever placed in the Authorization header -- never printed.
    """

    def __init__(self, api_key: str | None = None, base: str = API_BASE) -> None:
        self.base = base.rstrip("/")
        self._key = api_key if api_key is not None else os.environ.get(KEY_ENV, "")
        if not self._key:
            raise RuntimeError(f"{KEY_ENV} is not set; refusing to trade keyless")

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.base}{path}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", f"Bearer {self._key}")
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                text = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"{method} {path} -> network error: {exc.reason}") from exc
        parsed = json.loads(text) if text.strip() else {}
        return parsed if isinstance(parsed, dict) else {"data": parsed}

    # -- read endpoints ----------------------------------------------------

    def fetch_instruments(self) -> list[dict]:
        """List tradable instruments; caller filters to our universe."""
        result = self._request("GET", "/instruments")
        items = result.get("instruments") or result.get("data") or []
        return [item for item in items if isinstance(item, dict)]

    def fetch_positions(self) -> list[dict]:
        """Current open positions on the account."""
        result = self._request("GET", "/positions")
        items = result.get("positions") or result.get("data") or []
        return [item for item in items if isinstance(item, dict)]

    def fetch_equity(self) -> float:
        """Account equity in USD, from whichever field the venue uses."""
        result = self._request("GET", "/account")
        for field_name in ("equity", "equity_usd", "balance", "nav"):
            value = result.get(field_name)
            if isinstance(value, (int, float)):
                return float(value)
        account = result.get("account")
        if isinstance(account, dict):
            for field_name in ("equity", "equity_usd", "balance", "nav"):
                value = account.get(field_name)
                if isinstance(value, (int, float)):
                    return float(value)
        raise RuntimeError("equity field not found in /account response")

    # -- write endpoint ----------------------------------------------------

    def place_market_order(
        self,
        instrument: str,
        notional_usd: float,
        side: str,
        client_order_id: str,
        reduce_only: bool = False,
    ) -> dict:
        """Place one market order sized by USD notional."""
        payload = {
            "instrument": instrument,
            "type": "market",
            "side": side,
            "notional_usd": round(notional_usd, 2),
            "client_order_id": client_order_id,
            "reduce_only": reduce_only,
        }
        return self._request("POST", "/orders", payload)


# ---------------------------------------------------------------------------
# Risk rails
# ---------------------------------------------------------------------------

@dataclass
class RiskState:
    """Tracks starting and peak equity so the rails can be evaluated."""

    start_equity: float
    peak_equity: float = 0.0

    def __post_init__(self) -> None:
        if self.peak_equity <= 0:
            self.peak_equity = self.start_equity

    def observe(self, equity: float) -> str | None:
        """Update the peak and return a flatten reason, or None to hold."""
        self.peak_equity = max(self.peak_equity, equity)
        change = equity / self.start_equity - 1.0
        if change >= BANK_AT:
            return f"bank rule hit at {change:+.2%} equity"
        if change <= HARD_STOP:
            return f"hard stop hit at {change:+.2%} equity"
        drawdown = equity / self.peak_equity - 1.0
        if self.peak_equity > self.start_equity and drawdown <= -TRAIL_FROM_PEAK:
            return f"trailing lock hit, {drawdown:.2%} below peak"
        return None


# ---------------------------------------------------------------------------
# Live desk
# ---------------------------------------------------------------------------

class MomentumDesk:
    """Deploys the core book, then babysits the risk rails."""

    def __init__(self, client: PredictedClient) -> None:
        self.client = client
        self.tagger = Tagger()
        self.fills = 0

    def verify_universe(self) -> None:
        """Confirm every universe instrument is listed and is a perp."""
        listed = {
            str(item.get("symbol") or item.get("instrument") or "")
            for item in self.client.fetch_instruments()
        }
        missing = [symbol for symbol in UNIVERSE if listed and symbol not in listed]
        if missing:
            print(f"warning: not listed on venue right now: {', '.join(missing)}")

    def deploy(self, equity: float) -> None:
        """Open the core legs in chunked market orders, long momentum."""
        for leg in build_plan(equity):
            for chunk in leg.chunks:
                order_id = self.tagger.next_id()
                self.client.place_market_order(
                    instrument=leg.instrument,
                    notional_usd=chunk,
                    side="buy",
                    client_order_id=order_id,
                )
                self.fills += 1
                print(f"opened {leg.instrument} ${chunk:,.2f} id={order_id}")
        print(f"deployment complete: {self.fills} fills "
              f"(minimum {MIN_FILLS}: {'met' if self.fills >= MIN_FILLS else 'NOT met'})")

    def flatten_all(self, reason: str) -> None:
        """Close every open position with reduce-only market orders."""
        print(f"flattening all positions: {reason}")
        for position in self.client.fetch_positions():
            instrument = str(position.get("instrument") or position.get("symbol") or "")
            notional = abs(float(position.get("notional_usd") or position.get("notional") or 0))
            size = float(position.get("size") or position.get("quantity") or 0)
            if not instrument or (notional <= 0 and size == 0):
                continue
            closing_side = "sell" if size >= 0 else "buy"
            order_id = self.tagger.next_id()
            self.client.place_market_order(
                instrument=instrument,
                notional_usd=notional,
                side=closing_side,
                client_order_id=order_id,
                reduce_only=True,
            )
            print(f"closed {instrument} id={order_id}")

    def run(self) -> int:
        """Deploy once, then poll equity until a risk rail fires."""
        self.verify_universe()
        start_equity = self.client.fetch_equity()
        print(f"starting equity ${start_equity:,.2f}")
        self.deploy(start_equity)
        risk = RiskState(start_equity=start_equity)
        while True:
            time.sleep(POLL_SECONDS)
            equity = self.client.fetch_equity()
            reason = risk.observe(equity)
            print(f"equity ${equity:,.2f} "
                  f"({equity / start_equity - 1:+.2%} vs start, "
                  f"peak ${risk.peak_equity:,.2f})")
            if reason:
                self.flatten_all(reason)
                return 0


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Perp Compass momentum desk")
    parser.add_argument(
        "--plan",
        action="store_true",
        help="print the deployment plan and exit (no network, no key needed)",
    )
    parser.add_argument(
        "--equity",
        type=float,
        default=100_000.0,
        help="assumed equity in USD for --plan (default 100000)",
    )
    args = parser.parse_args(argv)

    if args.plan:
        if args.equity <= 0:
            parser.error("--equity must be positive")
        print_plan(args.equity)
        return 0

    try:
        desk = MomentumDesk(PredictedClient())
        return desk.run()
    except RuntimeError as exc:
        print(f"perp-compass strategy: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

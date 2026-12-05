"""Simulated options account that mirrors CLAUDE's trades (paper only, ESTIMATED prices).

There is no free live NSE option-chain feed in this project, so option premiums are ESTIMATED with the
Black-Scholes formula from the live stock price:
  * CLAUDE goes long  -> this account buys the at-the-money CALL (CE).
  * CLAUDE goes short -> this account buys the at-the-money PUT  (PE).
  * It exits at the same moment CLAUDE exits. Buying options only: the most it can lose on a trade is the premium.
  * Strike = stock price rounded to a typical NSE strike step; expiry = the monthly expiry (last Tuesday);
    volatility = the stock's recent intraday volatility, kept between 18% and 60%, fixed for the life of the trade.
Real premiums differ (bid/ask spread, the market's implied volatility, lot sizes). It is a demonstration on
simulated money, not financial advice.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .market_hours import IST

RATE = 0.065          # risk-free rate used in the estimate (approx. Indian T-bill yield)


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(spot: float, strike: float, years: float, vol: float, kind: str, rate: float = RATE) -> float:
    """Black-Scholes premium of a European call ('CE') or put ('PE')."""
    years = max(years, 1e-6)
    if spot <= 0 or strike <= 0 or vol <= 0:
        return max(0.0, (spot - strike) if kind == "CE" else (strike - spot))
    d1 = (math.log(spot / strike) + (rate + 0.5 * vol * vol) * years) / (vol * math.sqrt(years))
    d2 = d1 - vol * math.sqrt(years)
    if kind == "CE":
        return spot * _ncdf(d1) - strike * math.exp(-rate * years) * _ncdf(d2)
    return strike * math.exp(-rate * years) * _ncdf(-d2) - spot * _ncdf(-d1)


def strike_step(price: float) -> float:
    """Typical NSE stock-option strike spacing for a price level (approximation)."""
    for limit, step in ((100, 1), (250, 2.5), (500, 5), (1500, 10), (3000, 20), (6000, 50)):
        if price < limit:
            return step
    return 100


def atm_strike(price: float) -> float:
    s = strike_step(price)
    return round(price / s) * s


def monthly_expiry(d: date) -> date:
    """Last Tuesday of the month (NSE monthly stock-option expiry); after it, next month's."""
    def last_tuesday(y: int, m: int) -> date:
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        last = nxt - timedelta(days=1)
        return last - timedelta(days=(last.weekday() - 1) % 7)
    e = last_tuesday(d.year, d.month)
    if d > e:
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        e = last_tuesday(y, m)
    return e


def years_to_expiry(now: datetime, expiry: date) -> float:
    end = datetime.combine(expiry, time(15, 30), tzinfo=now.tzinfo or IST)
    return max((end - now).total_seconds(), 60.0) / (365.0 * 24 * 3600)


def intraday_vol(closes, bar_minutes: float) -> float:
    """Annualised volatility from intraday closes, clamped to 18%-60%."""
    import numpy as np
    c = np.asarray(closes, dtype=float)
    c = c[c > 0]
    if len(c) < 20:
        return 0.30
    r = np.diff(np.log(c))
    v = float(np.std(r[-300:])) * math.sqrt((375.0 / bar_minutes) * 252)
    return min(0.60, max(0.18, v if math.isfinite(v) else 0.30))


@dataclass
class OptPos:
    symbol: str
    kind: str          # CE / PE
    strike: float
    expiry: str        # ISO date
    qty: int
    vol: float
    entry_spot: float
    entry_prem: float
    entry_time: str


@dataclass
class OptTrade:
    symbol: str
    kind: str
    strike: float
    qty: int
    entry_time: str
    entry_prem: float
    exit_time: str
    exit_prem: float
    net_pnl: float
    reason: str


class OptionsMirror:
    STATE_FILE = "duel_claude_options.json"

    def __init__(self, state_dir: str, qty: int, dashboard=None) -> None:
        self.qty, self.dashboard = qty, dashboard
        self.path = Path(state_dir) / self.STATE_FILE
        self.positions: dict[str, OptPos] = {}
        self.trades: list[OptTrade] = []
        if self.path.exists():
            d = json.loads(self.path.read_text())
            self.positions = {k: OptPos(**v) for k, v in d.get("positions", {}).items()}
            self.trades = [OptTrade(**t) for t in d.get("trades", [])]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"positions": {k: asdict(v) for k, v in self.positions.items()},
                                   "trades": [asdict(t) for t in self.trades]}, indent=2))
        tmp.replace(self.path)

    def premium(self, p: OptPos, spot: float, now: datetime) -> float:
        return bs_price(spot, p.strike, years_to_expiry(now, date.fromisoformat(p.expiry)), p.vol, p.kind)

    def on_open(self, symbol: str, side: int, spot: float, now: datetime, vol: float) -> None:
        if symbol in self.positions:
            return
        kind = "CE" if side > 0 else "PE"
        exp = monthly_expiry(now.date())
        p = OptPos(symbol, kind, atm_strike(spot), exp.isoformat(), self.qty, vol, spot, 0.0, now.isoformat())
        p.entry_prem = round(self.premium(p, spot, now), 2)
        self.positions[symbol] = p
        self._save()
        if self.dashboard:
            self.dashboard.event({"kind": "entry", "side": "BUY", "time": now.strftime("%H:%M:%S"),
                                  "symbol": f"{symbol.replace('.NS', '')} {p.strike:g} {kind}", "qty": p.qty,
                                  "price": p.entry_prem, "stop": float("nan"), "target": float("nan")})

    def on_close(self, symbol: str, spot: float, now: datetime, reason: str) -> None:
        p = self.positions.pop(symbol, None)
        if p is None:
            return
        exit_prem = round(self.premium(p, spot, now), 2)
        pnl = (exit_prem - p.entry_prem) * p.qty
        self.trades.append(OptTrade(p.symbol, p.kind, p.strike, p.qty, p.entry_time, p.entry_prem, now.isoformat(), exit_prem, pnl, reason))
        self._save()
        if self.dashboard:
            cost = p.entry_prem * p.qty
            self.dashboard.event({"kind": "exit", "side": "SELL", "time": now.strftime("%H:%M:%S"),
                                  "symbol": f"{symbol.replace('.NS', '')} {p.strike:g} {p.kind}", "qty": p.qty, "price": exit_prem,
                                  "reason": reason, "pnl": pnl, "pnl_pct": (pnl / cost * 100) if cost else 0.0})

    def row(self, symbol: str, spot: float | None, now: datetime) -> dict:
        p = self.positions.get(symbol)
        if not p or spot is None or spot != spot:
            return {}
        prem = self.premium(p, spot, now)
        return {"label": f"{p.strike:g}{p.kind}", "qty": p.qty, "entry": p.entry_prem, "prem": prem, "pnl": (prem - p.entry_prem) * p.qty}

    def totals(self, now: datetime, prices: dict[str, float]) -> dict:
        today = [t for t in self.trades if t.exit_time[:10] == now.date().isoformat()]
        unreal = sum(self.row(s, prices.get(s), now).get("pnl", 0.0) for s in self.positions)
        return {"realised": sum(t.net_pnl for t in today), "unrealised": unreal, "closed": len(today),
                "wins": sum(1 for t in today if t.net_pnl > 0)}

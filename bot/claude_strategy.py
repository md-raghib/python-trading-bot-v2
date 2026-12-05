"""Claude's intraday strategy for the YOU-vs-CLAUDE demonstration.

The rules were written down BEFORE the live test and were not tuned on the test day's data.
Nothing here is financial advice: it is a paper-trading demonstration on simulated money.

Idea ("trend, breakout, volume, risk first"):
  * Trend filter   : EMA9 vs EMA21 on 1-minute candles AND price on the right side of the session VWAP.
  * Entry trigger  : close breaks the highest high (long) / lowest low (short) of the previous 15 candles
                     with volume at least 1.3x the 20-candle average.
  * Risk first     : stop = max(1.5 x ATR14, 0.25% of price), skipped if it is wider than 0.8%.
                     Target = 2 x the stop distance. Quantity = risk per trade / stop distance (so every
                     trade risks about the same rupees), capped by a maximum position value.
  * Managing it    : stop moves to break-even after +1R; exit on a trend flip; time-stop if the trade
                     has not reached +0.5R in 45 minutes.
  * Guard rails    : at most 8 open positions, a 20-minute cool-down per stock after any exit,
                     entries only 09:45-14:30, and no new entries after a daily loss limit.
Signals use closed candles only; orders are filled at the live price (never on the signal candle).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import pandas as pd

from .indicators import ema


@dataclass
class ClaudeConfig:
    ema_fast: int = 9
    ema_slow: int = 21
    breakout_bars: int = 15
    vol_avg_bars: int = 20
    vol_mult: float = 1.3
    atr_period: int = 14
    atr_mult: float = 1.5
    min_stop_pct: float = 0.0025
    max_stop_pct: float = 0.008
    rr: float = 2.0
    risk_per_trade: float = 10_000.0     # rupees risked per trade (0.2% of a 50 lakh fund)
    max_notional: float = 300_000.0      # cap on one position's value
    breakeven_r: float = 1.0
    time_stop_min: int = 45
    time_stop_r: float = 0.5
    cooldown_min: int = 20
    max_positions: int = 8
    first_entry: str = "09:45"
    last_entry: str = "14:30"
    daily_loss_limit: float = 150_000.0  # stop entering after this much realised loss
    fixed_qty: int = 0                   # >0: always trade this many shares (video sizing: 10,000 = Rs10,000 per Rs1 move)
    # --- price-action mode (mode="price_action"): candles and structure only, no indicators for entries ---
    mode: str = "trend"                  # "trend" (EMA/VWAP breakout, 30 Nov) or "price_action" (1 Dec)
    structure_bars: int = 6              # higher lows (long) / lower highs (short) across two blocks of this many candles
    break_bars: int = 3                  # signal candle closes beyond the high/low of the previous 3 candles
    body_min: float = 0.6                # signal candle body >= 60% of its range (a decisive candle)
    stop_min_rs: float = 1.0             # stop in rupees: at the signal candle's low/high, clamped to Rs1.0-1.5
    stop_max_rs: float = 1.5
    bias: str = "none"                   # "short": market trend is down -> shorts as normal; longs need a stronger candle AND the stock above today's open
    long_body_min: float = 0.75          # body needed for a long when bias = "short"
    noise_mult: float = 2.5              # skip a stock if its typical 3-min range (ATR) > 2.5 x the stop (Rs1.5 would be noise there)


@dataclass
class Plan:
    side: int
    qty: int
    stop: float
    target: float
    risk_dist: float


def _bad(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


class ClaudeStrategy:
    def __init__(self, cfg: ClaudeConfig | None = None) -> None:
        self.cfg = cfg or ClaudeConfig()

    @property
    def warmup_bars(self) -> int:
        c = self.cfg
        return max(c.ema_slow, c.breakout_bars + 1, c.vol_avg_bars + 1, c.atr_period + 1, 2 * c.structure_bars + 1) + 1

    def add_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        c = self.cfg
        out = df.copy()
        out["ema_fast"] = ema(out["close"], c.ema_fast)
        out["ema_slow"] = ema(out["close"], c.ema_slow)
        tp = (out["high"] + out["low"] + out["close"]) / 3
        day = pd.Series(out.index.date, index=out.index)
        cum_pv = (tp * out["volume"]).groupby(day).cumsum()
        cum_v = out["volume"].groupby(day).cumsum().replace(0, float("nan"))
        out["vwap"] = cum_pv / cum_v                                   # resets every session
        prev_close = out["close"].shift(1)
        tr = pd.concat([out["high"] - out["low"], (out["high"] - prev_close).abs(), (out["low"] - prev_close).abs()], axis=1).max(axis=1)
        out["atr"] = tr.ewm(alpha=1 / c.atr_period, adjust=False, min_periods=c.atr_period).mean()
        out["hh"] = out["high"].rolling(c.breakout_bars).max().shift(1)   # previous bars only
        out["ll"] = out["low"].rolling(c.breakout_bars).min().shift(1)
        out["vavg"] = out["volume"].rolling(c.vol_avg_bars).mean().shift(1)
        if c.mode == "price_action":
            n = c.structure_bars
            out["pa_hh"] = out["high"].rolling(c.break_bars).max().shift(1)
            out["pa_ll"] = out["low"].rolling(c.break_bars).min().shift(1)
            out["low_recent"] = out["low"].rolling(n).min()
            out["low_before"] = out["low"].rolling(n).min().shift(n)
            out["high_recent"] = out["high"].rolling(n).max()
            out["high_before"] = out["high"].rolling(n).max().shift(n)
            out["day_open"] = out["open"].groupby(pd.Series(out.index.date, index=out.index)).transform("first")
        return out

    def entry_side(self, df: pd.DataFrame, i: int) -> int:
        """+1 long, -1 short, 0 no trade, for the closed candle at row i."""
        if i < 1:
            return 0
        if self.cfg.mode == "price_action":
            return self._pa_side(df.iloc[i])
        r = df.iloc[i]
        if any(_bad(r[k]) for k in ("ema_fast", "ema_slow", "vwap", "atr", "hh", "ll", "vavg")):
            return 0
        busy = r["volume"] >= self.cfg.vol_mult * r["vavg"]
        if r["ema_fast"] > r["ema_slow"] and r["close"] > r["vwap"] and r["close"] > r["hh"] and busy:
            return 1
        if r["ema_fast"] < r["ema_slow"] and r["close"] < r["vwap"] and r["close"] < r["ll"] and busy:
            return -1
        return 0

    def _pa_side(self, r) -> int:
        """Price action: a decisive candle that breaks the last 3 candles, in the direction of the swing structure.
        Long : green candle, body >= 60% of range, close above the previous 3 highs, and the last 6 lows are higher
               than the 6 before them (higher lows) and the last 6 highs are higher too (higher highs).
        Short: the mirror image (red candle, close below the previous 3 lows, lower highs and lower lows)."""
        c = self.cfg
        if any(_bad(r[k]) for k in ("pa_hh", "pa_ll", "low_recent", "low_before", "high_recent", "high_before")):
            return 0
        rng = r["high"] - r["low"]
        if rng <= 0 or abs(r["close"] - r["open"]) < c.body_min * rng:
            return 0
        if r["close"] > r["open"] and r["close"] > r["pa_hh"] and r["low_recent"] > r["low_before"] and r["high_recent"] > r["high_before"]:
            if c.bias == "short" and ((r["close"] - r["open"]) < c.long_body_min * rng or not (r["close"] > r.get("day_open", r["close"]))):
                return 0                                             # down-trend day: only very strong longs in stocks that are up today
            return 1
        if r["close"] < r["open"] and r["close"] < r["pa_ll"] and r["high_recent"] < r["high_before"] and r["low_recent"] < r["low_before"]:
            return -1
        return 0

    def plan(self, price: float, side: int, atr: float, bar=None) -> Optional[Plan]:
        c = self.cfg
        if price <= 0 or _bad(atr):
            return None
        if c.mode == "price_action":
            # stop just beyond the signal candle, clamped to Rs1.0-1.5; target = 2 x stop (Rs2-3)
            raw = (price - bar["low"]) if (bar is not None and side > 0) else (bar["high"] - price) if bar is not None else c.stop_max_rs
            dist = min(c.stop_max_rs, max(c.stop_min_rs, float(raw)))
            if atr > c.noise_mult * dist:
                return None                                          # Rs1.5 is inside this stock's normal noise
            qty = c.fixed_qty if c.fixed_qty > 0 else int(min(c.risk_per_trade / dist, c.max_notional / price))
            if qty < 1:
                return None
            return Plan(side, qty, round(price - side * dist, 2), round(price + side * c.rr * dist, 2), dist)
        dist = max(atr * c.atr_mult, price * c.min_stop_pct)
        if dist > price * c.max_stop_pct:
            return None                                              # too wild to size sensibly
        qty = c.fixed_qty if c.fixed_qty > 0 else int(min(c.risk_per_trade / dist, c.max_notional / price))
        if qty < 1:
            return None
        return Plan(side, qty, price - side * dist, price + side * c.rr * dist, dist)

    def trend_flipped(self, df: pd.DataFrame, i: int, side: int) -> bool:
        r = df.iloc[i]
        if self.cfg.mode == "price_action":       # a decisive candle against us that breaks the last 3 candles
            return self._pa_side(r) == -side
        if _bad(r["ema_fast"]) or _bad(r["ema_slow"]):
            return False
        return r["ema_fast"] < r["ema_slow"] if side > 0 else r["ema_fast"] > r["ema_slow"]

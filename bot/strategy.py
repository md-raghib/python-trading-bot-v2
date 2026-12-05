"""RSI + EMA strategies.

style "classic"  — the rules of the 2021 bot (main.py in md-raghib/tradingBotPython):
    flat  : BUY   when RSI in [long_rsi_min, long_rsi_max] AND close > EMA
            SHORT when RSI >= short_rsi_min               AND close < EMA
    long  : EXIT  when RSI >= long_exit_rsi_min AND close < EMA
    short : EXIT  when RSI <= short_exit_rsi_max AND close > EMA
    (the 2021 bot's EMA "BUY"/"SELL" recommendation == price above / below its EMA)
style "cross"    — long-only: BUY when RSI crosses up through rsi_buy while above the EMA;
                   EXIT when RSI >= rsi_sell or close < EMA.

Stop-loss / target / square-off are handled by the engine, not here.
Signals are decided on a *closed* candle and must be executed on a later price
(next candle's open in backtests). Never fill on the same candle the signal came from.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

import pandas as pd

from .indicators import ema, rsi


class Signal(str, Enum):
    BUY = "BUY"
    SHORT = "SHORT"
    EXIT = "EXIT"
    HOLD = "HOLD"


@dataclass
class StrategyConfig:
    style: str = "cross"          # "classic" (2021 rules) or "cross"
    ema_period: int = 20
    rsi_period: int = 14
    # cross style
    rsi_buy: float = 30.0
    rsi_sell: float = 70.0
    # classic style
    long_rsi_min: float = 30.0
    long_rsi_max: float = 70.0
    short_rsi_min: float = 50.0
    long_exit_rsi_min: float = 30.0
    short_exit_rsi_max: float = 30.0


def _nan(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


class RsiEmaStrategy:
    def __init__(self, cfg: StrategyConfig | None = None) -> None:
        self.cfg = cfg or StrategyConfig()
        if self.cfg.style not in ("classic", "cross"):
            raise ValueError(f"unknown strategy style: {self.cfg.style!r}")

    @property
    def warmup_bars(self) -> int:
        return max(self.cfg.ema_period, self.cfg.rsi_period + 1) + 1

    def add_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out["ema"] = ema(out["close"], self.cfg.ema_period)
        out["rsi"] = rsi(out["close"], self.cfg.rsi_period)
        return out

    def signal_at(self, df: pd.DataFrame, i: int, in_position: bool) -> Signal:
        """Long-only convenience wrapper (kept for the simple cross rule and its tests)."""
        return self.decide(df, i, 1 if in_position else 0)

    def decide(self, df: pd.DataFrame, i: int, side: int) -> Signal:
        """Signal for the candle at position i. side: 0 flat, +1 long, -1 short. Uses rows <= i only."""
        if i < 1:
            return Signal.HOLD
        row, prev = df.iloc[i], df.iloc[i - 1]
        if any(_nan(v) for v in (row["ema"], row["rsi"], prev["rsi"])):
            return Signal.HOLD  # indicator warm-up: not enough data yet
        return self._classic(row, side) if self.cfg.style == "classic" else self._cross(row, prev, side)

    # ---- 2021 rules -------------------------------------------------------
    def _classic(self, row, side: int) -> Signal:
        c = self.cfg
        above, below = row["close"] > row["ema"], row["close"] < row["ema"]
        if side == 0:
            if c.long_rsi_min <= row["rsi"] <= c.long_rsi_max and above:
                return Signal.BUY
            if row["rsi"] >= c.short_rsi_min and below:
                return Signal.SHORT
            return Signal.HOLD
        if side > 0:
            return Signal.EXIT if (row["rsi"] >= c.long_exit_rsi_min and below) else Signal.HOLD
        return Signal.EXIT if (row["rsi"] <= c.short_exit_rsi_max and above) else Signal.HOLD

    # ---- simple long-only cross rule -------------------------------------
    def _cross(self, row, prev, side: int) -> Signal:
        c = self.cfg
        if side == 0:
            crossed_up = prev["rsi"] < c.rsi_buy <= row["rsi"]
            return Signal.BUY if (crossed_up and row["close"] > row["ema"]) else Signal.HOLD
        if side > 0 and (row["rsi"] >= c.rsi_sell or row["close"] < row["ema"]):
            return Signal.EXIT
        return Signal.HOLD

"""Risk limits. Checked BEFORE every entry order, never after."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Callable


@dataclass
class RiskConfig:
    max_trades_per_day: int = 5          # entries per day, across all symbols
    max_loss_per_day: float = 2000.0     # stop entering once realised loss hits this
    max_position_value: float = 50000.0  # capital per position (ignored if fixed_qty > 0)
    stop_loss_pct: float = 0.01          # 1% against the entry
    target_pct: float = 0.02             # 2% in favour
    fixed_qty: int = 0                   # >0: always trade this many shares (the 2021 bot used 1)
    stop_abs: float = 0.0                # >0: stop in rupees instead of % (2021 bot: 5)
    target_abs: float = 0.0              # >0: target in rupees instead of % (2021 bot: 8)
    bias: str = "none"                   # "short": take longs only when the stock is above today's open (shorts as normal)
    noise_mult: float = 0.0              # >0 (with stop_abs): skip entries when the stock's typical candle range (ATR14) > noise_mult x stop_abs


class RiskManager:
    def __init__(self, cfg: RiskConfig, kill_switch: Callable[[], bool] = lambda: False) -> None:
        self.cfg = cfg
        self.kill_switch = kill_switch
        self.day: date | None = None
        self.trades_today = 0
        self.realised_pnl_today = 0.0

    def _roll(self, d: date) -> None:
        if d != self.day:
            self.day = d
            self.trades_today = 0
            self.realised_pnl_today = 0.0

    def can_enter(self, d: date, price: float) -> tuple[bool, str]:
        self._roll(d)
        if self.kill_switch():
            return False, "kill switch is ON"
        if self.trades_today >= self.cfg.max_trades_per_day:
            return False, f"max trades per day reached ({self.cfg.max_trades_per_day})"
        if self.realised_pnl_today <= -abs(self.cfg.max_loss_per_day):
            return False, f"max daily loss reached ({self.realised_pnl_today:.2f})"
        if self.position_size(price) < 1:
            return False, "position size < 1 share at this price"
        return True, "ok"

    def position_size(self, price: float) -> int:
        if self.cfg.fixed_qty > 0:
            return self.cfg.fixed_qty
        if price <= 0:
            return 0
        return math.floor(self.cfg.max_position_value / price)

    def record_entry(self, d: date) -> None:
        self._roll(d)
        self.trades_today += 1

    def record_exit(self, d: date, pnl: float) -> None:
        self._roll(d)
        self.realised_pnl_today += pnl

    def stop_price(self, entry: float, side: int = 1) -> float:
        """Price at which a position is stopped out (below entry for longs, above for shorts)."""
        dist = self.cfg.stop_abs if self.cfg.stop_abs > 0 else entry * self.cfg.stop_loss_pct
        return entry - side * dist

    def target_price(self, entry: float, side: int = 1) -> float:
        dist = self.cfg.target_abs if self.cfg.target_abs > 0 else entry * self.cfg.target_pct
        return entry + side * dist

"""YOU vs CLAUDE: two paper accounts trading the same stocks on the same live prices.

  * YOU    = the 2021 rules (RSI + EMA10, long and short), sized and stopped as in config.yaml.
  * CLAUDE = bot/claude_strategy.py (trend + breakout + volume, risk-based sizing, trailing to break-even).
Both start with the same simulated cash, see the same ticks, and use the same costs and trading hours.
It is a demonstration on simulated money, not financial advice.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

from .alerts import Alerts
from .config import Config
from .data import drop_incomplete
from .market_hours import now_ist
from .runner import PaperTrader
from .claude_strategy import ClaudeConfig, ClaudeStrategy
from .options_sim import OptionsMirror, intraday_vol

log = logging.getLogger("bot.duel")


class YouTrader(PaperTrader):
    STATE_FILE = "duel_you.json"


class ClaudeTrader(PaperTrader):
    STATE_FILE = "duel_claude.json"

    def __init__(self, cfg: Config, ccfg: ClaudeConfig | None = None, **kw) -> None:
        self.ccfg = ccfg or ClaudeConfig()
        self.cs = ClaudeStrategy(self.ccfg)
        self.r_dist: dict[str, float] = {}      # risk distance (1R) of each open position
        self.cooldown: dict[str, str] = {}      # symbol -> ISO time before which no re-entry
        self.opt: OptionsMirror | None = None   # optional options account that mirrors these trades
        self.vol: dict[str, float] = {}
        super().__init__(cfg, **kw)

    # ---- persistence of the extras ----
    def _load_state(self) -> None:
        super()._load_state()
        if self.state_path.exists():
            d = json.loads(self.state_path.read_text())
            self.r_dist = d.get("r_dist", {})
            self.cooldown = d.get("cooldown", {})

    def _save_state(self) -> None:
        super()._save_state()
        d = json.loads(self.state_path.read_text())
        d["r_dist"], d["cooldown"] = self.r_dist, self.cooldown
        tmp = self.state_path.with_suffix(".tmp"); tmp.write_text(json.dumps(d, indent=2)); tmp.replace(self.state_path)

    # ---- rules ----
    def _can_enter(self, symbol: str, now: datetime) -> bool:
        c = self.ccfg
        if self.cfg.kill_switch_on() or not self.cfg.hours.can_enter(now):
            return False
        hhmm = now.strftime("%H:%M")
        if not (c.first_entry <= hhmm < c.last_entry):
            return False
        if len(self.broker.positions) >= c.max_positions:
            return False
        if self.risk.realised_pnl_today <= -abs(c.daily_loss_limit):
            return False
        until = self.cooldown.get(symbol)
        return not (until and datetime.fromisoformat(until) > now)

    def _open(self, symbol: str, plan, price: float, ts: datetime) -> None:
        p = self.broker.open(symbol, plan.side, plan.qty, price, ts, plan.stop, plan.target)
        self.r_dist[symbol] = plan.risk_dist
        self.risk.record_entry(ts.date())
        verb = "BUY" if plan.side > 0 else "SHORT"
        self.alerts.send(f"PAPER[CLAUDE] {verb} {symbol} x{plan.qty} @ {p.entry_fill:.2f} SL {p.stop:.2f} TGT {p.target:.2f}")
        if self.dashboard:
            self.dashboard.event({"kind": "entry", "side": "BUY" if plan.side > 0 else "SELL", "time": self.clock().strftime("%H:%M:%S"),
                                  "symbol": symbol.replace(".NS", ""), "qty": plan.qty, "price": p.entry_fill, "stop": p.stop, "target": p.target})
        if self.opt:
            self.opt.on_open(symbol, plan.side, price, self.clock(), self.vol.get(symbol, 0.30))

    def _exit(self, symbol: str, price: float, ts: datetime, reason: str) -> None:
        super()._exit(symbol, price, ts, reason)
        if self.opt:
            self.opt.on_close(symbol, price, ts, reason)
        self.r_dist.pop(symbol, None)
        self.cooldown[symbol] = (ts + timedelta(minutes=self.ccfg.cooldown_min)).isoformat()

    def _manage(self, symbol: str, pos, tick: float, now: datetime) -> str | None:
        """Tick-level: move the stop to break-even after +1R, then stop / target / time-stop."""
        c = self.ccfg
        r = self.r_dist.get(symbol) or abs(pos.entry_raw - pos.stop) or 1e-9
        move = pos.side * (tick - pos.entry_raw)
        be = False
        if move >= c.breakeven_r * r and ((pos.side > 0 and pos.stop < pos.entry_raw) or (pos.side < 0 and pos.stop > pos.entry_raw)):
            pos.stop = pos.entry_raw
        be = (pos.stop == pos.entry_raw)
        reason = self._tick_exit(pos, tick)
        if reason:
            return "break-even stop" if (reason == "stop-loss" and be) else reason
        held = (now - pos.entry_time).total_seconds() / 60
        if held >= c.time_stop_min and move < c.time_stop_r * r:
            return "time-stop"
        return None

    def _step_symbol(self, symbol: str, now: datetime) -> None:
        raw = self._fetch_with_retry(symbol)
        tick = float(raw["close"].iloc[-1])
        self.prev_price[symbol] = self.last_price.get(symbol, tick)
        self.last_price[symbol] = tick
        df = drop_incomplete(raw, self.interval, now)
        self.vol[symbol] = intraday_vol(df["close"].values, self.interval.total_seconds() / 60)
        if len(df) < self.cs.warmup_bars:
            return
        df = self.cs.add_indicators(df)
        i = len(df) - 1
        bar, last_ts = df.iloc[i], df.index[i]
        self.stats[symbol] = {"rsi": float("nan"), "ema": float(bar["ema_slow"])}

        pos = self.broker.positions.get(symbol)
        if pos is not None:
            reason = self._manage(symbol, pos, tick, now)
            if reason:
                self._exit(symbol, tick, now, reason)

        if self.last_processed.get(symbol) == last_ts.isoformat():
            return
        bar_end = (last_ts + self.interval).to_pydatetime()
        pos = self.broker.positions.get(symbol)
        if pos is not None:
            if self.cs.trend_flipped(df, i, pos.side):
                self._exit(symbol, tick, now, "reversal candle" if self.ccfg.mode == "price_action" else "trend flip")
        elif self._can_enter(symbol, bar_end):
            side = self.cs.entry_side(df, i)
            if side:
                plan = self.cs.plan(tick, side, float(bar["atr"]), bar)
                if plan:
                    self._open(symbol, plan, tick, bar_end)
        self.last_processed[symbol] = last_ts.isoformat()


class _Tag:
    """Dashboard stand-in for one account: tags its orders and forwards them."""
    def __init__(self, who: str, sink: Callable[[dict], None]) -> None:
        self.who, self.sink = who, sink

    def event(self, ev: dict) -> None:
        self.sink(dict(ev, who=self.who, qty=None))     # share counts are not shown on the duel screen

    def draw(self, snap: dict) -> None:  # the DuelRunner draws one combined screen
        return None


class DuelRunner:
    def __init__(self, cfg: Config, batch_fetcher: Callable, clock: Callable[[], datetime] = now_ist,
                 dashboard=None, ccfg: ClaudeConfig | None = None) -> None:
        self.cfg, self.batch, self.clock, self.dashboard = cfg, batch_fetcher, clock, dashboard
        self._shared: dict[str, pd.DataFrame] = {}

        def sink(ev: dict) -> None:
            if self.dashboard:
                self.dashboard.event(ev)

        self.you = YouTrader(cfg, fetcher=self._fetch, clock=clock, alerts=Alerts(), dashboard=_Tag("YOU", sink))
        self.claude = ClaudeTrader(cfg, ccfg, fetcher=self._fetch, clock=clock, alerts=Alerts(), dashboard=_Tag("CLAUDE", sink))
        oq = getattr(cfg, "options_qty", 0) or (ccfg.fixed_qty if ccfg and ccfg.fixed_qty else 0)
        self.opt = OptionsMirror(cfg.state_dir, oq, dashboard=_Tag("C-OPT", sink)) if oq else None
        self.claude.opt = self.opt

    def _fetch(self, symbol: str, interval: str, period: str) -> pd.DataFrame:
        if symbol not in self._shared:
            raise RuntimeError(f"no data for {symbol}")
        return self._shared[symbol].copy()

    def _market_open(self, now: datetime) -> bool:
        h = self.cfg.hours
        return h.is_trading_day(now.date()) and h.open <= now.time() < h.close

    def snapshot(self, now: datetime) -> dict:
        a, b = self.you._snapshot(now), self.claude._snapshot(now)
        rows = []
        for sym, ra, rb in zip(self.cfg.symbols, a["rows"], b["rows"]):
            rows.append({"symbol": ra["symbol"], "price": ra["price"], "prev_price": ra["prev_price"],
                         "you": {k: ra.get(k) for k in ("side", "qty", "entry")}, "claude": {k: rb.get(k) for k in ("side", "qty", "entry")},
                         "opt": self.opt.row(sym, self.claude.last_price.get(sym), now) if self.opt else {}})
        keep = ("realised", "unrealised", "closed", "wins")
        snap = {"now": now, "interval": self.cfg.interval, "rows": rows,
                "you": {k: a[k] for k in keep}, "claude": {k: b[k] for k in keep}}
        if self.opt:
            snap["opt"] = self.opt.totals(now, self.claude.last_price)
        return snap

    def step(self) -> str:
        now = self.clock()
        if self._market_open(now):
            try:
                self._shared = dict(self.batch(list(self.cfg.symbols), self.cfg.interval, self.cfg.history_period))
            except Exception as e:  # noqa: BLE001
                log.warning("batch download failed (%s); using the last prices", e)
        s1 = self.you.step()
        s2 = self.claude.step()
        if self.dashboard:
            self.dashboard.draw(self.snapshot(now))
        return s1 if s1 == s2 else f"{s1}/{s2}"

    def run_forever(self) -> None:
        import time as _t
        while True:
            try:
                status = self.step()
            except Exception:  # noqa: BLE001
                log.exception("loop error")
                status = "error"
            _t.sleep(self.cfg.poll_seconds if status in ("open", "error") else 60)

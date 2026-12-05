"""Paper-trading loop: many stocks, live ticks, never trades real money.

Each poll (every few seconds):
  * one batched download for all symbols; the newest price (even from a forming candle) is the live tick
  * open positions are checked against their stop / target on every tick
  * strategy signals are evaluated once per *closed* candle and filled at the live tick
  * the dashboard is redrawn with every stock's price, RSI, trend and each open order's profit / loss

Designed to survive the things that killed the 2021 bot:
  * a data/network error is retried and logged; it does not stop the bot
  * only fully closed candles feed the strategy (no signals from a half-formed candle)
  * outside market hours it sleeps instead of exiting
  * open paper positions are saved to disk and survive a restart
  * kill switch (state/KILL file or KILL_SWITCH=1) squares off and blocks entries
"""

from __future__ import annotations

import json
import logging
import time as _time
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import pandas as pd

from .alerts import Alerts
from .backtest import stop_target_hit
from .broker import PaperBroker, Position
from .config import Config
from .data import drop_incomplete, fetch_yfinance
from .display import Dashboard
from .market_hours import now_ist
from .risk import RiskManager
from .strategy import RsiEmaStrategy, Signal

log = logging.getLogger("bot.paper")

Fetcher = Callable[[str, str, str], pd.DataFrame]
BatchFetcher = Callable[[list, str, str], dict]


class PaperTrader:
    STATE_FILE = "paper_state.json"   # subclasses (the duel accounts) use their own file

    def __init__(self, cfg: Config, fetcher: Fetcher = fetch_yfinance,
                 clock: Callable[[], datetime] = now_ist, alerts: Alerts | None = None,
                 batch_fetcher: BatchFetcher | None = None, dashboard: Dashboard | None = None) -> None:
        self.cfg = cfg
        self.fetch = fetcher
        self.batch_fetcher = batch_fetcher
        self.clock = clock
        self.alerts = alerts or Alerts()
        self.dashboard = dashboard
        self.strategy = RsiEmaStrategy(cfg.strategy)
        self.risk = RiskManager(cfg.risk, kill_switch=cfg.kill_switch_on)
        self.interval = pd.Timedelta(cfg.interval.replace("m", "min") if cfg.interval.endswith("m") else cfg.interval)
        self.state_path = Path(cfg.state_dir) / self.STATE_FILE
        self.last_processed: dict[str, str] = {}
        self.last_price: dict[str, float] = {}
        self.prev_price: dict[str, float] = {}
        self.stats: dict[str, dict] = {}
        self._cache: dict[str, pd.DataFrame] = {}
        self.summary_sent_for: str | None = None
        self.kill_announced = False
        self.broker = PaperBroker(cfg.costs, cfg.starting_cash)
        self._load_state()

    # ---------- state ----------
    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        data = json.loads(self.state_path.read_text())
        self.broker = PaperBroker.from_dict(data["broker"], self.cfg.costs)
        self.last_processed = data.get("last_processed", {})
        self.last_price = data.get("last_price", {})
        self.summary_sent_for = data.get("summary_sent_for")
        r = data.get("risk", {})
        if r.get("day"):
            self.risk.day = date.fromisoformat(r["day"])
            self.risk.trades_today = r.get("trades_today", 0)
            self.risk.realised_pnl_today = r.get("realised_pnl_today", 0.0)
        log.info("restored state: %d open position(s), cash %.2f",
                 len(self.broker.positions), self.broker.cash)

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "broker": self.broker.to_dict(),
            "last_processed": self.last_processed,
            "last_price": self.last_price,
            "summary_sent_for": self.summary_sent_for,
            "risk": {"day": self.risk.day.isoformat() if self.risk.day else None,
                     "trades_today": self.risk.trades_today,
                     "realised_pnl_today": self.risk.realised_pnl_today},
        }
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(self.state_path)  # atomic: a crash mid-write can't corrupt state

    # ---------- data ----------
    def _prefetch(self) -> None:
        """One batched download for every symbol; any failure falls back to per-symbol fetches."""
        self._cache = {}
        if self.batch_fetcher is None or len(self.cfg.symbols) < 2:
            return
        try:
            self._cache = dict(self.batch_fetcher(list(self.cfg.symbols), self.cfg.interval, self.cfg.history_period))
        except Exception as e:  # noqa: BLE001
            log.warning("batch download failed (%s); falling back to one request per symbol", e)

    def _fetch_with_retry(self, symbol: str, attempts: int = 3) -> pd.DataFrame:
        if symbol in self._cache:
            return self._cache.pop(symbol)
        delay = 2.0
        for n in range(1, attempts + 1):
            try:
                return self.fetch(symbol, self.cfg.interval, self.cfg.history_period)
            except Exception as e:  # noqa: BLE001
                if n == attempts:
                    raise
                log.warning("%s fetch failed (%s), retry %d/%d in %.0fs", symbol, e, n, attempts - 1, delay)
                _time.sleep(delay)
                delay *= 2
        raise RuntimeError("unreachable")

    # ---------- orders ----------
    def _enter(self, symbol: str, side: int, price: float, ts: datetime) -> None:
        ok, why = self.risk.can_enter(ts.date(), price)  # risk check BEFORE the order
        if not ok:
            self.alerts.send(f"{'BUY' if side > 0 else 'SHORT'} {symbol} blocked by risk: {why}", dedupe_key=f"risk:{why}")
            return
        qty = self.risk.position_size(price)
        p = self.broker.open(symbol, side, qty, price, ts,
                             self.risk.stop_price(price, side), self.risk.target_price(price, side))
        self.risk.record_entry(ts.date())
        verb = "BUY" if side > 0 else "SHORT"
        self.alerts.send(f"PAPER {verb} {symbol} x{qty} @ {p.entry_fill:.2f} SL {p.stop:.2f} TGT {p.target:.2f}")
        if self.dashboard:
            self.dashboard.event({"kind": "entry", "side": "BUY" if side > 0 else "SELL", "time": self.clock().strftime("%H:%M:%S"),
                                  "symbol": symbol.replace(".NS", ""), "qty": qty, "price": p.entry_fill,
                                  "stop": p.stop, "target": p.target})

    def _exit(self, symbol: str, price: float, ts: datetime, reason: str) -> None:
        trade = self.broker.close(symbol, price, ts, reason)
        self.risk.record_exit(ts.date(), trade.net_pnl)
        cost = trade.entry_fill * trade.qty
        verb = "SELL" if trade.side > 0 else "COVER"
        self.alerts.send(f"PAPER {verb} {symbol} x{trade.qty} @ {trade.exit_fill:.2f} "
                         f"({reason}) net P&L {trade.net_pnl:+.2f}")
        if self.dashboard:
            self.dashboard.event({"kind": "exit", "side": "SELL" if trade.side > 0 else "BUY",
                                  "time": self.clock().strftime("%H:%M:%S"), "symbol": symbol.replace(".NS", ""),
                                  "qty": trade.qty, "price": trade.exit_fill, "reason": reason,
                                  "pnl": trade.net_pnl, "pnl_pct": (trade.net_pnl / cost * 100) if cost else 0.0})

    def _square_off_all(self, ts: datetime, reason: str) -> None:
        for sym in list(self.broker.positions):
            price = self.last_price.get(sym, self.broker.positions[sym].entry_raw)
            self._exit(sym, price, ts, reason)

    @staticmethod
    def _tick_exit(pos: Position, tick: float) -> str | None:
        """Live stop / target check on the latest price."""
        if pos.side > 0:
            if tick <= pos.stop:
                return "stop-loss"
            if tick >= pos.target:
                return "target"
        else:
            if tick >= pos.stop:
                return "stop-loss"
            if tick <= pos.target:
                return "target"
        return None

    # ---------- dashboard ----------
    def _snapshot(self, now: datetime) -> dict:
        rows = []
        unrealised = 0.0
        for sym in self.cfg.symbols:
            pos = self.broker.positions.get(sym)
            st = self.stats.get(sym, {})
            price = self.last_price.get(sym)
            row = {"symbol": sym.replace(".NS", ""), "price": price if price is not None else float("nan"),
                   "prev_price": self.prev_price.get(sym), "rsi": st.get("rsi", float("nan")),
                   "ema": st.get("ema", float("nan")), "side": pos.side if pos else 0}
            if pos:
                row.update(qty=pos.qty, entry=pos.entry_fill)
                if price is not None:
                    unrealised += pos.side * (price - pos.entry_fill) * pos.qty
            rows.append(row)
        today = [t for t in self.broker.trades if t.exit_time.date() == now.date()]
        return {"now": now, "interval": self.cfg.interval, "rows": rows,
                "realised": sum(t.net_pnl for t in today), "unrealised": unrealised,
                "closed": len(today), "wins": sum(1 for t in today if t.net_pnl > 0)}

    def _draw(self, now: datetime) -> None:
        if self.dashboard:
            self.dashboard.draw(self._snapshot(now))

    # ---------- one loop iteration ----------
    def step(self) -> str:
        now = self.clock()
        today = now.date()
        hours = self.cfg.hours

        if self.cfg.kill_switch_on():
            if self.broker.positions:
                self._square_off_all(now, "kill-switch")
                self._save_state()
            if not self.kill_announced:
                self.alerts.send("Kill switch is ON — all paper positions closed, no new entries.")
                self.kill_announced = True
            self._draw(now)
            return "killed"
        self.kill_announced = False

        if not hours.is_trading_day(today) or now.time() < hours.open:
            self._draw(now)
            return "closed"

        if now.time() >= hours.close:
            if self.broker.positions:
                self._square_off_all(now, "square-off (market closed)")
            if self.summary_sent_for != today.isoformat():
                todays = [t for t in self.broker.trades if t.exit_time.date() == today]
                pnl = sum(t.net_pnl for t in todays)
                self.alerts.send(f"Day summary {today}: {len(todays)} paper trade(s), "
                                 f"net P&L {pnl:+.2f}, cash {self.broker.cash:.2f}")
                self.summary_sent_for = today.isoformat()
            self._save_state()
            self._draw(now)
            return "after-close"

        self._prefetch()
        for symbol in self.cfg.symbols:
            try:
                self._step_symbol(symbol, now)
            except Exception as e:  # noqa: BLE001 — one bad symbol must not stop the others
                log.exception("error on %s", symbol)
                self.alerts.send(f"Error on {symbol}: {e}", dedupe_key=f"err:{symbol}")
        if hours.must_square_off(now) and self.broker.positions:
            self._square_off_all(now, "square-off")
        self._save_state()
        self._draw(now)
        return "open"

    @staticmethod
    def _above_day_open(df: pd.DataFrame) -> bool:
        today = df[df.index.date == df.index[-1].date()]
        return bool(len(today)) and float(df["close"].iloc[-1]) > float(today["open"].iloc[0])

    def _too_noisy(self, df: pd.DataFrame) -> bool:
        """Noise filter (same idea as CLAUDE's): a Rs-based stop is meaningless on a stock whose normal candle
        range is several times bigger, so skip the entry. Off unless risk.noise_mult and risk.stop_abs are set."""
        rc = self.cfg.risk
        if rc.noise_mult <= 0 or rc.stop_abs <= 0 or len(df) < 15:
            return False
        prev = df["close"].shift(1)
        tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)
        atr = float(tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1])
        return atr > rc.noise_mult * rc.stop_abs

    def _step_symbol(self, symbol: str, now: datetime) -> None:
        raw = self._fetch_with_retry(symbol)
        tick = float(raw["close"].iloc[-1])             # newest price, even from the forming candle
        self.prev_price[symbol] = self.last_price.get(symbol, tick)
        self.last_price[symbol] = tick

        df = drop_incomplete(raw, self.interval, now)   # only fully closed candles feed the strategy
        if len(df) < self.strategy.warmup_bars:
            log.info("%s: only %d closed candles, waiting for warm-up", symbol, len(df))
            return
        df = self.strategy.add_indicators(df)
        i = len(df) - 1
        bar, last_ts = df.iloc[i], df.index[i]
        self.stats[symbol] = {"rsi": float(bar["rsi"]), "ema": float(bar["ema"])}

        # 1) live stop / target on every tick
        pos = self.broker.positions.get(symbol)
        if pos is not None:
            reason = self._tick_exit(pos, tick)
            if reason:
                self._exit(symbol, tick, now, reason)

        # 2) strategy: once per closed candle
        if self.last_processed.get(symbol) == last_ts.isoformat():
            return
        bar_end = (last_ts + self.interval).to_pydatetime()
        hours = self.cfg.hours
        pos = self.broker.positions.get(symbol)
        log.info("%s %s close=%.2f ema=%.2f rsi=%.1f pos=%s", symbol, last_ts.strftime("%H:%M"),
                 bar["close"], bar["ema"], bar["rsi"], ("long" if pos.side > 0 else "short") if pos else "flat")

        if pos is not None:
            if last_ts >= pd.Timestamp(pos.entry_time):  # candles after the entry only
                hit = stop_target_hit(bar, pos)
                if hit:
                    self._exit(symbol, hit[0], now, hit[1])
            if symbol in self.broker.positions:
                if hours.must_square_off(bar_end):
                    self._exit(symbol, tick, now, "square-off")
                elif self.strategy.decide(df, i, pos.side) == Signal.EXIT:
                    self._exit(symbol, tick, now, "signal")
        else:
            sig = self.strategy.decide(df, i, 0)
            if sig in (Signal.BUY, Signal.SHORT):
                if not hours.can_enter(bar_end):
                    log.info("%s %s signal ignored: outside the entry window", symbol, sig.value)
                elif sig == Signal.BUY and self.cfg.risk.bias == "short" and not self._above_day_open(df):
                    log.info("%s BUY ignored: short bias and the stock is below today's open", symbol)
                elif self._too_noisy(df):
                    log.info("%s %s signal ignored: normal candle range is wider than the stop allows", symbol, sig.value)
                else:
                    self._enter(symbol, 1 if sig == Signal.BUY else -1, tick, bar_end)

        self.last_processed[symbol] = last_ts.isoformat()

    # ---------- forever ----------
    def run_forever(self) -> None:
        self.alerts.send(f"Paper bot started: {', '.join(self.cfg.symbols)} "
                         f"({self.cfg.interval}). No real orders will be placed.")
        while True:
            try:
                status = self.step()
            except Exception as e:  # noqa: BLE001
                log.exception("loop error")
                self.alerts.send(f"Loop error: {e}", dedupe_key="loop")
                status = "error"
            sleep_for = self.cfg.poll_seconds if status in ("open", "error") else 60
            log.debug("status=%s, sleeping %ss", status, sleep_for)
            _time.sleep(sleep_for)

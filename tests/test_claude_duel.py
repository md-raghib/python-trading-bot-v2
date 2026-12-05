from datetime import datetime

import numpy as np
import pandas as pd

from bot.claude_strategy import ClaudeConfig, ClaudeStrategy
from bot.config import Config
from bot.data import make_sample
from bot.duel import DuelRunner
from bot.market_hours import IST
from bot.risk import RiskConfig
from bot.strategy import StrategyConfig


def day_bars(n=60, slope=0.02, base=100.0, vol=1000):
    idx = pd.date_range("2026-11-30 09:15", periods=n, freq="1min", tz=IST)
    close = base + np.arange(n) * slope
    return pd.DataFrame({"open": close - 0.01, "high": close + 0.03, "low": close - 0.03, "close": close, "volume": vol}, index=idx)


def test_breakout_with_volume_and_trend_goes_long():
    df = day_bars()
    df.iloc[-1, df.columns.get_loc("close")] = df["high"].iloc[:-1].max() + 0.5   # breaks the 15-bar high
    df.iloc[-1, df.columns.get_loc("high")] = df["close"].iloc[-1] + 0.02
    df.iloc[-1, df.columns.get_loc("volume")] = 2500
    s = ClaudeStrategy(); d = s.add_indicators(df)
    assert s.entry_side(d, len(d) - 1) == 1


def test_no_trade_without_volume_or_in_downtrend():
    df = day_bars()
    df.iloc[-1, df.columns.get_loc("close")] = df["high"].iloc[:-1].max() + 0.5
    s = ClaudeStrategy(); d = s.add_indicators(df)          # breakout but volume is only average
    assert s.entry_side(d, len(d) - 1) == 0
    down = day_bars(slope=-0.02)
    down.iloc[-1, down.columns.get_loc("close")] = down["low"].iloc[:-1].min() - 0.5
    down.iloc[-1, down.columns.get_loc("volume")] = 2500
    d2 = s.add_indicators(down)
    assert s.entry_side(d2, len(d2) - 1) == -1             # mirrored short


def test_plan_sizes_by_risk_and_skips_wild_stocks():
    s = ClaudeStrategy(ClaudeConfig(risk_per_trade=10_000, max_notional=300_000))
    p = s.plan(1000.0, 1, atr=2.0)                          # stop distance 3.0 -> risk 10,000 -> 3,333 shares, capped at 300 by value
    assert p.qty == 300 and abs(p.stop - 997.0) < 1e-9 and abs(p.target - 1006.0) < 1e-9
    p2 = s.plan(100.0, -1, atr=0.4)                         # stop distance 0.6, short
    assert p2.qty == 3000 and p2.stop > 100 > p2.target
    assert s.plan(100.0, 1, atr=1.0) is None                # 1.5% stop is wider than 0.8%: skip


def test_indicators_do_not_look_ahead():
    s = ClaudeStrategy(); df = day_bars()
    a = s.add_indicators(df)
    df2 = df.copy(); df2.iloc[-1, df2.columns.get_loc("high")] += 5
    b = s.add_indicators(df2)
    assert a["hh"].iloc[-1] == b["hh"].iloc[-1] and a["vavg"].iloc[-1] == b["vavg"].iloc[-1]


def test_duel_runs_ten_days_flat_at_close_and_persists(tmp_path):
    data = make_sample(days=10, seed=11, start="2026-11-02")
    clock = type("C", (), {"t": datetime(2026, 11, 2, 9, 20, tzinfo=IST), "__call__": lambda self: self.t})()
    cfg = Config(symbols=["TEST", "TEST2"], interval="5m", state_dir=str(tmp_path), log_dir=str(tmp_path),
                 strategy=StrategyConfig(style="classic", ema_period=10), risk=RiskConfig(fixed_qty=0, max_position_value=100_000, max_trades_per_day=500),
                 starting_cash=1_000_000.0)
    cfg.claude = ClaudeConfig(risk_per_trade=1000, max_notional=100_000, first_entry="09:30", breakout_bars=5, vol_avg_bars=8, vol_mult=1.0)
    batch = lambda syms, i, p: {s: data[data.index <= pd.Timestamp(clock())] for s in syms}
    run = DuelRunner(cfg, batch_fetcher=batch, clock=clock, ccfg=cfg.claude)
    for day in sorted({ts.date() for ts in data.index}):
        for ts in pd.date_range(f"{day} 09:20", f"{day} 15:35", freq="5min", tz=IST):
            clock.t = ts.to_pydatetime(); run.step()
    assert run.you.broker.positions == {} and run.claude.broker.positions == {}
    assert len(run.you.broker.trades) > 0
    assert (tmp_path / "duel_you.json").exists() and (tmp_path / "duel_claude.json").exists()
    snap = run.snapshot(clock.t)
    assert len(snap["rows"]) == 2 and "you" in snap and "claude" in snap

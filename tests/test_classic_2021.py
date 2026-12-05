"""Tests for the 2021 rules (classic style), shorts and fixed-rupee stops."""

from datetime import date, datetime

import pandas as pd
import pytest

from bot.backtest import run_backtest, stop_target_hit
from bot.broker import PaperBroker
from bot.costs import ZERO_COSTS
from bot.data import make_sample
from bot.market_hours import IST, MarketHours
from bot.risk import RiskConfig, RiskManager
from bot.strategy import RsiEmaStrategy, Signal, StrategyConfig

CLASSIC = RsiEmaStrategy(StrategyConfig(style="classic", ema_period=10))


def frame(close, ema_v, rsi_v):
    idx = pd.date_range("2026-11-02 09:30", periods=len(close), freq="5min", tz="Asia/Kolkata")
    return pd.DataFrame({"close": close, "ema": ema_v, "rsi": rsi_v}, index=idx)


def test_classic_long_entry_needs_rsi_band_and_price_above_ema():
    assert CLASSIC.decide(frame([100, 101], [99, 99], [45, 55]), 1, 0) == Signal.BUY
    assert CLASSIC.decide(frame([100, 101], [99, 99], [45, 75]), 1, 0) == Signal.HOLD   # RSI above 70
    assert CLASSIC.decide(frame([100, 101], [99, 99], [45, 25]), 1, 0) == Signal.HOLD   # RSI below 30


def test_classic_short_entry_needs_rsi_50_and_price_below_ema():
    assert CLASSIC.decide(frame([100, 98], [99, 99], [60, 55]), 1, 0) == Signal.SHORT
    assert CLASSIC.decide(frame([100, 98], [99, 99], [60, 45]), 1, 0) == Signal.HOLD    # RSI < 50


def test_classic_exits():
    assert CLASSIC.decide(frame([100, 98], [99, 99], [50, 45]), 1, 1) == Signal.EXIT    # long: RSI>=30 & below EMA
    assert CLASSIC.decide(frame([100, 101], [99, 99], [50, 45]), 1, 1) == Signal.HOLD
    assert CLASSIC.decide(frame([100, 101], [99, 99], [50, 25]), 1, -1) == Signal.EXIT  # short: RSI<=30 & above EMA
    assert CLASSIC.decide(frame([100, 98], [99, 99], [50, 25]), 1, -1) == Signal.HOLD


def test_classic_holds_during_warmup():
    assert CLASSIC.decide(frame([100, 101], [99, float("nan")], [45, 55]), 1, 0) == Signal.HOLD


def test_unknown_style_rejected():
    with pytest.raises(ValueError):
        RsiEmaStrategy(StrategyConfig(style="nope"))


def test_fixed_qty_and_rupee_stops_for_both_sides():
    r = RiskManager(RiskConfig(fixed_qty=1, stop_abs=5, target_abs=8))
    assert r.position_size(400) == 1 and r.can_enter(date(2026, 11, 2), 400)[0]
    assert r.stop_price(400, 1) == 395 and r.target_price(400, 1) == 408     # long
    assert r.stop_price(400, -1) == 405 and r.target_price(400, -1) == 392   # short


def test_short_pnl_and_cash():
    b = PaperBroker(ZERO_COSTS, 10_000)
    t0 = datetime(2026, 11, 2, 9, 35, tzinfo=IST)
    b.open("X", -1, 10, 100, t0, 105, 92)
    assert b.equity({"X": 100}) == pytest.approx(10_000)
    assert b.equity({"X": 95}) == pytest.approx(10_050)       # price fell: short gains
    trade = b.close("X", 95, t0, "target")
    assert trade.side == -1 and trade.net_pnl == pytest.approx(50)
    assert b.cash == pytest.approx(10_050)
    b.open("X", -1, 10, 100, t0, 105, 92)
    assert b.close("X", 104, t0, "x").net_pnl == pytest.approx(-40)


def test_short_stop_and_target_detection():
    b = PaperBroker(ZERO_COSTS, 10_000)
    t0 = datetime(2026, 11, 2, 9, 35, tzinfo=IST)
    pos = b.open("X", -1, 1, 100, t0, 105, 92)
    bar = lambda o, h, l, c: pd.Series({"open": o, "high": h, "low": l, "close": c})  # noqa: E731
    assert stop_target_hit(bar(100, 106, 99, 104), pos) == (105, "stop-loss")
    assert stop_target_hit(bar(100, 101, 91, 95), pos) == (92, "target")
    assert stop_target_hit(bar(110, 112, 109, 111), pos) == (110, "stop-loss")   # gap above the stop
    assert stop_target_hit(bar(100, 101, 99, 100), pos) is None


def test_old_positions_without_side_still_load():
    data = {"cash": 1000.0, "starting_cash": 1000.0, "trades": [], "positions": {
        "X": {"symbol": "X", "qty": 1, "entry_raw": 10.0, "entry_fill": 10.0, "entry_fees": 0.0,
              "entry_time": "2026-11-02T09:30:00+05:30", "stop": 9.0, "target": 12.0}}}
    assert PaperBroker.from_dict(data, ZERO_COSTS).positions["X"].side == 1


def test_classic_backtest_takes_longs_and_shorts_and_ends_flat():
    df = make_sample(days=30, seed=21)
    res = run_backtest(df, "T", CLASSIC, RiskConfig(fixed_qty=1, stop_abs=5, target_abs=8, max_trades_per_day=20),
                       ZERO_COSTS, MarketHours(first_entry=pd.Timestamp("09:30").time()))
    s = res.summary()
    assert s["longs"] > 0 and s["shorts"] > 0
    for t in res.trades:
        assert t.entry_time.date() == t.exit_time.date()
        assert t.entry_time.time() >= pd.Timestamp("09:30").time()
        assert t.qty == 1

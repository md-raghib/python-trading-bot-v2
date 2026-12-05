import math
from datetime import date, datetime

from bot.market_hours import IST
from bot.options_sim import OptionsMirror, atm_strike, bs_price, monthly_expiry, years_to_expiry


def test_put_call_parity():
    s, k, t, v, r = 1000.0, 1000.0, 0.08, 0.3, 0.065
    c, p = bs_price(s, k, t, v, "CE", r), bs_price(s, k, t, v, "PE", r)
    assert math.isclose(c - p, s - k * math.exp(-r * t), abs_tol=1e-6)


def test_monthly_expiry_is_last_tuesday():
    assert monthly_expiry(date(2026, 12, 1)) == date(2026, 12, 29)
    assert monthly_expiry(date(2026, 12, 30)) == date(2027, 1, 26)
    assert monthly_expiry(date(2026, 12, 29)).weekday() == 1


def test_atm_strike_steps():
    assert atm_strike(1083.15) == 1080
    assert atm_strike(206.57) == 207.5
    assert atm_strike(921.0) == 920


def test_mirror_call_gains_when_stock_rises(tmp_path):
    m = OptionsMirror(str(tmp_path), qty=10_000)
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=IST); t1 = datetime(2026, 12, 1, 10, 30, tzinfo=IST)
    m.on_open("SBIN.NS", +1, 1000.0, t0, 0.3)
    assert m.positions["SBIN.NS"].kind == "CE" and m.positions["SBIN.NS"].qty == 10_000
    m.on_close("SBIN.NS", 1010.0, t1, "target")
    tr = m.trades[-1]
    assert tr.net_pnl > 0 and tr.exit_prem > tr.entry_prem
    # a Rs10 move on a ~0.5 delta option is roughly Rs5 of premium -> about Rs50,000 on 10,000 qty
    assert 30_000 < tr.net_pnl < 70_000
    # state survives a restart
    assert len(OptionsMirror(str(tmp_path), qty=10_000).trades) == 1


def test_mirror_put_for_short_and_loss_capped(tmp_path):
    m = OptionsMirror(str(tmp_path), qty=10_000)
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    m.on_open("PNB.NS", -1, 110.0, t0, 0.3)
    p = m.positions["PNB.NS"]
    assert p.kind == "PE"
    m.on_close("PNB.NS", 200.0, datetime(2026, 12, 1, 11, 0, tzinfo=IST), "stop-loss")
    assert m.trades[-1].net_pnl >= -p.entry_prem * p.qty - 1e-6     # buying options: loss is at most the premium
    assert years_to_expiry(t0, date(2026, 12, 29)) > 0

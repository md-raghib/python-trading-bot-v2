from datetime import datetime

from bot.display import GREEN, RED, Dashboard, format_event, money, render, sign_code

NOW = datetime(2026, 11, 27, 13, 5, 0)


def entry(side):
    return {"kind": "entry", "side": side, "time": "13:05:01", "symbol": "PNB", "qty": 10,
            "price": 147.65, "stop": 147.0, "target": 148.5}


def exit_(side, pnl):
    return {"kind": "exit", "side": side, "time": "13:09:10", "symbol": "PNB", "qty": 10,
            "price": 148.5, "reason": "target", "pnl": pnl, "pnl_pct": 0.5}


def test_buy_is_green_sell_is_red():
    assert f"{GREEN}BUY " in format_event(entry("BUY"))
    assert f"{RED}SELL" in format_event(entry("SELL"))
    assert "(short)" in format_event(entry("SELL")) and "(cover)" in format_event(exit_("BUY", 5))


def test_profit_green_loss_red():
    assert sign_code(10) == GREEN and sign_code(-10) == RED and sign_code(0) == ""
    assert GREEN in format_event(exit_("SELL", 42.5))
    assert RED in format_event(exit_("SELL", -42.5))
    assert money(1234.5) == "+₹1,234.50" and money(-5) == "-₹5.00" and money(0) == " ₹0.00"


def snap(price, prev, side=1):
    return {"now": NOW, "interval": "3m", "realised": 0.0, "unrealised": 0.0, "closed": 0, "wins": 0,
            "rows": [{"symbol": "PNB", "price": price, "prev_price": prev, "rsi": 55.0, "ema": 147.0,
                      "side": side, "qty": 10, "entry": 147.0},
                     {"symbol": "WAIT", "price": float("nan"), "prev_price": None, "rsi": float("nan"),
                      "ema": float("nan"), "side": 0}]}


def test_render_shows_live_pnl_with_tick_arrows():
    up = render(snap(148.0, 147.5), [], color=True)
    assert "▲" in up and "+₹10.00" in up and GREEN in up
    down = render(snap(146.0, 146.5), [], color=True)
    assert "▼" in down and "-₹10.00" in down and RED in down
    assert "waiting for data" in up and "Subscribe" in up and "not financial advice" in up


def test_short_position_profits_when_price_falls():
    text = render(snap(146.0, 146.5, side=-1), [], color=False)
    assert "SHORT" in text and "+₹10.00" in text


def test_render_without_color_has_no_escape_codes():
    assert "\033[" not in render(snap(148.0, 147.5), [exit_("SELL", 5)], color=False)


def test_dashboard_plain_mode_prints_order_lines(capsys):
    d = Dashboard(enabled=True)          # pytest's stdout is not a terminal -> plain mode
    d.event(entry("BUY"))
    d.draw(snap(148.0, 147.5))           # draw is a no-op when not a terminal
    out = capsys.readouterr().out
    assert "BUY" in out and "PNB" in out and "TRADING BOT" not in out

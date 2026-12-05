import pandas as pd

from bot.claude_strategy import ClaudeConfig, ClaudeStrategy


def _frame(rows):
    idx = pd.date_range("2026-12-01 09:15", periods=len(rows), freq="3min", tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).assign(volume=1000)


def _uptrend(n=14, start=100.0):
    rows, p = [], start
    for i in range(n):                       # gentle staircase: higher highs and higher lows
        o = p; c = p + (0.3 if i % 3 else -0.1); rows.append([o, max(o, c) + 0.1, min(o, c) - 0.1, c]); p = c
    return rows


def test_long_on_decisive_breakout_candle():
    rows = _uptrend()
    last = rows[-1][3]
    rows.append([last, last + 1.05, last - 0.05, last + 1.0])       # big green candle closing above the last 3 highs
    cs = ClaudeStrategy(ClaudeConfig(mode="price_action"))
    df = cs.add_indicators(_frame(rows))
    assert cs.entry_side(df, len(df) - 1) == 1


def test_no_trade_on_small_body_candle():
    rows = _uptrend()
    last = rows[-1][3]
    rows.append([last, last + 1.5, last - 0.8, last + 0.2])         # long wicks, small body
    cs = ClaudeStrategy(ClaudeConfig(mode="price_action"))
    df = cs.add_indicators(_frame(rows))
    assert cs.entry_side(df, len(df) - 1) == 0


def test_short_is_the_mirror_image():
    rows = [[200 - o, 200 - l, 200 - h, 200 - c] for o, h, l, c in _uptrend()]
    last = rows[-1][3]
    rows.append([last, last + 0.05, last - 1.05, last - 1.0])
    cs = ClaudeStrategy(ClaudeConfig(mode="price_action"))
    df = cs.add_indicators(_frame(rows))
    assert cs.entry_side(df, len(df) - 1) == -1


def test_stop_is_rs1_to_1_5_and_target_is_2x():
    cs = ClaudeStrategy(ClaudeConfig(mode="price_action", fixed_qty=10_000))
    far = cs.plan(500.0, 1, 0.8, {"low": 495.0, "high": 500.5})      # candle low Rs5 away -> clamped to Rs1.5
    near = cs.plan(500.0, 1, 0.8, {"low": 499.8, "high": 500.5})     # Rs0.2 away -> widened to Rs1.0
    assert far.stop == 498.5 and far.target == 503.0 and far.qty == 10_000
    assert near.stop == 499.0 and near.target == 502.0
    short = cs.plan(500.0, -1, 0.8, {"low": 499.0, "high": 501.2})
    assert short.stop == 501.2 and short.target == 497.6


def test_skips_stocks_where_rs1_5_is_noise():
    cs = ClaudeStrategy(ClaudeConfig(mode="price_action", fixed_qty=10_000))
    assert cs.plan(12_000.0, 1, 20.0, {"low": 11_990.0, "high": 12_001.0}) is None   # ATR Rs20 >> Rs1.5 stop


def test_you_noise_filter(tmp_path):
    from dataclasses import replace
    from bot.config import load_config
    from bot.runner import PaperTrader
    cfg = load_config("config.yaml"); cfg = replace(cfg, state_dir=str(tmp_path), log_dir=str(tmp_path))
    tr = PaperTrader(cfg, fetcher=lambda *a: None)
    calm = _frame([[100 + i * 0.01, 100.3 + i * 0.01, 99.8 + i * 0.01, 100.1 + i * 0.01] for i in range(20)])
    wild = _frame([[5000 + i, 5015 + i, 4985 + i, 5005 + i] for i in range(20)])
    assert not tr._too_noisy(calm) and tr._too_noisy(wild)

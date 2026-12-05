"""Replay one past trading day through the duel engine (sanity check only, no tuning).
Usage: .venv/bin/python tools/replay_duel.py 2026-11-27 [interval] [qty] [key=value ...]
  interval 1m or 3m (3m is built from 1m); qty >0 = fixed shares for both accounts; key=value overrides claude settings."""
import os
import sys, tempfile, warnings
from dataclasses import replace
from datetime import datetime
import pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, ".")
from bot.config import load_config
from bot.data import fetch_many_yfinance, resample_ohlc
from bot.duel import DuelRunner
from bot.market_hours import IST

day = sys.argv[1] if len(sys.argv) > 1 else "2026-11-27"
cfg = load_config("config.yaml"); cfg = replace(cfg, state_dir=tempfile.mkdtemp(), log_dir=tempfile.mkdtemp())
IV = sys.argv[2] if len(sys.argv) > 2 else cfg.interval
QTY = int(sys.argv[3]) if len(sys.argv) > 3 else 0
over = dict(a.split("=") for a in sys.argv[4:])
cc = replace(cfg.claude, **{k: type(getattr(cfg.claude, k))(v) for k, v in over.items()})
if QTY: cc = replace(cc, fixed_qty=QTY, daily_loss_limit=10**9)
rk = replace(cfg.risk, fixed_qty=QTY, max_loss_per_day=10**9) if QTY else cfg.risk
cfg = replace(cfg, interval=IV, claude=cc, risk=rk, starting_cash=max(cfg.starting_cash, 120_000_000 if QTY else 0))
data = fetch_many_yfinance(list(cfg.symbols), "1m", "7d")
print("days available:", sorted({d for df in data.values() for d in df.index.date})[-6:])
class Clock:
    t = datetime.fromisoformat(f"{day}T09:20:00").replace(tzinfo=IST)
    def __call__(self): return self.t
clock = Clock()
def batch(syms, interval, period):
    out = {}
    for s in syms:
        df = data[s]; df = df[df.index <= pd.Timestamp(clock())].copy()
        if len(df): df.iloc[-1, df.columns.get_loc("close")] = df["open"].iloc[-1]    # the forming candle: only its open is known
        if IV == "3m" and len(df):
            tick = df["close"].iloc[-1]; df = resample_ohlc(df, 3); df.iloc[-1, df.columns.get_loc("close")] = tick
        out[s] = df
    return out
run = DuelRunner(cfg, batch_fetcher=batch, clock=clock, ccfg=cfg.claude)
print("interval", cfg.interval, "qty", QTY or "default", "claude overrides", over)
for ts in pd.date_range(f"{day} 09:20", f"{day} 15:31", freq="1min", tz=IST):
    clock.t = ts.to_pydatetime(); run.step()
for name, tr in (("YOU    (2021 rules)", run.you), ("CLAUDE (new rules) ", run.claude)):
    t = tr.broker.trades; w = sum(1 for x in t if x.net_pnl > 0)
    best = max(t, key=lambda x: x.net_pnl) if t else None; worst = min(t, key=lambda x: x.net_pnl) if t else None
    reasons = {}
    for x in t: reasons[x.reason] = reasons.get(x.reason, 0) + 1
    print(f"{name} trades {len(t):4d}  wins {w:4d}  net P&L {sum(x.net_pnl for x in t):>12,.0f}  best {best.net_pnl if best else 0:>9,.0f}  worst {worst.net_pnl if worst else 0:>9,.0f}  exits {reasons}")

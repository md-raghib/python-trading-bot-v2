"""Candle data: CSV files, Yahoo Finance (optional), and synthetic demo data.

All functions return a DataFrame indexed by tz-aware IST candle *start* time
with columns: open, high, low, close, volume.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

import numpy as np
import pandas as pd

from .market_hours import IST

COLUMNS = ["open", "high", "low", "close", "volume"]


def normalise(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):  # newer yfinance returns (field, ticker)
        df.columns = df.columns.get_level_values(0)
    df.columns = [str(c).strip().lower() for c in df.columns]
    if "adj close" in df.columns and "close" not in df.columns:
        df = df.rename(columns={"adj close": "close"})
    missing = [c for c in ["open", "high", "low", "close"] if c not in df.columns]
    if missing:
        raise ValueError(f"candle data is missing columns: {missing}")
    if "volume" not in df.columns:
        df["volume"] = 0

    idx = pd.DatetimeIndex(pd.to_datetime(df.index))
    idx = idx.tz_localize(IST) if idx.tz is None else idx.tz_convert(IST)
    df.index = idx
    df.index.name = "timestamp"
    df = df[COLUMNS].astype(float)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df.dropna(subset=["open", "high", "low", "close"])


def load_csv(path: str) -> pd.DataFrame:
    raw = pd.read_csv(path)
    for col in ("timestamp", "datetime", "date", "Datetime", "Date"):
        if col in raw.columns:
            raw = raw.set_index(col)
            break
    else:
        raise ValueError("CSV needs a timestamp/datetime/date column")
    return normalise(raw)


# Intervals Yahoo does not offer are built by resampling a finer one.
_BASE_INTERVAL = {"3m": "1m"}


def resample_ohlc(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Aggregate candles into `minutes`-minute candles aligned to the start of the day
    (09:15 is a multiple of 3 and 5 minutes, so NSE sessions line up)."""
    out = df.resample(f"{minutes}min", origin="start_day").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return out.dropna(subset=["open", "high", "low", "close"])


def _finish(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    df = normalise(df)
    if interval in _BASE_INTERVAL:
        df = resample_ohlc(df, int(interval[:-1]))
    return df


def fetch_yfinance(symbol: str, interval: str = "5m", period: str = "30d") -> pd.DataFrame:
    """Free, near-real-time data — fine for demos and paper trading, NOT for real trading.
    Yahoo limits intraday history (1m: about 7 days, 5m: about 60 days). 3m is built from 1m.
    NSE symbols need the .NS suffix, e.g. RELIANCE.NS."""
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("pip install yfinance to download data") from e
    df = yf.download(symbol, interval=_BASE_INTERVAL.get(interval, interval), period=period,
                     progress=False, auto_adjust=False, threads=False)
    if df is None or df.empty:
        raise RuntimeError(f"no data returned for {symbol}")
    return _finish(df, interval)


def fetch_many_yfinance(symbols: list[str], interval: str = "5m", period: str = "5d") -> dict[str, pd.DataFrame]:
    """One batched request for many symbols. Symbols with no data are simply left out."""
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("pip install yfinance to download data") from e
    raw = yf.download(list(symbols), interval=_BASE_INTERVAL.get(interval, interval), period=period,
                      progress=False, auto_adjust=False, group_by="ticker", threads=True)
    out: dict[str, pd.DataFrame] = {}
    if raw is None or raw.empty:
        return out
    for sym in symbols:
        try:
            part = raw[sym] if isinstance(raw.columns, pd.MultiIndex) else raw
            part = part.dropna(how="all")
            if not part.empty:
                out[sym] = _finish(part, interval)
        except KeyError:
            continue
    return out


def infer_interval(df: pd.DataFrame) -> pd.Timedelta:
    diffs = df.index.to_series().diff().dropna()
    diffs = diffs[diffs < pd.Timedelta(hours=6)]  # ignore overnight gaps
    if diffs.empty:
        return pd.Timedelta(minutes=5)
    return diffs.mode().iloc[0]


def drop_incomplete(df: pd.DataFrame, interval: pd.Timedelta, now: datetime) -> pd.DataFrame:
    """Keep only candles that have fully closed. Acting on a still-forming candle
    is a classic live-trading bug: the signal can disappear before the candle ends."""
    return df[df.index + interval <= pd.Timestamp(now)]


def make_sample(days: int = 20, interval_minutes: int = 5, seed: int = 7,
                start_price: float = 1000.0, start: str = "2026-10-01") -> pd.DataFrame:
    """SYNTHETIC random-walk candles inside NSE hours. For demos and tests only."""
    rng = np.random.default_rng(seed)
    rows, price = [], start_price
    d = pd.Timestamp(start).date()
    made = 0
    while made < days:
        if d.weekday() < 5:
            t = datetime.combine(d, time(9, 15), tzinfo=IST)
            end = datetime.combine(d, time(15, 30), tzinfo=IST)
            price *= 1 + rng.normal(0, 0.004)  # overnight gap
            drift = rng.normal(0, 0.0004)
            while t < end:
                o = price
                c = o * (1 + drift + rng.normal(0, 0.0025))
                h = max(o, c) * (1 + abs(rng.normal(0, 0.001)))
                l = min(o, c) * (1 - abs(rng.normal(0, 0.001)))
                rows.append((t, o, h, l, c, int(rng.integers(1_000, 50_000))))
                price = c
                t += timedelta(minutes=interval_minutes)
            made += 1
        d += timedelta(days=1)
    df = pd.DataFrame(rows, columns=["timestamp", *COLUMNS]).set_index("timestamp")
    return normalise(df)

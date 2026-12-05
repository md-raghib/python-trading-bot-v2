"""Liquid NSE stocks that tend to move a lot intraday. `python -m bot scan` ranks them live."""

UNIVERSE = [
    "ADANIENT", "ADANIPORTS", "ADANIPOWER", "TATASTEEL", "JSWSTEEL", "VEDL", "HINDALCO", "SAIL", "NMDC",
    "SBIN", "AXISBANK", "ICICIBANK", "KOTAKBANK", "BAJFINANCE", "INDUSINDBK", "YESBANK", "IDFCFIRSTB",
    "PNB", "BANKBARODA", "CANBK", "ETERNAL", "PAYTM", "NYKAA", "IRCTC", "RVNL", "SUZLON", "IDEA",
    "BHEL", "NHPC", "IREDA", "HAL", "BEL", "TRENT", "DIXON", "COALINDIA", "ONGC", "IOC", "BPCL", "GAIL",
    "TATAPOWER", "TATAMOTORS", "MARUTI", "M&M", "LT", "RELIANCE", "INFY", "TCS", "WIPRO", "POLYCAB",
    "JIOFIN", "HINDCOPPER", "SONATSOFTW",
]


def yahoo(symbols=UNIVERSE) -> list[str]:
    return [f"{s}.NS" for s in symbols]

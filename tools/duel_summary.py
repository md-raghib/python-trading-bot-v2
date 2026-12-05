"""Summary of the saved duel (state/duel_*.json): trades, wins, net P&L, best/worst, intraday high/low.
Usage: .venv/bin/python tools/duel_summary.py [state_dir]"""
import json, collections, sys
from pathlib import Path

def summ(name, tr, opn):
    if not tr:
        print(f"== {name}: no closed trades, still open {opn}"); return
    w = [t for t in tr if t["net_pnl"] > 0]; l = [t for t in tr if t["net_pnl"] <= 0]
    by = collections.defaultdict(float)
    for t in tr: by[t["symbol"].replace(".NS", "")] += t["net_pnl"]
    rs = collections.Counter(t["reason"] for t in tr)
    sides = collections.Counter(("LONG" if t["side"] > 0 else "SHORT") if "side" in t else t.get("kind") for t in tr)
    best = max(tr, key=lambda t: t["net_pnl"]); worst = min(tr, key=lambda t: t["net_pnl"])
    run = hi = lo = 0; hit = lot = ""
    for t in sorted(tr, key=lambda t: t["exit_time"]):
        run += t["net_pnl"]
        if run > hi: hi, hit = run, t["exit_time"][11:16]
        if run < lo: lo, lot = run, t["exit_time"][11:16]
    s = sorted(by.items(), key=lambda x: x[1])
    print(f"== {name}: NET ₹{sum(t['net_pnl'] for t in tr):,.0f} | {len(tr)} trades {dict(sides)} | wins {len(w)} ({len(w)/len(tr):.0%}) | still open {opn}")
    print(f"   avg win ₹{sum(t['net_pnl'] for t in w)/max(1,len(w)):,.0f}  avg loss ₹{sum(t['net_pnl'] for t in l)/max(1,len(l)):,.0f}  exits {dict(rs)}")
    print(f"   best trade {best['symbol'].replace('.NS','')} ₹{best['net_pnl']:,.0f}  worst trade {worst['symbol'].replace('.NS','')} ₹{worst['net_pnl']:,.0f}")
    print(f"   best stock {s[-1][0]} ₹{s[-1][1]:,.0f}  worst stock {s[0][0]} ₹{s[0][1]:,.0f}  day high ₹{hi:,.0f} at {hit}  day low ₹{lo:,.0f} at {lot}")

st = Path(sys.argv[1] if len(sys.argv) > 1 else "state")
for f, n in (("duel_you", "YOU (2021 rules)"), ("duel_claude", "CLAUDE (price action)")):
    p = st / f"{f}.json"
    if p.exists():
        d = json.load(open(p)); summ(n, d["broker"]["trades"], len(d["broker"]["positions"]))
p = st / "duel_claude_options.json"
if p.exists():
    o = json.load(open(p)); summ("CLAUDE OPTIONS (simulated)", o["trades"], len(o["positions"]))
print("(closed trades only; zero costs; paper trading, not financial advice)")

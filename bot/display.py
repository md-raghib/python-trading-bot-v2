"""Live terminal dashboard: green BUY / red SELL, green profit / red loss, tick arrows.

Everything that formats text is a pure function (easy to test). The Dashboard class only
redraws the screen. When stdout is not a terminal it falls back to plain, one-line events.
"""

from __future__ import annotations

import math
import shutil
import sys
from collections import deque
from datetime import datetime

GREEN = "\033[1;32m"
RED = "\033[1;31m"
YELLOW = "\033[1;33m"
MAGENTA = "\033[1;35m"
CYAN = "\033[1;36m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"
CHANNEL = "youtube.com/@LearnDevOpswithRaghib00"


def paint(text: str, code: str, on: bool = True) -> str:
    return f"{code}{text}{RESET}" if (on and code) else text


def sign_code(v: float) -> str:
    v = round(v, 2)
    return GREEN if v > 0 else RED if v < 0 else ""


def money(v: float) -> str:
    v = round(v, 2)
    sign = "+" if v > 0 else "-" if v < 0 else " "
    return f"{sign}₹{abs(v):,.2f}"


def _nan(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def format_event(ev: dict, color: bool = True) -> str:
    """One order line. BUY is green, SELL is red; the P&L on exits is green or red."""
    side = ev["side"]
    label = paint("BUY " if side == "BUY" else "SELL", GREEN if side == "BUY" else RED, color)
    qty = f" x{ev['qty']:<5}" if ev.get("qty") is not None else ""
    head = f"{paint(ev['time'], DIM, color)}  {label}  {ev['symbol']:<12}{qty} @ {ev['price']:>10,.2f}"
    if ev["kind"] == "entry":
        note = " (short)" if side == "SELL" else ""
        if _nan(ev.get("stop")):
            return f"{head}{note}   (option, premium estimate)"
        return f"{head}{note}   SL {ev['stop']:,.2f}  TGT {ev['target']:,.2f}"
    note = " (cover)" if side == "BUY" else ""
    pnl = ev["pnl"]
    pnl_txt = paint(f"{money(pnl)} ({ev['pnl_pct']:+.2f}%)", sign_code(pnl), color)
    return f"{head}{note}  [{ev['reason']}]  P&L {pnl_txt}"


def render(snap: dict, events: list[dict], color: bool = True, width: int = 100, height: int = 32) -> str:
    """Full-screen frame. `snap` = {now, interval, rows, realised, unrealised, closed, wins}."""
    width = max(60, min(width, 110))
    L: list[str] = []
    now: datetime = snap["now"]
    title = f" TRADING BOT · RSI+EMA · {snap['interval']} candles · {len(snap['rows'])} stocks · PAPER (simulated money)"
    L.append(paint(title.ljust(width - 9) + now.strftime("%H:%M:%S"), CYAN, color))
    L.append(paint(f" 👍 Like   🔔 Subscribe   📤 Share    ▶ {CHANNEL}", RED, color))
    L.append(paint(" ⚠  Educational only · paper trading, no real orders · not financial advice", YELLOW, color))
    L.append("")
    L.append(paint(f" {'SYMBOL':<13}{'PRICE':>11}  {'RSI':>5}  {'TREND':<6} {'POSITION':<25}{'OPEN P&L':>19}", BOLD, color))
    L.append(" " + "─" * (width - 2))

    for r in snap["rows"]:
        price, prev = r.get("price"), r.get("prev_price")
        if _nan(price):
            L.append(f" {r['symbol']:<13}{paint('waiting for data…', DIM, color)}")
            continue
        up, down = (prev is not None and price > prev), (prev is not None and price < prev)
        arrow = "▲" if up else "▼" if down else "•"
        price_cell = paint(f"{price:>10,.2f}{arrow}", GREEN if up else RED if down else "", color)
        rsi_v, ema_v = r.get("rsi"), r.get("ema")
        rsi_cell = f"{rsi_v:5.1f}" if not _nan(rsi_v) else "  -  "
        if _nan(ema_v):
            trend_cell = f"{'-':<6}"
        else:
            trend_cell = paint(f"{'UP' if price > ema_v else 'DOWN':<6}", GREEN if price > ema_v else RED, color)
        side = r.get("side", 0)
        if side:
            pos_plain = f"{'LONG' if side > 0 else 'SHORT'} x{r['qty']} @ {r['entry']:,.2f}"
            pos_cell = paint(f"{pos_plain:<25}", BOLD, color)
            pnl = side * (price - r["entry"]) * r["qty"]
            pct = round(side * (price - r["entry"]) / r["entry"] * 100, 2) + 0.0
            pnl_cell = paint(f"{money(pnl)} {pct:+.2f}%".rjust(19), sign_code(pnl), color)
        else:
            pos_cell = paint(f"{'watching':<25}", DIM, color)
            pnl_cell = ""
        L.append(f" {r['symbol']:<13}{price_cell}  {rsi_cell}  {trend_cell} {pos_cell}{pnl_cell}")

    total = snap["realised"] + snap["unrealised"]
    L.append(" " + "─" * (width - 2))
    L.append(
        f" DAY P&L {paint(money(total), sign_code(total), color)}"
        f"    closed {paint(money(snap['realised']), sign_code(snap['realised']), color)}"
        f"    open {paint(money(snap['unrealised']), sign_code(snap['unrealised']), color)}"
        f"    trades {snap['closed']} ({paint('✔ ' + str(snap['wins']), GREEN, color)}"
        f" / {paint('✘ ' + str(snap['closed'] - snap['wins']), RED, color)})"
    )
    L.append("")
    L.append(paint(" RECENT ORDERS", BOLD, color))
    room = max(3, height - len(L) - 2)
    shown = events[-room:]
    if not shown:
        L.append(paint(" waiting for the first signal…", DIM, color))
    for ev in shown:
        L.append(" " + format_event(ev, color))
    return "\n".join(L)


def render_duel(snap: dict, events: list[dict], color: bool = True, width: int = 100, height: int = 40) -> str:
    """YOU vs CLAUDE: one score line per account, one row per stock, tagged orders underneath."""
    width = max(80, min(width, 132))
    L: list[str] = []
    now: datetime = snap["now"]
    has_opt = "opt" in snap
    title = f" YOU vs CLAUDE{' vs CLAUDE OPTIONS' if has_opt else ''} · paper trading demo · {snap['interval']} candles · {len(snap['rows'])} stocks"
    L.append(paint(title.ljust(width - 9) + now.strftime("%H:%M:%S"), CYAN, color))
    L.append(paint(f" 👍 Like   🔔 Subscribe   📤 Share    ▶ {CHANNEL}", RED, color))
    L.append(paint(" ⚠  Demonstration only · simulated money · not financial advice" + (" · option prices are ESTIMATES (Black-Scholes)" if has_opt else ""), YELLOW, color))
    L.append("")
    accts = [("YOU    (2021 rules)  ", "you", "YOU"), ("CLAUDE (stocks)      ", "claude", "CLAUDE")]
    if has_opt:
        accts.append(("CLAUDE (options, sim)", "opt", "C-OPT"))
    tots = {tag: snap[key]["realised"] + snap[key]["unrealised"] for _, key, tag in accts}
    best = max(tots.values())
    lead = [tag for tag, v in tots.items() if v == best][0] if list(tots.values()).count(best) == 1 else ""
    for name, key, tag in accts:
        tot = tots[tag]
        a = snap[key]
        mark = paint(" ◀ leading", YELLOW, color) if lead == tag else ""
        L.append(f" {paint(name, BOLD, color)}  DAY P&L {paint(money(tot), sign_code(tot), color)}   closed {paint(money(a['realised']), sign_code(a['realised']), color)}   open {paint(money(a['unrealised']), sign_code(a['unrealised']), color)}   trades {a['closed']} ({paint('✔ ' + str(a['wins']), GREEN, color)} / {paint('✘ ' + str(a['closed'] - a['wins']), RED, color)}){mark}")
    L.append("")
    L.append(paint(f" {'SYMBOL':<12}{'PRICE':>11}   {'YOU':<14}{'OPEN P&L':>13}   {'CLAUDE':<14}{'OPEN P&L':>13}" + (f"   {'CLAUDE OPTION':<20}{'OPEN P&L':>13}" if has_opt else ""), BOLD, color))
    L.append(" " + "─" * (width - 2))
    many = len(snap["rows"]) > 20
    rows = [r for r in snap["rows"] if (r["you"].get("side") or r["claude"].get("side") or r.get("opt"))] if many else snap["rows"]
    if many:
        waiting = sum(1 for r in snap["rows"] if _nan(r.get("price")))
        L.append(paint(f" Watching {len(snap['rows'])} Nifty 50 stocks · {len(rows)} in a trade now" + (f" · {waiting} waiting for data" if waiting else ""), DIM, color))
        if not rows:
            L.append(paint(" no open trades right now…", DIM, color))
    for r in rows:
        price, prev = r.get("price"), r.get("prev_price")
        if _nan(price):
            L.append(f" {r['symbol']:<12}{paint('waiting for data…', DIM, color)}")
            continue
        arrow = "▲" if (prev is not None and price > prev) else "▼" if (prev is not None and price < prev) else "•"
        pc = paint(f"{price:>10,.2f}{arrow}", GREEN if arrow == "▲" else RED if arrow == "▼" else "", color)
        cells = []
        for k in ("you", "claude"):
            p = r[k]
            if p.get("side"):
                pnl = p["side"] * (price - p["entry"]) * p["qty"]
                cells.append(paint(("LONG" if p["side"] > 0 else "SHORT").ljust(14), BOLD, color) + paint(money(pnl).rjust(13), sign_code(pnl), color))
            else:
                cells.append(paint("-".ljust(14), DIM, color) + " " * 13)
        line = f" {r['symbol']:<12}{pc}   {cells[0]}   {cells[1]}"
        if has_opt:
            o = r.get("opt") or {}
            if o:
                line += "   " + paint(f"{o['label']} ₹{o['entry']:.1f}→{o['prem']:.1f}".ljust(20), BOLD, color) + paint(money(o["pnl"]).rjust(13), sign_code(o["pnl"]), color)
            else:
                line += "   " + paint("-".ljust(20), DIM, color) + " " * 13
        L.append(line)
    L.append(" " + "─" * (width - 2))
    L.append(paint(" RECENT ORDERS", BOLD, color))
    room = max(3, height - len(L) - 2)
    shown = events[-room:]
    if not shown:
        L.append(paint(" waiting for the first signal…", DIM, color))
    for ev in shown:
        tag = ev.get("who", "")
        L.append(" " + paint(f"[{tag:<6}]", CYAN if tag == "CLAUDE" else MAGENTA if tag == "C-OPT" else YELLOW, color) + " " + format_event(ev, color))
    return "\n".join(L)


class Dashboard:
    """Redraws the whole screen each tick. Not a terminal? Prints order lines only."""

    def __init__(self, enabled: bool = True, color: bool | None = None, stream=None, max_events: int = 200, renderer=None) -> None:
        self.renderer = renderer or render
        self.stream = stream or sys.stdout
        isatty = bool(getattr(self.stream, "isatty", lambda: False)())
        self.enabled = enabled and isatty
        self.color = isatty if color is None else color
        self.events: deque[dict] = deque(maxlen=max_events)

    def event(self, ev: dict) -> None:
        self.events.append(ev)
        if not self.enabled:
            tag = f"[{ev['who']:<6}] " if ev.get("who") else ""
            print(tag + format_event(ev, self.color), file=self.stream, flush=True)

    def draw(self, snap: dict) -> None:
        if not self.enabled:
            return
        cols, rows = shutil.get_terminal_size((100, 32))
        frame = self.renderer(snap, list(self.events), color=self.color, width=cols, height=rows)
        self.stream.write("\033[H\033[2J" + frame + "\n")
        self.stream.flush()

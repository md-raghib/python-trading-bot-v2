"""Startup banner: big ASCII heading, a like/subscribe/share line and a short disclaimer.

Colours are used only when printing to a real terminal (and NO_COLOR is not set).
"""

from __future__ import annotations

import os
import shutil
import sys

CHANNEL = "youtube.com/@LearnDevOpswithRaghib00"

# 5-row block font, just the letters the title needs.
_GLYPHS = {
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "R": ["████ ", "█   █", "████ ", "█  █ ", "█   █"],
    "A": [" ███ ", "█   █", "█████", "█   █", "█   █"],
    "D": ["████ ", "█   █", "█   █", "█   █", "████ "],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "G": [" ████", "█    ", "█  ██", "█   █", " ███ "],
    "B": ["████ ", "█   █", "████ ", "█   █", "████ "],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
    " ": ["   ", "   ", "   ", "   ", "   "],
}


def art(text: str) -> list[str]:
    rows = ["", "", "", "", ""]
    for ch in text.upper():
        glyph = _GLYPHS.get(ch, _GLYPHS[" "])
        for i in range(5):
            rows[i] += glyph[i] + " "
    return [r.rstrip() for r in rows]


def _c(code: str, text: str, color: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if color else text


def render(color: bool = False, width: int = 80) -> str:
    lines: list[str] = [""]
    for row in art("TRADING BOT"):
        lines.append(_c("1;36", row.center(width), color))
    lines.append("")
    lines.append(_c("1;33", "RSI + EMA  ·  Paper Trading  ·  v2 (rebuilt with AI)".center(width), color))
    lines.append(_c("0;37", "MRM · Learn DevOps with Raghib".center(width), color))
    lines.append("")
    lines.append(_c("1;31", "👍 Like   🔔 Subscribe   📤 Share".center(width), color))
    lines.append(_c("1;32", f"▶ {CHANNEL}".center(width), color))
    lines.append("")
    lines.append(_c("0;33", "⚠  Educational only · paper trading, no real orders · not financial advice".center(width), color))
    lines.append("")
    return "\n".join(lines)


def print_banner(stream=None) -> None:
    stream = stream or sys.stdout
    color = bool(getattr(stream, "isatty", lambda: False)()) and "NO_COLOR" not in os.environ
    width = min(shutil.get_terminal_size((80, 24)).columns, 100)
    print(render(color=color, width=width), file=stream)

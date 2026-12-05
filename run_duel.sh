#!/usr/bin/env bash
# YOU (2021 rules) vs CLAUDE (stocks) vs CLAUDE (simulated options) on the same live prices, 3-minute candles, 10,000 shares. Paper money only; a demonstration, not advice.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then echo "Missing .venv: run the setup from the README first."; exit 1; fi
if [ -s state/duel_you.json ] || [ -s state/duel_claude.json ] || [ -s state/duel_claude_options.json ]; then echo "A duel is already saved in state/: move duel_*.json away to start a new one."; exit 1; fi
echo "Make the Terminal window FULL SCREEN (at least 130 columns wide; font 14-16), then START YOUR SCREEN RECORDING."
echo "Check: tput cols = $(tput cols) (needs 130+)"
for i in 5 4 3 2 1; do printf "starting in %s...\r" "$i"; sleep 1; done; echo
exec caffeinate -dimsu .venv/bin/python -W ignore -m bot duel

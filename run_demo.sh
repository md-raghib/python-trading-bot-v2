#!/usr/bin/env bash
# Starts the paper-trading bot for the video (full-screen dashboard). Paper money only, no real orders.
# Keeps the Mac awake while the bot runs (caffeinate). Stop with Ctrl-C (after 15:00 the bot has already squared off).
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then echo "Missing .venv: run the setup from the README first."; exit 1; fi
if [ -s state/paper_state.json ]; then echo "state/paper_state.json already exists: this would continue an old run."; echo "Move it away first (the backup of Friday is in footage/01/raw/C_paper/)."; exit 1; fi
echo "Make the Terminal window about 1600x900, font 16-18, then START YOUR SCREEN RECORDING."
for i in 5 4 3 2 1; do printf "starting in %s...\r" "$i"; sleep 1; done; echo
exec caffeinate -dimsu .venv/bin/python -W ignore -m bot paper

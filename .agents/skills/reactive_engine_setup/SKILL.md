---
name: reactive_engine_setup
description: "Standardize reactive engine run commands with tmux session startup, low-latency log streaming via tmux pipe-pane, and a companion tail command."
---

# Reactive Engine Setup

## Overview

Use this skill whenever preparing a `scripts/reactive_engine.py` run command.
The response must always include:
1. tmux session start command
2. commands to run inside tmux (env setup + fast log piping)
3. reactive engine command
4. tail command from another terminal

## Required Output Format

Always output these sections in this order.

1. Start tmux:
```bash
tmux new -s <session_name>
```

2. Inside tmux:
```bash
cd /root/weather-bot
mkdir -p logs
set -a && source .env && set +a
tmux pipe-pane -o "stdbuf -oL -eL cat >> /root/weather-bot/logs/<log_file>.log"

PYTHONUNBUFFERED=1 .venv/bin/python -u scripts/reactive_engine.py \
  <reactive-engine-args>
```

3. From another terminal:
```bash
tail -n 200 -F /root/weather-bot/logs/<log_file>.log
```

## Rules

- Use `tmux pipe-pane -o` (not `tee`) for low-latency log capture.
- Use absolute log path under `/root/weather-bot/logs/`.
- Keep `PYTHONUNBUFFERED=1` and `-u` on Python command.
- Include `mkdir -p logs` so directory exists.
- Preserve all user-specified reactive-engine flags exactly.
- If the user asks for market-buy behavior, include:
  - `--buy-mode market`
  - `--market-buy-amount-usd <amount>`
  - explicit order types (`--market-buy-order-type`, `--market-sell-order-type`) when requested.

## Naming Conventions

- Session name: `<station>-reactive-<mmdd>` or user-provided name.
- Log file: `<station>_reactive_<YYYY-MM-DD>.log`.


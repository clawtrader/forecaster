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

Default execution style is market mode (not limit mode), unless the user explicitly asks otherwise.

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
- Always provide a market command profile by default:
  - `--buy-mode market`
  - `--rebalance-mode buy_first`
  - `--market-buy-amount-usd <amount>` (default to `10` if user did not specify an amount)
  - `--market-buy-order-type FAK`
  - `--market-sell-order-type FAK`
  - `--trigger-sources new_high,observation`
  - `--forecast-refresh-seconds 0`
  - `--min-edge -1`
- Keep `--held-bucket` and `--held-size` aligned to the user's current manually held position.
- Use `--logic wu` unless the user explicitly requests `nws`.
- Only switch to non-market/limit mode if the user explicitly requests it.

## Naming Conventions

- Session name: `<station>-reactive-<mmdd>` or user-provided name.
- Log file: `<station>_reactive_<YYYY-MM-DD>.log`.

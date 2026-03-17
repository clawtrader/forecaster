# OpenClaw Weather Automation

This runbook explains how to use OpenClaw to operate the weather trading stack in this repo.

## Current State

What this repo already supports:

- Wethr forecast analysis for bucket selection via `scripts/wethr_entry_bucket.py`
- Wethr push monitoring via `scripts/wethr_stream_monitor.py`
- One-market reactive trading via `scripts/reactive_engine.py`
- Polymarket weather market metadata discovery via the local `polymarket` CLI

What it does not fully support yet:

- automatic discovery of all active weather markets and automatic launch of one engine per market
- a weather-specific profit-taking monitor that posts exit orders and closes when a target profit is reached
- portfolio-level orchestration across multiple simultaneous weather positions

## How OpenClaw Fits

Use OpenClaw for orchestration, not for market microstructure itself.

- `openclaw cron add` is the right tool for recurring jobs that must survive restarts
- OpenClaw heartbeat is acceptable for a main-session reminder loop, but cron is better for unattended trading operations
- the OpenClaw Gateway must stay running continuously, cron must be enabled, and `OPENCLAW_SKIP_CRON` must not be set

In this repo, the clean split is:

1. OpenClaw cron job discovers markets and decides whether a trade is justified.
2. Polymarket CLI resolves `condition_id` and bucket token IDs.
3. The Python engine runs the live monitoring and execution loop.

## Weather Data Source

For Weather Underground aligned markets, do not scrape the WU site directly as the primary live input.

Use Wethr with `logic=wu` instead:

- `observations.php?mode=wethr_high&logic=wu` for current high alignment
- `forecasts.php` for forecast distribution inputs
- Wethr SSE push stream for realtime `new_high` and `observation` events

The repo already encodes this policy in `src/weather_bot/wethr/resolution_policy.py`.

## Required Inputs Per Market

Before `scripts/reactive_engine.py` can run, you need:

- station code, for example `KLGA` or `EGLC`
- Polymarket `condition_id`
- bucket-to-YES-token mapping, passed as repeated `--bucket-token <bucket>:<token_id>`
- Wethr API key
- Polymarket private key and optional CLOB API credentials

Resolve market metadata with the local CLI:

```bash
polymarket markets search "highest temperature" --limit 10 -o json
polymarket markets get <slug-or-id> -o json
polymarket clob market <condition_id> -o json
```

Map each weather bucket to the YES token:

- `81-82` -> bucket `81`
- `17-18` -> bucket `17`

## Recommended OpenClaw Design

Use two jobs, not one.

### 1. Scout Job

Run every 10 to 15 minutes.

Responsibilities:

- search current Polymarket weather markets with the `polymarket` CLI
- select candidate stations and markets
- use Wethr forecasts plus Wethr `logic=wu` high floor to estimate edge
- only proceed when the edge is comfortably above fees, spread, and slippage
- emit a concrete launch command for `scripts/reactive_engine.py`

This job should usually be an isolated OpenClaw session.

Example:

```bash
openclaw cron add \
  --name "Weather Scout" \
  --cron "*/15 * * * *" \
  --tz "UTC" \
  --session isolated \
  --announce \
  --message "In /root/weather-bot, use the wethr-api and polymarket-cli skills. Search active Polymarket weather markets, resolve condition IDs and YES bucket tokens with the polymarket CLI, analyze Wethr forecast and current-high data with WU alignment, and only recommend a trade when expected edge exceeds fees, spread, and slippage. Return the exact scripts/reactive_engine.py launch command for the best candidate or say no trade." 
```

### 2. Live Monitor Job

Run one process per open market position.

Responsibilities:

- connect to Wethr push stream
- connect to Polymarket market WS
- connect to Polymarket user WS
- rotate buckets when a `new_high` invalidates the held bucket
- keep account state updated from user fills

Launch pattern:

```bash
set -a && source .env && set +a
.venv/bin/python scripts/reactive_engine.py \
  --condition-id 0xYOUR_CONDITION_ID \
  --station KLGA \
  --bucket-token 81:YES_TOKEN_FOR_81 \
  --bucket-token 82:YES_TOKEN_FOR_82 \
  --held-bucket 81 \
  --held-size 10 \
  --order-size 10 \
  --min-edge 0.03 \
  --models HRRR,LAV-MOS,ICON \
  --allow-selling \
  --log-market-events \
  --log-user-events \
  --log-push-events
```

## Important Limitation

`scripts/reactive_engine.py` is a rebalance engine, not a full profit-taking portfolio manager.

Today it can:

- buy a target bucket when model edge is above threshold
- sell an invalidated bucket during rebalance
- monitor market and user websocket streams while running

Today it does not:

- place resting take-profit exits for weather positions
- continuously reprice take-profit orders
- close a weather position solely because profit target was reached

That means OpenClaw can automate discovery and launch today, but "sell when sees profit" still needs implementation in the weather engine.

## Best Next Implementation

Port the exit-management pattern already present in `src/weather_bot/trading/polymarket_fast_loop.py` into `src/weather_bot/trading/reactive_engine.py`.

Specifically add:

- `take_profit_limit_sell`
- `take_profit_price_delta`
- `take_profit_price_step`
- optional aggressive repricing mode
- open-order verification and repricing on each market WS update
- forced exit before resolution or on thesis reversal

That would give the weather engine the missing close logic needed for true autonomous operation.

## Why WU Should Flow Through Wethr

For this repo, Wethr is the stable integration point and already matches the market logic:

- Wethr provides WU-aligned highs through `logic=wu`
- Wethr push events already drive the existing engine
- station resolution policy is already encoded locally

If you add a direct WU scraper, use it only as a secondary verifier or audit source. Do not make it the primary trading trigger path unless you want to own a second fragile ingestion system.

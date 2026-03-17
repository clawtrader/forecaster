---
name: coingecko-cli
description: Use the CoinGecko CLI for CoinGecko auth, price queries, search, command discovery, and rate-limit-aware BTC/ETH/SOL signal confirmation. Use this when tasks involve `cg`, CoinGecko Demo vs paid capabilities, or integrating CoinGecko data into Polymarket fast-market workflows without exceeding free-plan limits.
---

# CoinGecko CLI

## Overview

Use this skill when you need CoinGecko data through the `cg` CLI, especially for:
- configuring CoinGecko auth and tier
- checking whether a command is available on Demo/free vs paid plans
- fetching batched BTC/ETH/SOL prices for automation
- using CoinGecko as a slower confirmation feed for the Polymarket fast-loop bot

This repo vendors the upstream source at:
- `third_party/coingecko-cli`

Read only the references you need:
- `references/demo-plan.md` for plan limits, command availability, and safe polling budgets
- `references/fastloop-usage.md` for BTC/ETH/SOL command patterns and Polymarket integration guidance

## Workflow

1. Check whether `cg` is already installed:
```bash
cg version
```

2. If `cg` is not installed, use the vendored repo as the source of truth and install from an upstream release, Homebrew, or Go if the environment supports it.
Do not assume Go is installed in this workspace.

3. Configure auth:
```bash
CG_API_KEY=YOUR_KEY CG_API_TIER=demo cg auth
cg status
```

4. For automation, prefer batched JSON output:
```bash
cg price --ids bitcoin,ethereum,solana -o json
```

5. Before designing a polling loop, read `references/demo-plan.md`.
On Demo/free, the monthly quota matters more than the per-minute limit.

## Demo Plan Rules

On CoinGecko Demo/free:
- Prefer `cg price` for BTC/ETH/SOL confirmation
- Batch all three assets into one request
- Avoid `cg markets` in tight loops because it may paginate into multiple API calls
- Do not use `cg watch`; the CLI marks it paid-only
- Do not rely on `cg history --interval 5m`; the CLI README marks 5m history as Enterprise-only

For continuous operation on free tier:
- `1` batched `cg price` call every `5` minutes is about `8,640` calls per 30 days
- `1` batched `cg price` call every `1` minute is about `43,200` calls per 30 days

That means:
- CoinGecko Demo can support one batched BTC/ETH/SOL confirmation call every 5 minutes, 24/7
- CoinGecko Demo cannot support a 1-minute continuous confirmation loop for the whole month

## Fast-Loop Guidance

For this repo's Polymarket fast-market bot:
- Keep Binance as the primary high-frequency momentum feed
- Use CoinGecko CLI as a lower-frequency confirmation or sanity-check feed
- Prefer one batched CoinGecko request for `bitcoin,ethereum,solana`
- Compare the current `cg price` snapshot with the last stored snapshot from 5m or 15m ago
- If Binance and CoinGecko disagree on direction, reduce confidence or skip weak setups

Good use cases:
- confirm BTC/ETH/SOL direction every 5 minutes
- sanity-check a large Binance move before placing a live Polymarket trade
- refresh a slower "regime" signal while the fast loop handles per-minute execution

Bad use cases on Demo/free:
- trying to replace Binance with CoinGecko for every-minute momentum
- using `cg watch` for live streaming
- using 5-minute historical candles

## Command Patterns

Resolve IDs:
```bash
cg search bitcoin
cg search ethereum
cg search solana
```

Fetch current batched prices:
```bash
cg price --ids bitcoin,ethereum,solana -o json
```

Fetch slower historical context:
```bash
cg history bitcoin --days 1 --interval hourly -o json
cg history ethereum --days 7 --interval hourly -o json
cg history solana --days 30 --interval daily -o json
```

Inspect command metadata for agent automation:
```bash
cg commands -o json
```

Show the exact request without sending it:
```bash
cg price --ids bitcoin,ethereum,solana --dry-run
```

## Notes

- CoinGecko IDs for the fast-loop assets are:
  - `bitcoin`
  - `ethereum`
  - `solana`
- `cg auth` stores config under the user's config directory; see `third_party/coingecko-cli/internal/config/config.go` if you need the exact path logic
- Prefer env-based auth for automation to avoid exposing secrets in shell history

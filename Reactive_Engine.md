# Reactive Engine

This document describes the current behavior of the reactive trading engine in `src/weather_bot/trading/reactive_engine.py`.

## Purpose

The reactive engine manages one Polymarket weather market in event-driven mode:

- listens to Wethr push events for a station
- listens to Polymarket market WS for top-of-book updates
- listens to Polymarket user WS for fill updates
- rotates position when a pushed `new_high` invalidates the currently held bucket

## High-Level Loop

1. Startup:
- loads forecast recommendation from Wethr forecasts API
- stores forecast-derived bucket probabilities
- starts Wethr listener thread
- starts Polymarket market/user WS consumers

2. Runtime:
- processes queued events (`MarketBookEvent`, `UserFillEvent`, `WeatherHighEvent`)
- refreshes forecast periodically (`forecast_refresh_seconds`)
- runs rebalance logic only on weather events that pass trigger rules

## What Triggers Trading

Trading reacts only to weather events where:

- `event.source == "new_high"`

All other weather event sources (for example `observation`, `startup_snapshot`) are logged and ignored for rebalance.

## Where Model Probabilities Are Stored

Model probabilities are kept in memory on the engine instance:

- field: `self._bucket_probabilities`
- type: `tuple[(bucket: int, probability: float), ...]`

They are loaded from forecast recommendation:

- startup initialize
- periodic refresh

On `new_high`, probabilities are filtered by current-high floor (`apply_current_high_floor`) to remove impossible lower buckets and renormalize.

There is no persistence layer for probabilities today (no DB/file write). State lives only in the running process.

## How Target Bucket Is Chosen

Current approach:

1. Compute floor bucket from `current_high` and inferred bucket step.
2. Use current `self._bucket_probabilities`.
3. Select the first bucket at or above floor.

The engine expects `--bucket-token` mappings to represent the YES outcome tokens for buckets you want to trade.

## Buy/Sell Execution Behavior (Current)

### Sell (exit invalidated bucket)

When held bucket is invalidated:

1. cancel open orders for this market (`cancel_market_orders`)
2. place market sell (`place_market_sell`) for held token and held size

Current implementation uses a market order path with `FOK` semantics via `py-clob-client`.

- `FOK` (Fill-Or-Kill): full immediate fill required; otherwise canceled.

If sell fails:

- engine logs `rebalance_sell_error`
- engine skips the buy step for that cycle (`rebalance_skip reason=exit_failed`)

### Buy (enter next bucket)

After successful sell (or no held position), the engine:

1. gets target bucket probability from `self._bucket_probabilities`
2. gets top-of-book ask for target token (WS cache first, REST fallback)
3. computes edge:

`edge = model_probability(target_bucket) - best_ask`

4. compares to threshold:

`edge >= min_edge` is required to buy.

5. chooses buy size in shares:

- if `buy_size_sequence` is set, use sequential sizes per successful rotation:
  - first rotation uses first value
  - second and later rotations use the second value (or last value if more were provided)
- otherwise fallback to `order_size`

6. places buy order based on `buy_mode`:

- `buy_mode=limit`:
  - price: current best ask (clamped)
  - size: selected shares
  - order type path: limit `GTC` via `place_limit_buy`
- `buy_mode=market`:
  - computes notional: `amount_usdc = selected_shares * best_ask`
  - order path: market buy via `place_market_buy`
  - order type controlled by `market_buy_order_type` (`FOK` or `FAK`)

If edge is below threshold or ask is missing, no buy is placed.

### Sell order type

Market sell order type is configurable with `market_sell_order_type` (`FOK` or `FAK`).

- `FOK`: full immediate fill or fail.
- `FAK`: immediate partial fill allowed; remainder canceled.

## Position State

Engine tracks in-memory position hints:

- `self._held_bucket`
- `self._held_size`

User WS fill events update this state (`BUY` increases/sets, `SELL` decreases/clears).

At startup you pass initial position via:

- `--held-bucket`
- `--held-size`

These should match actual account holdings to avoid sell-size errors.

You can control entry rotation sizing via:

- `--buy-size-seq` (for example `10,15`)
- `--buy-mode` (`limit` or `market`)
- `--market-buy-order-type` (`FOK` or `FAK`)
- `--market-sell-order-type` (`FOK` or `FAK`)

## WS / Push Observability

Optional runtime flags:

- `--log-market-events`: log parsed market WS book updates
- `--log-user-events`: log user WS fill updates
- `--log-push-events`: log raw Wethr push events (`observation`, `new_high`, etc.)

Note:

- All push events can be logged.
- Rebalance action is restricted to `new_high` only.

## Known Execution Characteristics

- Reactive speed depends on network + WS latency + order book depth.
- Sell uses immediate-or-cancel style semantics (through FOK market path), which can fail in thin books.
- Buy is limit-at-ask with edge gate; fills are not guaranteed if book moves.
- If sell succeeds but buy is skipped/fails, engine can remain flat until next qualifying cycle/event.

# Strategy: Using Wethr Push + Forecast APIs for Polymarket Weather Trading

## 1. Objective and Scope
This document is a quantitative framework for trading Polymarket daily temperature bucket markets using Wethr API v2.

Use case:
- Markets resolve to the bucket containing the daily high temperature for a specific station.
- Resolution source is Wunderground daily history, measured to whole degrees (F for US markets, C for international markets).
- We should align live decisioning with Wethr `logic=wu` because WU-style METAR logic best matches those market rules.

This is a systematic process, not a guarantee of profit.

## 2. Core Principle
Trade only when your modeled bucket probability is meaningfully above market-implied probability after costs.

Signal edge per bucket:
- `edge_i = p_model_i - p_market_i`

Entry condition (example):
- Enter only when `edge_i >= 0.06` to `0.10` (6-10 points), depending on liquidity/slippage.
- Skip markets with wide spreads, shallow depth, stale data, or high model disagreement.

## 3. Data Inputs and Why They Matter
Use Wethr endpoints with clear roles.

- Push stream (`/api/v2/stream`):
  - Real-time `observation`, `new_high`, `new_low`, `dsm`, `cli`, `heartbeat`, `connected`.
  - Drives reactive repricing and immediate post-high position changes.

- Observations API (`observations.php?mode=wethr_high&logic=wu`):
  - Startup baseline for each station/day.
  - Gives current tracked high and time of high.

- Forecasts API (`forecasts.php`):
  - Main source for first-entry bucket selection.
  - Build distribution of remaining-day max temperature.

- NWS forecasts API (`nws_forecasts.php`):
  - Optional drift/consistency signal to up/down-weight confidence.

## 4. When to Start Trading
Use local station time windows, because WU logic and market resolution are day-specific by station context.

Recommended timeline per station:
- `T-24h to T-12h` (previous local day):
  - Data prep only. Build distributions and rank candidate markets.
  - No or very small exploratory entries.

- `T-12h to T-6h`:
  - Start if edge is already strong and order book is tradable.
  - Position size small-to-medium.

- `T-6h to T+2h around expected daily peak` (main window):
  - Main deployment window.
  - Highest value from push + short-range forecast updates.

- Late day after strong official locking signals (`dsm/cli` or high confidence near close):
  - Focus on closing/hedging and selective adds only.

Practical start rule:
- Start active trading when both are true:
  - You have startup baseline high from `wethr_high`.
  - You have a calibrated remaining-day distribution from `forecasts.php` with acceptable uncertainty.

## 5. US vs International: Same Logic, Different Units and Timezones
- US: Fahrenheit buckets.
- International: Celsius buckets.
- Use station-local day tracking and station-local time windows.
- Normalize all internal computations but always map back to native bucket units before order placement.

Do not delay international trading solely because it is international.
Use the same gating logic:
- Data quality passes.
- Forecast distribution ready.
- Market microstructure acceptable.

## 6. Should You Enter Immediately at Market Open?
Usually no.

Default behavior:
- Wait until minimum information threshold is met.

Minimum information threshold:
- Current day baseline high (`logic=wu`) fetched.
- Forecast blend available with at least 2-3 usable models.
- Model disagreement (`sigma`) below threshold, or edge high enough to compensate.
- Book spread/depth pass constraints.

Exception:
- If pre-open forecasts imply a clear structural mispricing (large edge and low uncertainty), take a smaller starter position.

## 7. First Entry Bucket: Which One?
Do not hard-code a city-specific first bucket.

First bucket rule:
- Select bucket with maximum expected value, not maximum raw probability.
- Usually this is either:
  - Modal bucket from your distribution, or
  - Adjacent underpriced bucket if modal is crowded/overpriced.

Practical first-entry pattern:
- Primary: best-EV bucket.
- Secondary hedge/add: one adjacent bucket when model spread is non-trivial.

Example sizing split:
- 70% primary bucket, 30% adjacent bucket.
- Tighten to 90/10 when uncertainty is low.

## 8. Capital Optimization Framework
Use portfolio-level constraints and event-driven resizing.

Risk budget:
- Per-market cap: 2-5% of bankroll initial risk.
- Daily total exposure cap across all cities: 20-35%.
- Reserve reaction capital: 25-40% of daily budget to react to `new_high` events.

Sizing method:
- Fractional Kelly on edge with hard caps.
- Cap by liquidity so expected slippage stays within edge budget.

Execution:
- Precompute target position sizes per bucket.
- Maintain resting orders only where edge remains positive.
- Use aggressive/IOC updates only on high-impact events.

## 9. What To Do When `new_high` Arrives
This is the highest-value event for intraday repricing.

Immediate state update:
- Let new observed high be `H_new`.
- Set probability of all buckets strictly below `H_new` to zero.
- Recompute remaining distribution for residual hours (forecast + persistence + diurnal constraints).

Position actions in order:
1. Cancel stale buy orders in invalidated/low-edge buckets.
2. Reduce/exit YES positions in buckets now impossible or strongly dominated.
3. Increase target in current live bucket and next-up bucket if upside tail remains.
4. Re-quote with tighter reaction latency thresholds.

Speed tactics:
- Pre-build order templates keyed by station and integer temperature increments.
- Keep a single-threaded position reconciler to avoid race conditions.
- Maintain separate reaction queue for `new_high` events with top priority.

## 10. Handling Existing Positions vs Opening New Ones
Treat each event as a fresh optimization under inventory constraints.

For each bucket:
- `target_qty_i = f(posterior_i, price_i, risk_cap, liquidity)`
- `delta_i = target_qty_i - current_qty_i`
- Trade only if `|delta_i|` exceeds minimum size and expected edge after fees is positive.

This prevents overtrading and churn.

## 11. What Information Is Mandatory Before Trading?
Mandatory:
- Station metadata (correct code, timezone, units).
- Current `wethr_high` baseline using `logic=wu`.
- Forecast-based remaining-day distribution.
- Market prices/depth/spread.
- Push data quality checks:
  - Ignore or down-weight suspect/anomalous observations.

Optional but useful:
- NWS forecast version drift.
- Historical model error per station/month/hour.
- Intraday realized volatility of market price.

## 12. How Forecast API Helps With First Entry Bucket
Yes, `forecasts.php` is the primary way to detect your first entry bucket.

Recommended process:
1. Pull day-0 forecasts for each station and model.
2. Convert forecast rows to station-local timeline.
3. For each model, compute remaining-day max temperature.
4. Convert model maxima into a distribution (historical residual kernel or Gaussian with calibrated sigma).
5. Blend model distributions with dynamic weights based on recent station MAE.
6. Map resulting distribution to market bucket probabilities.
7. Compare against current market prices for EV ranking.
8. Open first position only if edge threshold and liquidity checks pass.

Practical blend starting set:
- Core: `NBM`, `HRRR`, `RAP`
- Backup: `NAM4KM`, `GFS-MOS`

## 13. Example Daily Runbook
- 00:00 local:
  - Pull startup highs (`wethr_high`, `logic=wu`) for all stations.
  - Start push monitor.

- Every 15-30 min:
  - Refresh forecasts for remaining day.
  - Recompute bucket probabilities and target inventory.

- On every `new_high`:
  - Immediate posterior update and rapid rebalance.

- On `dsm`/`cli`:
  - Tighten uncertainty and reduce tail exposure.

- Near market close/finalization:
  - Stop opening marginal new risk.
  - Focus on convergence trades with strong certainty.

## 14. Implementation Notes for This Repo
Current repo components already support this flow:
- Push monitor with startup baseline highs:
  - `scripts/wethr_stream_monitor.py`
- Realtime high tracking and startup snapshot helpers:
  - `src/weather_bot/wethr/high_notifications.py`
- Station code/unit/timezone reference:
  - `src/weather_bot/wethr/stations.py`
  - `docs/polymarket_station_reference.yaml`

## 15. Key Failure Modes to Defend Against
- Trading on wrong station code or wrong unit.
- Ignoring spread/slippage so theoretical edge is not realizable.
- Not reserving reaction capital for `new_high` events.
- Overreacting to noisy observations without quality checks.
- Reconnect/replay issues causing missed events or duplicated actions.

## 16. Bottom Line
- Do not choose the first bucket blindly.
- Choose first entry from forecast-derived EV after startup baseline is known.
- Keep reserve capital for event-driven repricing.
- On each `new_high`, immediately invalidate impossible buckets and rebalance to updated posterior.
- Forecast API is essential for first entry; push API is essential for intraday edge capture.

## References
- Wethr API v2 docs (in-repo): `.agents/skills/wethr-api/references/wethr-api-docs.md`
- Wethr modeling playbook (in-repo): `.agents/skills/wethr-api/references/modeling-playbook.md`
- Example resolution-source pattern from user-provided market text:
  - Wunderground daily station history (e.g. `.../history/daily/.../<STATION_CODE>`)

# Wethr Modeling Playbook

## Goal
Use Wethr as the primary signal source for day-0 temperature bucket probabilities and reactive closes.

## Endpoint Usage
- `observations.php`:
  - `mode=latest` for current state snapshots.
  - `mode=wethr_high` with explicit `logic=wu` (Polymarket-style) for high tracking.
  - `mode=history` for retrospective calibration and anomaly checks.
- `forecasts.php`:
  - Build forward hourly curve by station.
  - Use one or more `model` values.
- `nws_forecasts.php`:
  - Track forecast-version drift; use as secondary confidence signal.
- Push API:
  - Subscribe to `observation`, `new_high`, `new_low`, `dsm`, `cli`.

## Suggested Day-0 Blend
Use weighted model blend for US stations:
- Core: `NBM`, `HRRR`, `RAP`
- Backup: `NAM4KM`, `GFS-MOS`

Weighting baseline:
- Start equal on first run.
- Update hourly by recent station MAE:
  - `weight_i = exp(-mae_i / tau)`
  - Normalize to sum to 1.
- Add freshness multiplier if model run-time is stale.

## Bucket Probability Mapping
1. Convert each model forecast to remaining-day max temperature estimate.
2. Build per-model distribution (Gaussian or empirical residual kernel).
3. Blend distributions using model weights.
4. Convert to market bucket probabilities.
5. Keep metadata:
   - `model_count`
   - `provider_disagreement`
   - `sigma`
   - `confidence`

## Repricing / Close Triggers
Trigger immediate re-evaluation on:
- Push `new_high` / `new_low`
- Push `observation` temperature jump
- `wethr_high` change under selected `logic`
- Forecast version update with large delta

## Close Decision Logging
Log at minimum:
- `close_eval`: token/city/day/bucket, entry, bid, model_prob, reason candidates
- `close_trigger`: selected trigger (`convergence`, `spike`, `drift`, `new_high`, `max_hold`)
- `close_post`: price/size/terminal state
- `close_skip`: why not closed (stale/no bid/liquidity/min size/open sell exists)

## Guardrails
- Clamp sell size to authoritative position size from exchange positions API.
- Treat temporary balance/allowance conflicts as non-fatal risk blocks.
- Use tight reconcile interval for live exits.

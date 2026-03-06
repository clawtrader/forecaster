---
name: wethr-api
description: Integrate Wethr.net API v2 for weather trading and analytics workflows. Use when implementing or debugging Wethr observations, forecasts, NWS forecasts, precipitation, and push stream ingestion; selecting model blends for day-0 temperature buckets; mapping station code/timezone/units; or building reactive repricing and close logic driven by Wethr events.
---

# Wethr API

## Overview

Use this skill to implement Wethr as a primary weather data provider with reproducible API call patterns, field mapping, and model-to-bucket probability guidance for Polymarket-style daily temperature markets.

## Workflow

1. Pick endpoint by task:
- Intraday state and resolution alignment: `observations.php` (especially `mode=wethr_high`, explicit `logic=wu|nws`)
- Forecast distribution inputs: `forecasts.php`
- NWS versioned forecast tracking: `nws_forecasts.php`
- Realtime triggers: push stream SSE endpoint
2. Load API details from `references/wethr-api-docs.md`.
3. Use `scripts/wethr_probe.py` to validate auth, parameters, response shape, and field freshness for your stations.
4. Build model probabilities:
- Convert forecast rows into hourly points by station local day.
- Compute per-model day high from remaining hours.
- Blend models using configurable weights and recent error scoring.
- Map resulting distribution to market buckets.
5. Use observations/push events for reactive close/reprice:
- Trigger immediate re-evaluation on `new_high`, `new_low`, and `observation`.
- Log close decisions with trigger reason and before/after probabilities.

## Commands

Probe observations (latest):
```bash
python scripts/wethr_probe.py observations \
  --api-key "$WETHR_API_KEY" \
  --station KLGA \
  --mode latest
```

Probe day-0 forecasts:
```bash
python scripts/wethr_probe.py forecasts \
  --api-key "$WETHR_API_KEY" \
  --station KLGA \
  --start "2026-02-25T00:00:00Z" \
  --end "2026-02-26T00:00:00Z" \
  --model NBM
```

Probe NWS forecasts:
```bash
python scripts/wethr_probe.py nws \
  --api-key "$WETHR_API_KEY" \
  --station KSEA
```

## References

- `references/wethr-api-docs.md`: full Wethr API docs content.
- `references/modeling-playbook.md`: practical blend/close strategy guidance for trading workflows.

## Notes

- Always pass explicit `logic` for `wethr_high`/`wethr_low` use cases.
- Respect station unit conventions (US station temps in F, supported international stations in C).
- Prefer day-0 `future_only` slicing when building live trading probabilities.

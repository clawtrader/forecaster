# NZWN Report

Source: `https://wethr.net/accuracy` accessed via Chrome DevTools on 2026-03-15.
Station: `NZWN — Wellington, New Zealand`
Dashboard note at capture time: `Data computed: 3/15/2026, 2:34:05 AM | Station: NZWN (Wellington) | 7 models tracked`

## Executive Summary

NZWN has a clear split between short-window and longer-window leadership. `GEM-GDPS` led the `7D` and `14D` views, but `UKMO` was best on the more stable `30D` and `90D` windows. For calibration, that makes `UKMO` the best anchor for Wellington, with `GEM-GDPS` as the main short-term confirmation model.

The more important signal is bias: Wellington is running materially too warm across most models. The ensemble bias worsens from `+1.6°F` on `7D` to `+3.0°F` on `90D`. `UKMO` is the exception and is much closer to neutral than the rest of the field. `ICON`, `ECMWF-IFS`, `JMA`, and especially `GEFS` are currently too warm for NZWN and should be discounted or heavily bias-corrected before mapping into Polymarket buckets.

## Top Five Models By Window

### 7D

Ensemble summary: `MAE 2.4°F`, `Bias +1.6°F`, `RMSE 2.7°F`, `n=6`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | GEM-GDPS | 1.6°F | -0.7°F | 2.3°F | 4 |
| 2 | UKMO | 1.8°F | -1.1°F | 2.2°F | 4 |
| 3 | ECMWF-IFS | 2.5°F | +1.3°F | 2.9°F | 4 |
| 4 | JMA | 2.9°F | +2.9°F | 3.1°F | 4 |
| 5 | ARPEGE | 3.0°F | +1.0°F | 3.4°F | 4 |

### 14D

Ensemble summary: `MAE 2.4°F`, `Bias +2.1°F`, `RMSE 2.8°F`, `n=13`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | GEM-GDPS | 1.6°F | +0.7°F | 2.1°F | 10 |
| 2 | UKMO | 1.6°F | +0.1°F | 1.9°F | 10 |
| 3 | ARPEGE | 2.5°F | +1.5°F | 3.0°F | 10 |
| 4 | ECMWF-IFS | 2.6°F | +2.1°F | 3.0°F | 10 |
| 5 | JMA | 2.9°F | +2.9°F | 3.3°F | 10 |

### 30D

Ensemble summary: `MAE 3.0°F`, `Bias +2.8°F`, `RMSE 3.5°F`, `n=29`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | UKMO | 1.7°F | +0.5°F | 2.0°F | 23 |
| 2 | GEM-GDPS | 2.3°F | +1.6°F | 2.7°F | 23 |
| 3 | ARPEGE | 2.9°F | +2.2°F | 3.3°F | 23 |
| 4 | ICON | 3.0°F | +2.7°F | 3.8°F | 23 |
| 5 | ECMWF-IFS | 3.2°F | +2.9°F | 3.8°F | 23 |

### 90D

Ensemble summary: `MAE 3.3°F`, `Bias +3.0°F`, `RMSE 3.6°F`, `n=53`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | UKMO | 1.4°F | +0.4°F | 1.9°F | 43 |
| 2 | GEM-GDPS | 2.4°F | +1.5°F | 2.8°F | 43 |
| 3 | ARPEGE | 2.9°F | +2.3°F | 3.3°F | 43 |
| 4 | ICON | 3.4°F | +3.2°F | 4.0°F | 43 |
| 5 | ECMWF-IFS | 3.5°F | +3.2°F | 4.0°F | 43 |

## Cross-Window Findings

1. `UKMO` is the best core model for NZWN. It ranked second on `7D`, tied second on `14D`, then took first on both `30D` and `90D`.
2. `GEM-GDPS` is the best short-term model but not the best long-term anchor. It led `7D` and `14D`, then settled into second on `30D` and `90D`.
3. `ARPEGE` is the most stable third-tier model. It never wins, but it stays consistently ahead of the warmer global models.
4. `ICON` is weak for Wellington despite its strength at LFPG. Its `30D` and `90D` bias near `+3°F` is too large to trust raw.
5. `ECMWF-IFS` is also too warm for NZWN. It remains top-five only because `JMA` and `GEFS` are even worse.
6. `GEFS` is unusable as a primary model for Wellington right now. Its warm bias ranges from `+4.6°F` to `+6.0°F`.
7. `JMA` is also consistently too warm and should not be part of a high-confidence blend.

## Calibration Guidance For Polymarket

1. Use `UKMO` as the base weight for NZWN because it has the strongest medium- and long-window record.
2. Keep `GEM-GDPS` as the main short-horizon confirmation model.
3. Use `ARPEGE` as a stabilizing third input.
4. Downweight `ICON` and `ECMWF-IFS` heavily unless the live observation path is already validating a warmer scenario.
5. Exclude `GEFS` and `JMA` from the main pricing blend for now.

Suggested starting blend for NZWN day-high pricing:

| Model | Suggested Weight |
| --- | --- |
| UKMO | 0.40 |
| GEM-GDPS | 0.30 |
| ARPEGE | 0.15 |
| ECMWF-IFS | 0.10 |
| ICON | 0.05 |

Suggested initial bias offsets before bucket mapping:

| Model | Bias Offset To Apply |
| --- | --- |
| UKMO | -0.3°F to -0.6°F |
| GEM-GDPS | -1.2°F to -1.6°F |
| ARPEGE | -1.8°F to -2.3°F |
| ECMWF-IFS | -2.6°F to -3.2°F |
| ICON | -2.8°F to -3.2°F |

## Practical Read For Trading

- If `UKMO` and `GEM-GDPS` are aligned, that should be the highest-confidence NZWN signal.
- If `ICON`, `ECMWF-IFS`, `JMA`, or `GEFS` are the only warm models pushing the next higher bucket, that move should usually be faded.
- The `90D` panel is materially more informative for NZWN than it was for LFPG because it shows a larger resolved sample (`53` ensemble days, `43` per-model days).
- The short-window leaderboards use small samples, so they should tilt weights rather than replace the longer-window ranking.

## Next Step

Use the same report format for the next station so the cross-station comparison stays consistent and the eventual Polymarket model-weight matrix can be built from like-for-like inputs.

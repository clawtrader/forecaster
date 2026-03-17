# LFPG Report

Source: `https://wethr.net/accuracy` accessed via Chrome DevTools on 2026-03-15.
Station: `LFPG — Paris, France`
Dashboard note at capture time: `Data computed: 3/15/2026, 2:34:07 AM | Station: LFPG (Paris) | 7 models tracked`

## Executive Summary

LFPG currently shows a tight leaderboard with `ICON` as the most reliable model across every visible window (`7D`, `14D`, `30D`, `90D`). `ARPEGE` and `UKMO` are the main secondary models. All top models show a positive bias, which means they have recently been forecasting Paris too warm on the Wethr dashboard. For Polymarket calibration, the immediate adjustment is to preserve `ICON` as the anchor model while bias-correcting all shortlisted models downward.

The long-window data has an important limitation: the `30D` and `90D` views were identical at capture time, and both reported only `27` resolved days. That implies the current `90D` panel is effectively backed by about `27` days of LFPG history, not a full 90-day sample.

## Top Five Models By Window

### 7D

Ensemble summary: `MAE 1.8°F`, `Bias +1.8°F`, `RMSE 1.9°F`, `n=6`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 1.1°F | +1.1°F | 1.2°F | 6 |
| 2 | ARPEGE | 1.1°F | +1.1°F | 1.4°F | 6 |
| 3 | GEFS | 1.6°F | +1.6°F | 1.9°F | 6 |
| 4 | UKMO | 2.0°F | +2.0°F | 2.2°F | 6 |
| 5 | ECMWF-IFS | 2.0°F | +2.0°F | 2.2°F | 6 |

### 14D

Ensemble summary: `MAE 1.2°F`, `Bias +1.2°F`, `RMSE 1.5°F`, `n=13`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 0.8°F | +0.7°F | 0.9°F | 13 |
| 2 | ARPEGE | 1.1°F | +0.2°F | 1.5°F | 13 |
| 3 | UKMO | 1.2°F | +0.9°F | 1.6°F | 13 |
| 4 | GEFS | 1.6°F | +0.8°F | 1.9°F | 13 |
| 5 | ECMWF-IFS | 1.6°F | +1.4°F | 1.9°F | 13 |

### 30D

Ensemble summary: `MAE 1.6°F`, `Bias +1.4°F`, `RMSE 2.0°F`, `n=27`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 1.1°F | +0.8°F | 1.4°F | 27 |
| 2 | UKMO | 1.4°F | +0.9°F | 1.7°F | 27 |
| 3 | ARPEGE | 1.4°F | +0.7°F | 1.8°F | 27 |
| 4 | ECMWF-IFS | 1.9°F | +1.6°F | 2.2°F | 27 |
| 5 | GEFS | 2.1°F | +1.4°F | 2.5°F | 27 |

### 90D

Ensemble summary: `MAE 1.6°F`, `Bias +1.4°F`, `RMSE 2.0°F`, `n=27`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 1.1°F | +0.8°F | 1.4°F | 27 |
| 2 | UKMO | 1.4°F | +0.9°F | 1.7°F | 27 |
| 3 | ARPEGE | 1.4°F | +0.7°F | 1.8°F | 27 |
| 4 | ECMWF-IFS | 1.9°F | +1.6°F | 2.2°F | 27 |
| 5 | GEFS | 2.1°F | +1.4°F | 2.5°F | 27 |

## Cross-Window Findings

1. `ICON` is the clear primary model for LFPG. It ranked first in all four windows and posted the best 14-day score at `0.8°F MAE`.
2. `ARPEGE` is strong and locally relevant. It tied for first on `7D`, ranked second on `14D`, and stayed top-three on the longer windows.
3. `UKMO` improves with more history. It was fourth on `7D`, then moved to third on `14D`, and second on both `30D` and `90D`.
4. `GEFS` is usable but consistently behind the European cluster. It ranked third on `7D` but slipped behind `UKMO` and `ARPEGE` on longer samples.
5. `ECMWF-IFS` is not leading here despite brand strength. Its recent LFPG bias is materially warm, especially on the longer windows.
6. Every top-five model has positive bias in every captured window. Recent LFPG calibration should therefore lean cooler than raw model highs.

## Calibration Guidance For Polymarket

1. Use `ICON` as the base weight for LFPG.
2. Keep `ARPEGE` and `UKMO` as the main confirming models.
3. Use `GEFS` as a tertiary check, not a primary driver.
4. Downweight `ECMWF-IFS` versus its usual status until its warm bias normalizes at LFPG.
5. Exclude `JMA` and `GEM-GDPS` from a top-tier blend for now. Their error and bias profiles are materially worse than the top five.

Suggested starting blend for LFPG day-high pricing:

| Model | Suggested Weight |
| --- | --- |
| ICON | 0.40 |
| ARPEGE | 0.25 |
| UKMO | 0.20 |
| GEFS | 0.10 |
| ECMWF-IFS | 0.05 |

Suggested initial bias offsets before bucket mapping:

| Model | Bias Offset To Apply |
| --- | --- |
| ICON | -0.8°F to -1.0°F |
| ARPEGE | -0.5°F to -0.8°F |
| UKMO | -0.9°F to -1.0°F |
| GEFS | -1.0°F to -1.4°F |
| ECMWF-IFS | -1.4°F to -1.6°F |

## Practical Read For Trading

- If `ICON`, `ARPEGE`, and `UKMO` agree on the same bucket, LFPG should be considered high-confidence.
- If `ECMWF-IFS` is the warm outlier, fade it unless the intraday observation path is already supporting that warmer outcome.
- Because the recent LFPG sample is short, refresh these rankings frequently. The `90D` view is not yet giving a true long-history signal.

## Next Step

Replicate this same report format for the next station, then compare station-specific model weights instead of forcing one global blend across all Polymarket temperature markets.

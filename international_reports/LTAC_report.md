# LTAC Report

Source: `https://wethr.net/accuracy` accessed via Chrome DevTools on 2026-03-15.
Station: `LTAC — Ankara, Turkey`
Dashboard note at capture time: `Data computed: 3/15/2026, 2:34:06 AM | Station: LTAC (Ankara) | 7 models tracked`

## Executive Summary

LTAC has a clear and stable model hierarchy. `GEM-GDPS` is the best-performing model across every captured window (`7D`, `14D`, `30D`, `90D`), and `ICON` is consistently second. `ARPEGE` is the best third model and improves as the sample gets longer. For Polymarket calibration, LTAC should be treated as a `GEM-GDPS`-anchored station with `ICON` and `ARPEGE` as the main confirmation set.

The station still has a warm-bias problem overall, but it is less severe on the longer windows than on the short windows. The ensemble bias is `+2.8°F` on both `7D` and `14D`, improves to `+2.0°F` on `30D`, and then to `+1.6°F` on `90D`. `ARPEGE` is especially notable because it moves from warm on shorter windows to slightly cool on `90D`, which makes it useful as a counterweight against the warmer models.

## Top Five Models By Window

### 7D

Ensemble summary: `MAE 2.8°F`, `Bias +2.8°F`, `RMSE 3.3°F`, `n=6`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | GEM-GDPS | 0.4°F | -0.2°F | 0.4°F | 6 |
| 2 | ICON | 1.5°F | +0.6°F | 1.8°F | 6 |
| 3 | ARPEGE | 2.2°F | +2.0°F | 2.9°F | 6 |
| 4 | ECMWF-IFS | 3.2°F | +3.2°F | 3.6°F | 6 |
| 5 | JMA | 3.6°F | +3.6°F | 4.3°F | 6 |

### 14D

Ensemble summary: `MAE 2.8°F`, `Bias +2.8°F`, `RMSE 3.1°F`, `n=13`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | GEM-GDPS | 0.8°F | +0.2°F | 1.0°F | 13 |
| 2 | ICON | 1.6°F | +1.2°F | 2.0°F | 13 |
| 3 | ARPEGE | 2.0°F | +1.7°F | 2.5°F | 13 |
| 4 | ECMWF-IFS | 2.8°F | +2.6°F | 3.2°F | 13 |
| 5 | JMA | 3.7°F | +3.6°F | 4.3°F | 13 |

### 30D

Ensemble summary: `MAE 2.2°F`, `Bias +2.0°F`, `RMSE 2.6°F`, `n=29`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | GEM-GDPS | 1.0°F | +0.7°F | 1.4°F | 28 |
| 2 | ICON | 1.6°F | +1.3°F | 1.9°F | 28 |
| 3 | ARPEGE | 1.6°F | +0.4°F | 2.1°F | 28 |
| 4 | ECMWF-IFS | 2.0°F | +1.2°F | 2.5°F | 28 |
| 5 | JMA | 3.0°F | +2.2°F | 3.8°F | 28 |

### 90D

Ensemble summary: `MAE 2.2°F`, `Bias +1.6°F`, `RMSE 2.6°F`, `n=53`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | GEM-GDPS | 1.5°F | +0.5°F | 2.2°F | 51 |
| 2 | ICON | 1.8°F | +1.0°F | 2.2°F | 51 |
| 3 | ARPEGE | 1.8°F | -0.3°F | 2.4°F | 51 |
| 4 | ECMWF-IFS | 2.2°F | +0.2°F | 2.9°F | 51 |
| 5 | JMA | 2.9°F | +2.0°F | 3.5°F | 51 |

## Cross-Window Findings

1. `GEM-GDPS` is the dominant LTAC model. It ranked first in every window and is materially better than the rest on `7D` and `14D`.
2. `ICON` is the clear second model. It never challenges `GEM-GDPS`, but it remains consistently strong and usable across all windows.
3. `ARPEGE` is the best balancing model. It starts warm on short windows but becomes nearly neutral, then slightly cool, on `90D`.
4. `ECMWF-IFS` is acceptable as a lower-weight input but not a leader. Its error is consistently worse than the top three.
5. `JMA` makes the top five only because `UKMO` and `GEFS` are weaker. It should be treated as a marginal input at best.
6. `UKMO` underperforms badly for LTAC despite its strength at other international stations. It has a strong warm bias here.
7. `GEFS` is the weakest model for Ankara by a wide margin and should not be used in a primary blend.

## Calibration Guidance For Polymarket

1. Use `GEM-GDPS` as the base weight for LTAC.
2. Keep `ICON` as the main secondary model.
3. Use `ARPEGE` as the third model because it helps offset the station’s broader warm bias.
4. Keep `ECMWF-IFS` only as a lower-weight check.
5. Exclude `GEFS` and `UKMO` from the main pricing blend.
6. Keep `JMA` at a token weight only if you want a fifth model in the blend.

Suggested starting blend for LTAC day-high pricing:

| Model | Suggested Weight |
| --- | --- |
| GEM-GDPS | 0.40 |
| ICON | 0.25 |
| ARPEGE | 0.20 |
| ECMWF-IFS | 0.10 |
| JMA | 0.05 |

Suggested initial bias offsets before bucket mapping:

| Model | Bias Offset To Apply |
| --- | --- |
| GEM-GDPS | -0.4°F to -0.7°F |
| ICON | -0.8°F to -1.2°F |
| ARPEGE | -0.3°F to -0.8°F |
| ECMWF-IFS | -0.2°F to -1.0°F |
| JMA | -1.5°F to -2.0°F |

## Practical Read For Trading

- If `GEM-GDPS` and `ICON` agree on the same bucket, LTAC should be treated as a high-confidence signal.
- If `ARPEGE` is slightly cooler than the lead pair, that should usually be treated as healthy balance rather than a reason to fade the core view.
- If `UKMO` or `GEFS` are the warm outliers pushing the next higher bucket, those should usually be faded.
- The long-window sample is strong enough to trust structurally for LTAC. The `90D` panel shows `53` ensemble days and `51` per-model days, so this is not the thin-sample problem seen at some other stations.

## Next Step

Keep building the reports station by station in the same format so the eventual Polymarket calibration matrix can compare station-specific winners, bias profiles, and blend weights directly.

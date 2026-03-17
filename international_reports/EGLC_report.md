# EGLC Report

Source: `https://wethr.net/accuracy` accessed via Chrome DevTools on 2026-03-15.
Station: `EGLC — London, UK`
Dashboard note at capture time: `Data computed: 3/15/2026, 2:33:59 AM | Station: EGLC (London) | 7 models tracked`

## Executive Summary

EGLC is a low-error station with a tight, stable European-model leaderboard. `UKMO` leads the `7D`, `14D`, and `30D` windows, while `ICON` edges into first on `90D` with `UKMO` essentially tied. `ARPEGE` is consistently third and remains close enough to act as the main balancing model. For Polymarket calibration, London should be treated as a `UKMO`/`ICON` co-anchor station with `ARPEGE` as the primary confirming model.

The bigger conclusion is that EGLC does not need aggressive bias correction. Recent bias is modest and fluctuates around neutral depending on window. `7D` is mildly warm, `14D` turns slightly cool at the ensemble level, `30D` is nearly flat, and `90D` is only modestly warm. That means London should be priced with tighter corrections and more emphasis on model agreement than on systematic bias offsets.

## Top Five Models By Window

### 7D

Ensemble summary: `MAE 0.8°F`, `Bias +0.8°F`, `RMSE 1.3°F`, `n=6`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | UKMO | 0.6°F | +0.0°F | 0.8°F | 5 |
| 2 | ICON | 0.8°F | +0.4°F | 1.1°F | 5 |
| 3 | ARPEGE | 1.1°F | +0.8°F | 1.6°F | 5 |
| 4 | GEFS | 1.3°F | +1.2°F | 1.5°F | 5 |
| 5 | ECMWF-IFS | 1.4°F | +1.4°F | 1.5°F | 5 |

### 14D

Ensemble summary: `MAE 1.9°F`, `Bias -0.5°F`, `RMSE 2.9°F`, `n=13`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | UKMO | 1.2°F | -0.8°F | 1.8°F | 11 |
| 2 | ICON | 1.3°F | -0.3°F | 1.7°F | 11 |
| 3 | ARPEGE | 1.5°F | +0.1°F | 1.9°F | 11 |
| 4 | JMA | 2.2°F | -0.0°F | 2.5°F | 11 |
| 5 | GEM-GDPS | 2.9°F | -1.1°F | 4.6°F | 11 |

### 30D

Ensemble summary: `MAE 1.5°F`, `Bias +0.4°F`, `RMSE 2.2°F`, `n=29`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | UKMO | 1.0°F | -0.1°F | 1.4°F | 26 |
| 2 | ICON | 1.1°F | -0.0°F | 1.4°F | 26 |
| 3 | ARPEGE | 1.2°F | +0.4°F | 1.4°F | 26 |
| 4 | JMA | 2.0°F | +0.9°F | 2.6°F | 26 |
| 5 | GEM-GDPS | 2.1°F | +0.4°F | 3.4°F | 26 |

### 90D

Ensemble summary: `MAE 1.5°F`, `Bias +0.9°F`, `RMSE 1.9°F`, `n=89`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 0.9°F | +0.0°F | 1.2°F | 60 |
| 2 | UKMO | 0.9°F | +0.3°F | 1.2°F | 60 |
| 3 | ARPEGE | 1.1°F | +0.2°F | 1.3°F | 60 |
| 4 | GEM-GDPS | 1.9°F | +0.9°F | 2.6°F | 60 |
| 5 | ECMWF-IFS | 1.9°F | +0.8°F | 2.5°F | 60 |

## Cross-Window Findings

1. `UKMO` and `ICON` are the core London models. `UKMO` wins the short and medium windows, while `ICON` catches it on the long window.
2. `ARPEGE` is consistently the third-best model and stays close enough to the lead pair to matter.
3. The top three are materially better than the rest. That separation is clear in every captured window.
4. `JMA` is useful in the medium windows but drops behind `GEM-GDPS` and `ECMWF-IFS` on `90D`.
5. `ECMWF-IFS` is fine but not special at EGLC. It is consistently behind the lead European trio.
6. `GEFS` is acceptable only as a weak tertiary check on short windows and should not drive London pricing.
7. Bias is modest and unstable in sign across windows, so London should not be handled like a station with a persistent large warm or cool skew.

## Calibration Guidance For Polymarket

1. Use `UKMO` and `ICON` as near-equal anchors for EGLC.
2. Keep `ARPEGE` as the main confirming and stabilizing model.
3. Use `JMA` or `GEM-GDPS` only at low weight.
4. Keep `ECMWF-IFS` below the lead trio unless recent runs are clearly outperforming intraday.
5. Exclude `GEFS` from the main blend for now.

Suggested starting blend for EGLC day-high pricing:

| Model | Suggested Weight |
| --- | --- |
| UKMO | 0.35 |
| ICON | 0.35 |
| ARPEGE | 0.20 |
| JMA | 0.05 |
| GEM-GDPS | 0.05 |

Suggested initial bias offsets before bucket mapping:

| Model | Bias Offset To Apply |
| --- | --- |
| UKMO | 0.0°F to -0.3°F |
| ICON | 0.0°F to -0.2°F |
| ARPEGE | -0.1°F to -0.4°F |
| JMA | -0.4°F to -0.8°F |
| GEM-GDPS | -0.3°F to -0.7°F |

## Practical Read For Trading

- If `UKMO`, `ICON`, and `ARPEGE` agree on the same bucket, EGLC should be treated as a very high-confidence signal.
- If one of `UKMO` or `ICON` disagrees by one bucket while the other two align, lean toward the majority but do not assume a large edge because London errors are already tight.
- London is better handled with fine-grained weighting than with large bias corrections.
- The `90D` sample is strong enough to trust structurally. It shows `89` ensemble days and `60` per-model days for the top models.

## Next Step

Keep the same report structure for the remaining stations so the eventual Polymarket calibration grid can compare stable leaders, bias magnitude, and confidence levels across all markets.

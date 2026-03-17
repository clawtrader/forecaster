# CYYZ Report

Source: `https://wethr.net/market/toronto` and `https://wethr.net/accuracy` accessed via Chrome DevTools on 2026-03-15.
Station: `CYYZ — Toronto, Canada`
Market page note: Toronto resolves from the official `CYYZ` station at `Toronto Pearson International Airport`.
Accuracy dashboard note at capture time: `Data computed: 3/15/2026, 2:34:03 AM | Station: CYYZ (Toronto) | 8 models tracked`

## Executive Summary

CYYZ is a transition station rather than a one-model station. The short windows lean toward `ICON` and `UKMO`, while the longer windows rotate toward `ARPEGE`, `GEM-HRDPS`, and `GEM-GDPS`. That means Toronto should not be calibrated with a single static leader. A better approach is to treat `ICON` and `UKMO` as short-horizon reads, while giving more structural weight to `ARPEGE` and the Canadian models on medium and long windows.

The other important feature is bias. Toronto has a persistent warm ensemble bias, especially beyond the very short window. The ensemble bias is `+1.0°F` on `7D`, then jumps to `+2.3°F` on `14D`, `+2.2°F` on `30D`, and `+2.0°F` on `90D`. `ARPEGE`, `GEM-HRDPS`, and `GEM-GDPS` are materially better behaved on the long windows than `ICON`, `UKMO`, `ECMWF-IFS`, `GEFS`, and `JMA`.

## Top Five Models By Window

### 7D

Ensemble summary: `MAE 3.2°F`, `Bias +1.0°F`, `RMSE 4.3°F`, `n=6`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 1.6°F | +0.1°F | 2.2°F | 5 |
| 2 | ARPEGE | 2.4°F | +0.9°F | 3.1°F | 5 |
| 3 | UKMO | 3.0°F | +0.9°F | 3.6°F | 5 |
| 4 | GEM-HRDPS | 3.1°F | -1.0°F | 4.5°F | 5 |
| 5 | ECMWF-IFS | 3.5°F | -0.6°F | 5.0°F | 5 |

### 14D

Ensemble summary: `MAE 3.3°F`, `Bias +2.3°F`, `RMSE 3.9°F`, `n=13`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | UKMO | 2.1°F | +1.0°F | 2.8°F | 11 |
| 2 | ICON | 2.2°F | +1.5°F | 2.7°F | 11 |
| 3 | GEM-HRDPS | 2.2°F | -0.5°F | 3.4°F | 11 |
| 4 | ARPEGE | 2.5°F | +1.6°F | 3.1°F | 11 |
| 5 | GEM-GDPS | 4.0°F | +1.3°F | 5.6°F | 11 |

### 30D

Ensemble summary: `MAE 2.7°F`, `Bias +2.2°F`, `RMSE 3.4°F`, `n=29`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ICON | 2.0°F | +1.7°F | 2.5°F | 21 |
| 2 | GEM-HRDPS | 2.1°F | -0.4°F | 3.0°F | 21 |
| 3 | ARPEGE | 2.1°F | +1.3°F | 2.6°F | 21 |
| 4 | UKMO | 2.7°F | +2.2°F | 3.5°F | 21 |
| 5 | GEM-GDPS | 2.9°F | +0.5°F | 4.3°F | 21 |

### 90D

Ensemble summary: `MAE 2.2°F`, `Bias +2.0°F`, `RMSE 2.8°F`, `n=89`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | ARPEGE | 1.6°F | +0.4°F | 2.2°F | 58 |
| 2 | GEM-HRDPS | 1.7°F | +0.1°F | 2.3°F | 58 |
| 3 | GEM-GDPS | 1.8°F | +0.4°F | 3.0°F | 58 |
| 4 | ICON | 2.0°F | +1.9°F | 2.4°F | 58 |
| 5 | UKMO | 2.4°F | +1.9°F | 3.0°F | 58 |

## Cross-Window Findings

1. `ICON` is the best immediate model for Toronto, but not the best structural model. It wins `7D` and `30D`, then falls behind the Canadian/French cluster on `90D`.
2. `UKMO` is useful short-to-medium term, especially on `14D`, but it becomes too warm on longer windows.
3. `ARPEGE` improves with more history and becomes the best long-window model at `90D`.
4. `GEM-HRDPS` is one of the most important Toronto models despite not winning any window. It stays near the top across `14D`, `30D`, and `90D`, with better bias behavior than most competitors.
5. `GEM-GDPS` is weak on the shortest windows but becomes a serious input on the longer windows.
6. `ECMWF-IFS`, `GEFS`, and `JMA` are not strong Toronto models right now. `GEFS` and `JMA` are especially poor and consistently too warm.
7. The long-window leaderboard is more informative than the short-window one for Toronto because the station’s medium-term warm bias is persistent and the `90D` sample is strong.

## Calibration Guidance For Polymarket

1. Do not anchor Toronto exclusively to `ICON`, even though it looks good on short windows.
2. Use a blended base led by `ARPEGE`, `GEM-HRDPS`, `ICON`, and `GEM-GDPS`.
3. Keep `UKMO` as a smaller short-horizon confirmation model rather than a structural anchor.
4. Downweight or exclude `ECMWF-IFS`, `GEFS`, and `JMA`.
5. Apply an explicit cooling adjustment to most models because the station-level warm bias remains meaningful.

Suggested starting blend for CYYZ day-high pricing:

| Model | Suggested Weight |
| --- | --- |
| ARPEGE | 0.25 |
| GEM-HRDPS | 0.25 |
| ICON | 0.20 |
| GEM-GDPS | 0.20 |
| UKMO | 0.10 |

Suggested initial bias offsets before bucket mapping:

| Model | Bias Offset To Apply |
| --- | --- |
| ARPEGE | -0.4°F to -1.0°F |
| GEM-HRDPS | 0.0°F to -0.4°F |
| ICON | -1.2°F to -1.9°F |
| GEM-GDPS | -0.3°F to -0.7°F |
| UKMO | -1.2°F to -1.9°F |

## Practical Read For Trading

- If `ARPEGE`, `GEM-HRDPS`, and `ICON` are all near the same bucket, that is the strongest Toronto signal.
- If `ICON` and `UKMO` are warm while `ARPEGE` and the Canadian models are cooler, the warmer side should usually be discounted.
- Toronto is a station where long-window model quality matters more than short-window leaderboard noise.
- The `90D` panel is strong enough to trust structurally. It shows `89` ensemble days and `58` per-model days for the top models.

## Next Step

Use the same report structure for the next station so the eventual cross-station calibration matrix can compare short-window winners, long-window winners, and persistent bias profiles directly.

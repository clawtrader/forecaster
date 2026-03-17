# KLGA Report

Source: `https://wethr.net/accuracy` accessed via Chrome DevTools on 2026-03-15.
Station: `KLGA — New York (LaGuardia), NY`
Dashboard note at capture time: `Data computed: 3/15/2026, 2:31:23 AM | Station: KLGA (New York (LaGuardia)) | 19 models tracked`

## Executive Summary

KLGA is a domestic short-range station where U.S. high-frequency guidance and MOS products materially outperform the broader global model set. `HRRR` leads the `7D` and `14D` windows and ties for first on `30D`, while `LAV-MOS` ties `30D` and becomes the best long-window model on `90D`. `ICON` is the strongest non-MOS structural model and stays inside the top four in every captured window. For Polymarket calibration, LaGuardia should be treated as a `HRRR`/`LAV-MOS` anchor station with `ICON` as the primary cross-check.

The other key feature is warm bias. The ensemble bias is `+4.3°F` on `7D`, `+2.1°F` on `14D`, `+2.9°F` on `30D`, and `+2.7°F` on `90D`. Even the best models are usually warm by roughly `+0.7°F` to `+1.9°F`, while much of the broader model set is materially warmer than that. KLGA should therefore be priced with an explicit cooling adjustment before bucket mapping rather than relying on raw model highs.

## Top Five Models By Window

### 7D

Ensemble summary: `MAE 5.3°F`, `Bias +4.3°F`, `RMSE 5.8°F`, `n=6`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | HRRR | 1.6°F | +0.8°F | 2.4°F | 4 |
| 2 | RAP | 1.8°F | +0.5°F | 2.5°F | 4 |
| 3 | LAV-MOS | 2.8°F | +0.8°F | 3.0°F | 4 |
| 4 | ICON | 3.3°F | +2.7°F | 3.9°F | 4 |
| 5 | GFS | 3.5°F | +1.9°F | 3.8°F | 4 |

### 14D

Ensemble summary: `MAE 4.1°F`, `Bias +2.1°F`, `RMSE 4.6°F`, `n=13`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | HRRR | 1.1°F | +0.7°F | 1.8°F | 8 |
| 2 | RAP | 1.6°F | +0.9°F | 2.1°F | 8 |
| 3 | ICON | 2.6°F | +2.3°F | 3.1°F | 8 |
| 4 | LAV-MOS | 2.6°F | +1.6°F | 2.8°F | 8 |
| 5 | NWS | 3.1°F | +0.7°F | 3.6°F | 10 |

### 30D

Ensemble summary: `MAE 3.8°F`, `Bias +2.9°F`, `RMSE 4.3°F`, `n=29`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | HRRR | 2.0°F | +1.6°F | 2.6°F | 21 |
| 2 | LAV-MOS | 2.0°F | +1.6°F | 2.4°F | 21 |
| 3 | ICON | 2.0°F | +1.9°F | 2.5°F | 21 |
| 4 | RAP | 2.7°F | +2.4°F | 3.4°F | 21 |
| 5 | NWS | 3.0°F | +1.5°F | 3.6°F | 23 |

### 90D

Ensemble summary: `MAE 3.1°F`, `Bias +2.7°F`, `RMSE 4.3°F`, `n=89`

| Rank | Model | MAE | Bias | RMSE | Days |
| --- | --- | --- | --- | --- | --- |
| 1 | LAV-MOS | 1.7°F | +1.0°F | 3.2°F | 70 |
| 2 | ICON | 1.9°F | +1.6°F | 3.4°F | 58 |
| 3 | HRRR | 2.2°F | +1.3°F | 3.8°F | 70 |
| 4 | NWS | 2.5°F | +1.6°F | 3.9°F | 74 |
| 5 | GEM-HRDPS | 2.5°F | +2.1°F | 4.3°F | 58 |

## Cross-Window Findings

1. `HRRR` is the best near-term KLGA model and remains top-tier through `30D`.
2. `LAV-MOS` is not just a secondary check. It ties the best `30D` MAE and wins the `90D` window, so KLGA clearly rewards MOS-style guidance.
3. `ICON` is the strongest non-MOS structural model. It ranks in the top four across all four windows and is the cleanest global-model input here.
4. `RAP` is useful on short and medium windows, but it weakens relative to `LAV-MOS`, `ICON`, and `NWS` on the long window.
5. `NWS` is a stable confirming input even when it is not the outright leader. It stays inside the top five on `14D`, `30D`, and `90D`.
6. The broader global set is not competitive at KLGA right now. `UKMO`, `ECMWF-IFS`, `ARPEGE`, and `GEM-GDPS` do not justify core-blend status from these windows.
7. The short window is directionally useful but small. Default blend weights should lean more on the `30D` and `90D` structure than on the `7D` ranking alone.
8. KLGA has a persistent warm station/model profile, so bucket pricing should assume downward correction unless live evidence clearly argues otherwise.

## Calibration Guidance For Polymarket

1. Anchor KLGA pricing to `HRRR` and `LAV-MOS`.
2. Use `ICON` as the main structural cross-check and the best global-model input.
3. Keep `RAP` as a short-horizon supporting model rather than a full structural anchor.
4. Use `NWS` as a confirmation layer, especially when it agrees with `HRRR` and `LAV-MOS`.
5. Treat `GEM-HRDPS` as a low-weight long-window sanity check only.
6. Downweight `UKMO`, `ECMWF-IFS`, `ARPEGE`, and `GEM-GDPS` until their KLGA bias behavior improves.
7. Apply explicit cooling offsets to most of the blend before mapping into Polymarket buckets.

Suggested starting blend for KLGA day-high pricing:

| Model | Suggested Weight |
| --- | --- |
| HRRR | 0.28 |
| LAV-MOS | 0.27 |
| ICON | 0.20 |
| RAP | 0.15 |
| NWS | 0.10 |

Suggested initial bias offsets before bucket mapping:

| Model | Bias Offset To Apply |
| --- | --- |
| HRRR | -0.7°F to -1.5°F |
| LAV-MOS | -1.0°F to -1.6°F |
| ICON | -1.5°F to -2.3°F |
| RAP | -0.8°F to -1.8°F |
| NWS | -0.8°F to -1.6°F |

## Practical Read For Trading

- If `HRRR`, `LAV-MOS`, and `ICON` agree on the same bucket, that is the strongest KLGA signal.
- If `HRRR` and `RAP` are warm while `LAV-MOS` and `NWS` are slightly cooler, do not automatically chase the warmer side because KLGA has a persistent warm skew.
- KLGA is better handled with domestic short-range and MOS guidance than with broader European/global model anchoring.
- The `90D` panel is strong enough to trust structurally. It shows `89` ensemble days and `58` to `74` per-model days for the top models.

## Next Step

Use the same report structure for the remaining U.S. stations so the full calibration set can compare domestic short-range leaders, MOS behavior, and persistent bias profiles side by side.

"""Forecast-based entry bucket recommendation for Wethr stations."""

from __future__ import annotations

import json
import math
import urllib.request
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Iterable, Mapping
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from weather_bot.wethr.stations import (
    station_codes,
    station_timezones_by_code,
    station_units_by_code,
)

DEFAULT_WETHR_FORECASTS_URL = "https://wethr.net/api/v2/forecasts.php"
FOCUS_ENTRY_STATIONS = ("EGLC", "LFPG", "EDDM")
ENTRY_MODELS_00Z = (
    "GEFS",
    "ECMWF-IFS",
    "ICON",
    "GEM-GDPS",
    "JMA",
    "UKMO",
    "ARPEGE",
)
INTERNATIONAL_MODEL_RUN_SCHEDULE: dict[str, set[int]] = {
    "GEFS": {0},
    "ECMWF-IFS": {0},
    "ICON": {0},
    "GEM-GDPS": {0},
    "JMA": {0},
    "UKMO": {0},
    "ARPEGE": {0},
}
US_MODEL_RUN_SCHEDULE: dict[str, set[int]] = {
    "GFS": {6},
    "HRRR": {13},
    "NAM": {6},
    "NBM": {12},
    "GEFS": {6},
    "ECMWF-IFS": {0},
    "ICON": {0},
    "GEM-GDPS": {0},
    "JMA": {0},
    "UKMO": {6},
    "ARPEGE": {0},
    "RAP": {12},
    "GFS-MOS": {6},
    "NBS-MOS": {12},
    "NAM-MOS": {0},
    "LAV-MOS": {13},
    "HRRR_PREV": {12},
}
EXTRA_STATION_TIMEZONES: dict[str, str] = {
    # Keep support for stations available in Wethr but not in local trading reference set.
    "NZWN": "Pacific/Auckland",
}
SUPPORTED_FORECAST_MODELS: frozenset[str] = frozenset(
    {
        "ARPEGE",
        "ECMWF-IFS",
        "GEFS",
        "GEM-GDPS",
        "GEM-HRDPS",
        "GFS",
        "GFS-MOS",
        "HRRR",
        "ICON",
        "JMA",
        "LAV-MOS",
        "NAM",
        "NAM-MOS",
        "NAM4KM",
        "NBM",
        "NBS-MOS",
        "RAP",
        "UKMO",
        # Local pseudo-model alias for selecting prior HRRR run window.
        "HRRR_PREV",
    }
)
METAR_INTERVAL_HALF_STEP_C = 0.5
METAR_ROUNDING_STD_C = METAR_INTERVAL_HALF_STEP_C / math.sqrt(3.0)
PARIS_TRAINING_SIGMA_F = 1.69
PARIS_SIGMA_FLOOR_F = math.sqrt(PARIS_TRAINING_SIGMA_F**2 + (METAR_ROUNDING_STD_C * (9.0 / 5.0)) ** 2)
STATION_METAR_INTERVAL_HALF_STEP_C: dict[str, float] = {
    "LFPG": METAR_INTERVAL_HALF_STEP_C,
}
STATION_SIGMA_FLOOR_C: dict[str, float] = {
    "LFPG": PARIS_SIGMA_FLOOR_F * (5.0 / 9.0),
}
PARIS_WINDOW_BLEND_WEIGHTS: dict[int, float] = {
    7: 0.50,
    14: 0.30,
    30: 0.15,
    90: 0.05,
}
PARIS_MODEL_METRICS_F: dict[str, dict[int, dict[str, float]]] = {
    "UKMO": {
        7: {"mae": 0.4, "bias": 0.3, "n": 6},
        14: {"mae": 1.3, "bias": 0.6, "n": 13},
        30: {"mae": 1.2, "bias": 0.7, "n": 20},
        90: {"mae": 1.2, "bias": 0.7, "n": 20},
    },
    "ICON": {
        7: {"mae": 0.5, "bias": 0.3, "n": 6},
        14: {"mae": 1.2, "bias": 0.8, "n": 13},
        30: {"mae": 1.1, "bias": 0.8, "n": 20},
        90: {"mae": 1.1, "bias": 0.8, "n": 20},
    },
    "ARPEGE": {
        7: {"mae": 1.2, "bias": -0.6, "n": 6},
        14: {"mae": 1.6, "bias": 0.4, "n": 13},
        30: {"mae": 1.5, "bias": 0.7, "n": 20},
        90: {"mae": 1.5, "bias": 0.7, "n": 20},
    },
    "GEFS": {
        7: {"mae": 1.4, "bias": 0.6, "n": 6},
        14: {"mae": 2.1, "bias": 1.4, "n": 13},
        30: {"mae": 2.2, "bias": 1.6, "n": 20},
        90: {"mae": 2.2, "bias": 1.6, "n": 20},
    },
    "ECMWF-IFS": {
        7: {"mae": 1.5, "bias": 1.0, "n": 6},
        14: {"mae": 2.2, "bias": 1.5, "n": 13},
        30: {"mae": 1.9, "bias": 1.5, "n": 20},
        90: {"mae": 1.9, "bias": 1.5, "n": 20},
    },
}


@dataclass(frozen=True, slots=True)
class ModelRunSpec:
    """Model filter definition including allowed run-time hours."""

    key: str
    api_model: str
    run_hours_utc: frozenset[int]


@dataclass(frozen=True, slots=True)
class ModelHigh:
    """Maximum remaining-day temperature for one model run."""

    model: str
    run_time_utc: str
    high: float


@dataclass(frozen=True, slots=True)
class EntryBucketRecommendation:
    """Recommendation payload for first-entry bucket selection."""

    station_code: str
    station_units: str
    station_timezone: str
    target_local_date: str
    as_of_utc: str
    current_high: float | None
    recommended_bucket: int | None
    expected_high: float | None
    model_highs: tuple[ModelHigh, ...]
    models_missing: tuple[str, ...]
    bucket_probabilities: tuple[tuple[int, float], ...]
    current_high_interval_low: float | None = None
    current_high_interval_high: float | None = None
    sigma_effective: float | None = None


@dataclass(frozen=True, slots=True)
class IntervalErrorMetrics:
    """Signed-error metrics where observed highs are treated as an interval."""

    count: int
    mae: float
    bias: float
    rmse: float


def recommend_entry_bucket_from_api(
    *,
    api_key: str,
    station_code: str,
    target_local_date: str | date | None = None,
    as_of_utc: datetime | None = None,
    models: Iterable[str] | str | None = None,
    sigma_c: float = 0.9,
    forecasts_url: str = DEFAULT_WETHR_FORECASTS_URL,
    timeout_seconds: float = 20.0,
) -> EntryBucketRecommendation:
    """Fetch forecasts for one station/day and compute entry bucket recommendation."""

    station_tz = _station_timezone(station_code)
    station_units = _station_units(station_code)
    now_utc = _to_utc_datetime(as_of_utc or datetime.now(UTC))
    local_day = _resolve_local_date(target_local_date, station_tz, now_utc)
    start_utc, end_utc = _utc_window_for_local_day(local_day, station_tz)

    rows = fetch_forecasts(
        api_key=api_key,
        station_code=station_code,
        start_valid_time=start_utc,
        end_valid_time=end_utc,
        forecasts_url=forecasts_url,
        timeout_seconds=timeout_seconds,
    )
    current_high = fetch_current_high_native(
        api_key=api_key,
        station_code=station_code,
        timeout_seconds=timeout_seconds,
    )
    return build_entry_bucket_recommendation_from_rows(
        station_code=station_code,
        forecast_rows=rows,
        target_local_date=local_day,
        as_of_utc=now_utc,
        models=models,
        sigma_c=sigma_c,
        current_high=current_high,
        station_units=station_units,
    )


def recommend_for_focus_stations(
    *,
    api_key: str,
    target_local_date: str | date | None = None,
    as_of_utc: datetime | None = None,
    models: Iterable[str] | str | None = None,
    sigma_c: float = 0.9,
    forecasts_url: str = DEFAULT_WETHR_FORECASTS_URL,
    timeout_seconds: float = 20.0,
) -> tuple[EntryBucketRecommendation, ...]:
    """Compute recommendations for Munich, London, and Paris."""

    recommendations: list[EntryBucketRecommendation] = []
    for station in FOCUS_ENTRY_STATIONS:
        recommendations.append(
            recommend_entry_bucket_from_api(
                api_key=api_key,
                station_code=station,
                target_local_date=target_local_date,
                as_of_utc=as_of_utc,
                models=models,
                sigma_c=sigma_c,
                forecasts_url=forecasts_url,
                timeout_seconds=timeout_seconds,
            )
        )
    return tuple(recommendations)


def fetch_forecasts(
    *,
    api_key: str,
    station_code: str,
    start_valid_time: str,
    end_valid_time: str,
    model: str = "",
    forecasts_url: str = DEFAULT_WETHR_FORECASTS_URL,
    timeout_seconds: float = 20.0,
) -> list[dict[str, Any]]:
    """Fetch forecast rows from Wethr forecasts endpoint."""

    params: dict[str, str] = {
        "location_name": station_code,
        "start_valid_time": start_valid_time,
        "end_valid_time": end_valid_time,
    }
    if model:
        params["model"] = model

    url = f"{forecasts_url}?{urlencode(params)}"
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        payload = json.loads(response.read().decode("utf-8"))

    return _coerce_forecast_rows(payload)


def build_entry_bucket_recommendation_from_rows(
    *,
    station_code: str,
    forecast_rows: Iterable[Mapping[str, Any]],
    target_local_date: str | date,
    as_of_utc: datetime,
    models: Iterable[str] | str | None = None,
    sigma_c: float = 0.9,
    current_high: float | None = None,
    station_units: str | None = None,
) -> EntryBucketRecommendation:
    """Build recommendation from forecast rows already fetched from API."""

    station_tz = _station_timezone(station_code)
    resolved_units = (station_units or _station_units(station_code)).lower()
    target_day = _resolve_local_date(target_local_date, station_tz, as_of_utc)
    model_specs = _resolve_model_specs(station_code, models=models)
    model_keys = tuple(spec.key for spec in model_specs)
    as_of = _to_utc_datetime(as_of_utc)

    per_model: dict[str, tuple[datetime, float]] = {}
    for row in forecast_rows:
        api_model = str(row.get("model", "")).strip().upper()

        run_time_utc = _parse_datetime_utc(row.get("run_time"))
        valid_time_utc = _parse_datetime_utc(row.get("valid_time"))
        if run_time_utc is None or valid_time_utc is None:
            continue
        if valid_time_utc < as_of:
            continue
        if valid_time_utc.astimezone(station_tz).date() != target_day:
            continue

        temp_native = _temperature_native(row, resolved_units)
        if temp_native is None:
            continue

        for spec in model_specs:
            if api_model != spec.api_model:
                continue
            if spec.run_hours_utc and run_time_utc.hour not in spec.run_hours_utc:
                continue

            current = per_model.get(spec.key)
            if current is None or run_time_utc > current[0]:
                per_model[spec.key] = (run_time_utc, temp_native)
                continue
            if run_time_utc == current[0] and temp_native > current[1]:
                per_model[spec.key] = (run_time_utc, temp_native)

    model_highs: list[ModelHigh] = []
    for model_key in model_keys:
        value = per_model.get(model_key)
        if value is None:
            continue
        run_time_utc, high = value
        model_highs.append(
            ModelHigh(
                model=model_key,
                run_time_utc=_iso_z(run_time_utc),
                high=high,
            )
        )

    missing = tuple(model_key for model_key in model_keys if model_key not in per_model)
    weighted_highs = _calibrated_weighted_model_highs(
        station_code=station_code,
        station_units=resolved_units,
        model_highs=model_highs,
    )
    highs = [high for _, high, _ in weighted_highs]
    sample_weights = [weight for _, _, weight in weighted_highs]
    sigma_effective = effective_probability_sigma(
        station_code=station_code,
        sigma_native=sigma_c,
        station_units=resolved_units,
    )
    bucket_probs = estimate_bucket_probabilities(
        highs,
        sigma_c=sigma_effective,
        sample_weights=sample_weights,
    )
    interval_low: float | None = None
    interval_high: float | None = None
    current_high_floor = current_high
    if current_high is not None:
        interval_low, interval_high = observed_high_interval(
            observed_high=current_high,
            station_code=station_code,
            station_units=resolved_units,
        )
        # For rounded METAR-only highs, floor on interval lower bound to avoid over-pruning.
        current_high_floor = interval_low
    bucket_probs = apply_current_high_floor(bucket_probs, current_high=current_high_floor)
    recommended_bucket = bucket_probs[0][0] if bucket_probs else None
    expected_high = _weighted_mean(highs, sample_weights)
    if expected_high is not None and current_high_floor is not None:
        expected_high = max(expected_high, current_high_floor)

    return EntryBucketRecommendation(
        station_code=station_code,
        station_units=resolved_units,
        station_timezone=str(station_tz),
        target_local_date=target_day.isoformat(),
        as_of_utc=_iso_z(as_of),
        current_high=current_high,
        recommended_bucket=recommended_bucket,
        expected_high=expected_high,
        model_highs=tuple(model_highs),
        models_missing=missing,
        bucket_probabilities=bucket_probs,
        current_high_interval_low=interval_low,
        current_high_interval_high=interval_high,
        sigma_effective=sigma_effective,
    )


def estimate_bucket_probabilities(
    highs_c: Iterable[float],
    *,
    sigma_c: float = 0.9,
    pad_buckets: int = 2,
    sample_weights: Iterable[float] | None = None,
) -> tuple[tuple[int, float], ...]:
    """Estimate integer-bucket probabilities from per-model high samples."""

    samples = [float(value) for value in highs_c]
    if not samples:
        return ()
    if sigma_c <= 0:
        raise ValueError("sigma_c must be positive")
    if sample_weights is None:
        weights = [1.0 for _ in samples]
    else:
        weights = [float(value) for value in sample_weights]
        if len(weights) != len(samples):
            raise ValueError("sample_weights must match highs_c length")
        if any(weight < 0 for weight in weights):
            raise ValueError("sample_weights cannot be negative")
        if sum(weights) <= 0:
            raise ValueError("sample_weights must sum to a positive value")

    bucket_min = math.floor(min(samples)) - pad_buckets
    bucket_max = math.ceil(max(samples)) + pad_buckets
    raw_scores: dict[int, float] = {}
    weight_total = sum(weights)

    for bucket in range(bucket_min, bucket_max + 1):
        score = 0.0
        for sample, weight in zip(samples, weights):
            z = (bucket - sample) / sigma_c
            score += weight * math.exp(-0.5 * z * z)
        raw_scores[bucket] = score / weight_total

    total = sum(raw_scores.values())
    if total == 0:
        return ()

    probs = tuple((bucket, score / total) for bucket, score in raw_scores.items())
    return tuple(sorted(probs, key=lambda item: item[1], reverse=True))


def apply_current_high_floor(
    bucket_probabilities: Iterable[tuple[int, float]],
    *,
    current_high: float | None,
) -> tuple[tuple[int, float], ...]:
    """Remove buckets below current high and renormalize probabilities."""

    probs = tuple(bucket_probabilities)
    if current_high is None:
        return probs

    floor_bucket = math.ceil(current_high)
    filtered = tuple((bucket, prob) for bucket, prob in probs if bucket >= floor_bucket)
    if not filtered:
        return ((floor_bucket, 1.0),)

    total = sum(prob for _, prob in filtered)
    if total <= 0:
        return ((floor_bucket, 1.0),)

    renormalized = tuple((bucket, prob / total) for bucket, prob in filtered)
    return tuple(sorted(renormalized, key=lambda item: item[1], reverse=True))


def metar_interval_half_step_native(
    *,
    station_code: str,
    station_units: str | None = None,
) -> float:
    """Return station-native METAR rounding half-step for interval-aware calibration."""

    half_step_c = STATION_METAR_INTERVAL_HALF_STEP_C.get(station_code.strip().upper())
    if half_step_c is None:
        return 0.0

    units = (station_units or _station_units(station_code)).strip().lower()
    if units == "celsius":
        return half_step_c
    if units == "fahrenheit":
        return half_step_c * (9.0 / 5.0)
    return 0.0


def observed_high_interval(
    *,
    observed_high: float,
    station_code: str,
    station_units: str | None = None,
) -> tuple[float, float]:
    """Return [low, high] interval for an observed high under station rounding rules."""

    half_step = metar_interval_half_step_native(
        station_code=station_code,
        station_units=station_units,
    )
    if half_step <= 0:
        return observed_high, observed_high
    return observed_high - half_step, observed_high + half_step


def compute_interval_error_metrics(
    *,
    predicted_highs: Iterable[float],
    observed_highs: Iterable[float],
    station_code: str,
    station_units: str | None = None,
    interval_half_step: float | None = None,
) -> IntervalErrorMetrics:
    """Compute bias/MAE/RMSE using interval-based observed highs."""

    predictions = [float(value) for value in predicted_highs]
    observations = [float(value) for value in observed_highs]
    if len(predictions) != len(observations):
        raise ValueError("predicted_highs and observed_highs must have equal length")
    if not predictions:
        return IntervalErrorMetrics(count=0, mae=0.0, bias=0.0, rmse=0.0)

    half_step = (
        float(interval_half_step)
        if interval_half_step is not None
        else metar_interval_half_step_native(
            station_code=station_code,
            station_units=station_units,
        )
    )
    errors = [
        _interval_signed_error(
            prediction=prediction,
            observation=observation,
            half_step=half_step,
        )
        for prediction, observation in zip(predictions, observations)
    ]

    count = len(errors)
    mae = sum(abs(error) for error in errors) / count
    bias = sum(errors) / count
    rmse = math.sqrt(sum(error * error for error in errors) / count)
    return IntervalErrorMetrics(count=count, mae=mae, bias=bias, rmse=rmse)


def effective_probability_sigma(
    *,
    station_code: str,
    sigma_native: float,
    station_units: str | None = None,
) -> float:
    """Return station-native sigma with station floor calibration applied."""

    if sigma_native <= 0:
        raise ValueError("sigma_native must be positive")

    floor_c = STATION_SIGMA_FLOOR_C.get(station_code.strip().upper())
    if floor_c is None:
        return sigma_native

    units = (station_units or _station_units(station_code)).strip().lower()
    if units == "fahrenheit":
        floor_native = floor_c * (9.0 / 5.0)
    else:
        floor_native = floor_c
    return max(sigma_native, floor_native)


def _calibrated_weighted_model_highs(
    *,
    station_code: str,
    station_units: str,
    model_highs: Iterable[ModelHigh],
) -> tuple[tuple[str, float, float], ...]:
    """Return (model, bias-corrected high, normalized weight) for blending."""

    station = station_code.strip().upper()
    items = tuple(model_highs)
    if not items:
        return ()

    if station != "LFPG":
        uniform = 1.0 / len(items)
        return tuple((item.model, item.high, uniform) for item in items)

    weighted: list[tuple[str, float, float]] = []
    raw_scores: list[float] = []
    for item in items:
        bias_native = _paris_blended_metric_native(
            model=item.model,
            metric="bias",
            station_units=station_units,
        )
        mae_native = _paris_blended_metric_native(
            model=item.model,
            metric="mae",
            station_units=station_units,
        )
        corrected_high = item.high - bias_native
        # Smooth inverse-MAE weight; floor prevents overweighting tiny MAE samples.
        score = 1.0 / max(mae_native, 0.15)
        weighted.append((item.model, corrected_high, score))
        raw_scores.append(score)

    total = sum(raw_scores)
    if total <= 0:
        uniform = 1.0 / len(items)
        return tuple((item.model, item.high, uniform) for item in items)

    return tuple((model, high, score / total) for model, high, score in weighted)


def _paris_blended_metric_native(
    *,
    model: str,
    metric: str,
    station_units: str,
) -> float:
    model_key = model.strip().upper()
    rows = PARIS_MODEL_METRICS_F.get(model_key)
    if not rows:
        return 0.0 if metric == "bias" else 1.0

    weighted_sum = 0.0
    weight_total = 0.0
    for window, base_weight in PARIS_WINDOW_BLEND_WEIGHTS.items():
        values = rows.get(window)
        if not values:
            continue
        value = float(values.get(metric, 0.0))
        sample_size = float(values.get("n", 0.0))
        sample_reliability = sample_size / (sample_size + 10.0) if sample_size > 0 else 0.0
        blend_weight = base_weight * sample_reliability
        if blend_weight <= 0:
            continue
        weighted_sum += value * blend_weight
        weight_total += blend_weight

    if weight_total <= 0:
        fallback = 0.0 if metric == "bias" else 1.0
        return _f_to_native(fallback, station_units=station_units)
    return _f_to_native(weighted_sum / weight_total, station_units=station_units)


def fetch_current_high_native(
    *,
    api_key: str,
    station_code: str,
    timeout_seconds: float = 20.0,
) -> float | None:
    """Fetch current `wethr_high` using WU logic in station-native units."""

    from weather_bot.wethr.high_notifications import fetch_current_station_highs

    try:
        snapshots = fetch_current_station_highs(
            api_key=api_key,
            stations=(station_code,),
            logic="wu",
            timeout_seconds=timeout_seconds,
        )
    except Exception:
        return None

    if not snapshots:
        return None

    return snapshots[0].value


def fetch_current_high_c(
    *,
    api_key: str,
    station_code: str,
    timeout_seconds: float = 20.0,
) -> float | None:
    """Fetch current `wethr_high` using WU logic and return Celsius value."""

    native = fetch_current_high_native(
        api_key=api_key,
        station_code=station_code,
        timeout_seconds=timeout_seconds,
    )
    if native is None:
        return None

    units = _station_units(station_code)
    if units == "celsius":
        return native
    return (native - 32.0) * (5.0 / 9.0)


def all_station_codes() -> tuple[str, ...]:
    """Return all configured station codes for broad recommendation runs."""

    return station_codes()


def station_is_us(station_code: str) -> bool:
    """Determine whether a station is treated as US for model scheduling."""

    units = station_units_by_code().get(station_code, "").lower()
    return units == "fahrenheit"


def model_run_schedule_for_station(station_code: str) -> dict[str, set[int]]:
    """Return the default run-hour schedule for a station type."""

    if station_is_us(station_code):
        return {model: set(hours) for model, hours in US_MODEL_RUN_SCHEDULE.items()}
    return {model: set(hours) for model, hours in INTERNATIONAL_MODEL_RUN_SCHEDULE.items()}


def _resolve_model_specs(
    station_code: str,
    *,
    models: Iterable[str] | str | None,
) -> tuple[ModelRunSpec, ...]:
    schedule = model_run_schedule_for_station(station_code)
    normalized_models = _normalize_model_input(models)
    if normalized_models is None:
        selected = tuple(schedule.keys())
    else:
        selected = normalized_models

    specs: list[ModelRunSpec] = []
    for model in selected:
        run_hours = schedule.get(model, set())
        api_model = "HRRR" if model == "HRRR_PREV" else model
        specs.append(
            ModelRunSpec(
                key=model,
                api_model=api_model,
                run_hours_utc=frozenset(run_hours),
            )
        )
    return tuple(specs)


def _normalize_model_input(models: Iterable[str] | str | None) -> tuple[str, ...] | None:
    if models is None:
        return None

    if isinstance(models, str):
        raw_items = models.split(",")
    else:
        raw_items = list(models)

    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        model = str(raw).strip().upper()
        if not model or model in seen:
            continue
        if model not in SUPPORTED_FORECAST_MODELS:
            raise ValueError(
                f"Unsupported forecast model '{model}'. Supported: {sorted(SUPPORTED_FORECAST_MODELS)}"
            )
        normalized.append(model)
        seen.add(model)

    if not normalized:
        return None
    return tuple(normalized)


def _coerce_forecast_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("forecasts", "data", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        if "model" in payload and "valid_time" in payload:
            return [payload]
    return []


def _resolve_local_date(
    value: str | date | None,
    station_tz: ZoneInfo,
    now_utc: datetime,
) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        return date.fromisoformat(value)
    return now_utc.astimezone(station_tz).date()


def _utc_window_for_local_day(target_day: date, station_tz: ZoneInfo) -> tuple[str, str]:
    start_local = datetime.combine(target_day, time.min, tzinfo=station_tz)
    end_local = start_local + timedelta(days=1)
    return _iso_z(start_local.astimezone(UTC)), _iso_z(end_local.astimezone(UTC))


def _station_timezone(station_code: str) -> ZoneInfo:
    tz_map = station_timezones_by_code()
    timezone_name = tz_map.get(station_code) or EXTRA_STATION_TIMEZONES.get(station_code)
    if not timezone_name:
        raise ValueError(f"Missing timezone mapping for station {station_code}")
    return ZoneInfo(timezone_name)


def _station_units(station_code: str) -> str:
    return station_units_by_code().get(station_code, "celsius").lower()


def _temperature_native(row: Mapping[str, Any], units: str) -> float | None:
    if units == "fahrenheit":
        temp_f = _to_float(row.get("temperature_f"))
        if temp_f is not None:
            return temp_f
        temp_c = _to_float(row.get("temperature_c"))
        if temp_c is None:
            return None
        return (temp_c * (9.0 / 5.0)) + 32.0

    temp_c = _to_float(row.get("temperature_c"))
    if temp_c is not None:
        return temp_c

    temp_f = _to_float(row.get("temperature_f"))
    if temp_f is None:
        return None
    return (temp_f - 32.0) * (5.0 / 9.0)


def _parse_datetime_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None

    parse_candidates = (
        lambda: datetime.fromisoformat(raw.replace("Z", "+00:00")),
        lambda: datetime.strptime(raw, "%Y-%m-%d %H:%M:%S"),
        lambda: datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S"),
    )
    for parse in parse_candidates:
        try:
            dt = parse()
            break
        except ValueError:
            dt = None
    if dt is None:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _to_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _weighted_mean(values: Iterable[float], weights: Iterable[float]) -> float | None:
    value_list = [float(value) for value in values]
    weight_list = [float(weight) for weight in weights]
    if not value_list:
        return None
    if len(value_list) != len(weight_list):
        raise ValueError("values and weights must have equal length")
    total = sum(weight_list)
    if total <= 0:
        return sum(value_list) / len(value_list)
    return sum(value * weight for value, weight in zip(value_list, weight_list)) / total


def _f_to_native(value_f: float, *, station_units: str) -> float:
    units = station_units.strip().lower()
    if units == "fahrenheit":
        return value_f
    if units == "celsius":
        return value_f * (5.0 / 9.0)
    return value_f


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _interval_signed_error(*, prediction: float, observation: float, half_step: float) -> float:
    lower = observation - half_step
    upper = observation + half_step
    if prediction < lower:
        return prediction - lower
    if prediction > upper:
        return prediction - upper
    return 0.0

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

from weather_bot.wethr.stations import station_timezones_by_code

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


@dataclass(frozen=True, slots=True)
class ModelHigh:
    """Maximum remaining-day temperature for one model run."""

    model: str
    run_time_utc: str
    high_c: float


@dataclass(frozen=True, slots=True)
class EntryBucketRecommendation:
    """Recommendation payload for first-entry bucket selection."""

    station_code: str
    station_timezone: str
    target_local_date: str
    as_of_utc: str
    current_high_c: float | None
    recommended_bucket_c: int | None
    expected_high_c: float | None
    model_highs: tuple[ModelHigh, ...]
    models_missing: tuple[str, ...]
    bucket_probabilities: tuple[tuple[int, float], ...]


def recommend_entry_bucket_from_api(
    *,
    api_key: str,
    station_code: str,
    target_local_date: str | date | None = None,
    as_of_utc: datetime | None = None,
    models: Iterable[str] = ENTRY_MODELS_00Z,
    sigma_c: float = 0.9,
    forecasts_url: str = DEFAULT_WETHR_FORECASTS_URL,
    timeout_seconds: float = 20.0,
) -> EntryBucketRecommendation:
    """Fetch forecasts for one station/day and compute entry bucket recommendation."""

    station_tz = _station_timezone(station_code)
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
    current_high_c = fetch_current_high_c(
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
        current_high_c=current_high_c,
    )


def recommend_for_focus_stations(
    *,
    api_key: str,
    target_local_date: str | date | None = None,
    as_of_utc: datetime | None = None,
    models: Iterable[str] = ENTRY_MODELS_00Z,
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
    models: Iterable[str] = ENTRY_MODELS_00Z,
    sigma_c: float = 0.9,
    current_high_c: float | None = None,
) -> EntryBucketRecommendation:
    """Build recommendation from forecast rows already fetched from API."""

    station_tz = _station_timezone(station_code)
    target_day = _resolve_local_date(target_local_date, station_tz, as_of_utc)
    model_list = tuple(model.strip().upper() for model in models if model.strip())
    as_of = _to_utc_datetime(as_of_utc)

    per_model: dict[str, tuple[datetime, float]] = {}
    for row in forecast_rows:
        model = str(row.get("model", "")).strip().upper()
        if model not in model_list:
            continue

        run_time_utc = _parse_datetime_utc(row.get("run_time"))
        valid_time_utc = _parse_datetime_utc(row.get("valid_time"))
        if run_time_utc is None or valid_time_utc is None:
            continue
        if run_time_utc.hour != 0:
            continue
        if valid_time_utc < as_of:
            continue
        if valid_time_utc.astimezone(station_tz).date() != target_day:
            continue

        temp_c = _temperature_c(row)
        if temp_c is None:
            continue

        current = per_model.get(model)
        if current is None or run_time_utc > current[0]:
            per_model[model] = (run_time_utc, temp_c)
            continue
        if run_time_utc == current[0] and temp_c > current[1]:
            per_model[model] = (run_time_utc, temp_c)

    model_highs: list[ModelHigh] = []
    for model in model_list:
        value = per_model.get(model)
        if value is None:
            continue
        run_time_utc, high_c = value
        model_highs.append(
            ModelHigh(
                model=model,
                run_time_utc=_iso_z(run_time_utc),
                high_c=high_c,
            )
        )

    missing = tuple(model for model in model_list if model not in per_model)
    highs = [item.high_c for item in model_highs]
    bucket_probs = estimate_bucket_probabilities(highs, sigma_c=sigma_c)
    bucket_probs = apply_current_high_floor(bucket_probs, current_high_c=current_high_c)
    recommended_bucket = bucket_probs[0][0] if bucket_probs else None
    expected_high = sum(highs) / len(highs) if highs else None
    if expected_high is not None and current_high_c is not None:
        expected_high = max(expected_high, current_high_c)

    return EntryBucketRecommendation(
        station_code=station_code,
        station_timezone=str(station_tz),
        target_local_date=target_day.isoformat(),
        as_of_utc=_iso_z(as_of),
        current_high_c=current_high_c,
        recommended_bucket_c=recommended_bucket,
        expected_high_c=expected_high,
        model_highs=tuple(model_highs),
        models_missing=missing,
        bucket_probabilities=bucket_probs,
    )


def estimate_bucket_probabilities(
    highs_c: Iterable[float],
    *,
    sigma_c: float = 0.9,
    pad_buckets: int = 2,
) -> tuple[tuple[int, float], ...]:
    """Estimate integer-bucket probabilities from per-model high samples."""

    samples = [float(value) for value in highs_c]
    if not samples:
        return ()
    if sigma_c <= 0:
        raise ValueError("sigma_c must be positive")

    bucket_min = math.floor(min(samples)) - pad_buckets
    bucket_max = math.ceil(max(samples)) + pad_buckets
    raw_scores: dict[int, float] = {}

    for bucket in range(bucket_min, bucket_max + 1):
        score = 0.0
        for sample in samples:
            z = (bucket - sample) / sigma_c
            score += math.exp(-0.5 * z * z)
        raw_scores[bucket] = score / len(samples)

    total = sum(raw_scores.values())
    if total == 0:
        return ()

    probs = tuple((bucket, score / total) for bucket, score in raw_scores.items())
    return tuple(sorted(probs, key=lambda item: item[1], reverse=True))


def apply_current_high_floor(
    bucket_probabilities: Iterable[tuple[int, float]],
    *,
    current_high_c: float | None,
) -> tuple[tuple[int, float], ...]:
    """Remove buckets below current high and renormalize probabilities."""

    probs = tuple(bucket_probabilities)
    if current_high_c is None:
        return probs

    floor_bucket = math.ceil(current_high_c)
    filtered = tuple((bucket, prob) for bucket, prob in probs if bucket >= floor_bucket)
    if not filtered:
        return ((floor_bucket, 1.0),)

    total = sum(prob for _, prob in filtered)
    if total <= 0:
        return ((floor_bucket, 1.0),)

    renormalized = tuple((bucket, prob / total) for bucket, prob in filtered)
    return tuple(sorted(renormalized, key=lambda item: item[1], reverse=True))


def fetch_current_high_c(
    *,
    api_key: str,
    station_code: str,
    timeout_seconds: float = 20.0,
) -> float | None:
    """Fetch current `wethr_high` using WU logic and return Celsius value."""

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

    snapshot = snapshots[0]
    if snapshot.units.lower() == "celsius":
        return snapshot.value
    return (snapshot.value - 32.0) * (5.0 / 9.0)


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
    timezone_name = tz_map.get(station_code)
    if not timezone_name:
        raise ValueError(f"Missing timezone mapping for station {station_code}")
    return ZoneInfo(timezone_name)


def _temperature_c(row: Mapping[str, Any]) -> float | None:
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


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

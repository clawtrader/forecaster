from __future__ import annotations

import json
from datetime import UTC, datetime

from weather_bot.wethr.entry_bucket import (
    US_MODEL_RUN_SCHEDULE,
    apply_current_high_floor,
    build_entry_bucket_recommendation_from_rows,
    compute_interval_error_metrics,
    effective_probability_sigma,
    estimate_bucket_probabilities,
    fetch_current_high_c,
    fetch_forecasts,
    metar_interval_half_step_native,
    model_run_schedule_for_station,
    observed_high_interval,
)
from weather_bot.wethr.high_notifications import CurrentStationHigh


def test_estimate_bucket_probabilities_prefers_modal_bucket() -> None:
    probs = estimate_bucket_probabilities([10.1, 10.2, 9.9, 10.0], sigma_c=0.6)

    assert probs
    assert probs[0][0] == 10
    assert abs(sum(prob for _, prob in probs) - 1.0) < 1e-9


def test_metar_interval_helpers_for_paris_station() -> None:
    half_step = metar_interval_half_step_native(station_code="LFPG", station_units="celsius")
    assert abs(half_step - 0.5) < 1e-9

    low, high = observed_high_interval(
        observed_high=17.0,
        station_code="LFPG",
        station_units="celsius",
    )
    assert abs(low - 16.5) < 1e-9
    assert abs(high - 17.5) < 1e-9


def test_compute_interval_error_metrics_uses_interval_deadzone() -> None:
    metrics = compute_interval_error_metrics(
        predicted_highs=(17.2, 17.8, 15.0),
        observed_highs=(17.0, 17.0, 17.0),
        station_code="LFPG",
        station_units="celsius",
    )

    assert metrics.count == 3
    assert round(metrics.mae, 6) == round((0.0 + 0.3 + 1.5) / 3.0, 6)
    assert round(metrics.bias, 6) == round((0.0 + 0.3 - 1.5) / 3.0, 6)
    assert round(metrics.rmse, 6) == round(((0.0**2 + 0.3**2 + 1.5**2) / 3.0) ** 0.5, 6)


def test_effective_probability_sigma_applies_paris_floor() -> None:
    sigma_c = effective_probability_sigma(
        station_code="LFPG",
        sigma_native=0.5,
        station_units="celsius",
    )
    assert 0.98 < sigma_c < 0.99
    assert 1.76 < (sigma_c * (9.0 / 5.0)) < 1.78

    sigma_other = effective_probability_sigma(
        station_code="EGLC",
        sigma_native=0.5,
        station_units="celsius",
    )
    assert sigma_other == 0.5


def test_build_entry_bucket_recommendation_filters_to_00z_and_remaining_hours() -> None:
    rows = [
        {
            "model": "GEFS",
            "run_time": "2026-03-06T00:00:00Z",
            "valid_time": "2026-03-06T12:00:00Z",
            "temperature_c": 10.2,
        },
        {
            "model": "GEFS",
            "run_time": "2026-03-06T12:00:00Z",
            "valid_time": "2026-03-06T15:00:00Z",
            "temperature_c": 14.0,
        },
        {
            "model": "ECMWF-IFS",
            "run_time": "2026-03-06T00:00:00Z",
            "valid_time": "2026-03-06T13:00:00Z",
            "temperature_f": 50.0,
        },
        {
            "model": "ICON",
            "run_time": "2026-03-06T00:00:00Z",
            "valid_time": "2026-03-06T09:00:00Z",
            "temperature_c": 9.0,
        },
        {
            "model": "ICON",
            "run_time": "2026-03-06T00:00:00Z",
            "valid_time": "2026-03-06T11:00:00Z",
            "temperature_c": 10.4,
        },
        {
            "model": "UKMO",
            "run_time": "2026-03-06T00:00:00Z",
            "valid_time": "2026-03-06T16:00:00Z",
            "temperature_c": 10.3,
        },
        {
            "model": "ARPEGE",
            "run_time": "2026-03-06T00:00:00Z",
            "valid_time": "2026-03-07T01:00:00Z",
            "temperature_c": 12.0,
        },
    ]
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="EGLC",
        forecast_rows=rows,
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
    )

    assert recommendation.station_units == "celsius"
    assert recommendation.recommended_bucket == 10
    assert len(recommendation.model_highs) == 4
    assert {item.model for item in recommendation.model_highs} == {
        "GEFS",
        "ECMWF-IFS",
        "ICON",
        "UKMO",
    }
    assert "GEM-GDPS" in recommendation.models_missing
    assert "JMA" in recommendation.models_missing
    assert "ARPEGE" in recommendation.models_missing


def test_fetch_forecasts_accepts_wrapped_forecast_payload(monkeypatch) -> None:
    class DummyResponse:
        def __init__(self, body: dict[str, object]) -> None:
            self._body = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> DummyResponse:
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

    def fake_urlopen(request, timeout):  # noqa: ANN001
        assert "location_name=EGLC" in request.full_url
        assert timeout == 20.0
        return DummyResponse(
            {
                "forecasts": [
                    {
                        "model": "ICON",
                        "location_name": "EGLC",
                        "run_time": "2026-03-06T00:00:00Z",
                        "valid_time": "2026-03-06T12:00:00Z",
                        "temperature_c": 11.0,
                    }
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    rows = fetch_forecasts(
        api_key="test-key",
        station_code="EGLC",
        start_valid_time="2026-03-06T00:00:00Z",
        end_valid_time="2026-03-07T00:00:00Z",
    )

    assert len(rows) == 1
    assert rows[0]["model"] == "ICON"


def test_current_high_floor_removes_buckets_below_high() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="EGLC",
        forecast_rows=[
            {
                "model": "GEFS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 10.2,
            },
            {
                "model": "ECMWF-IFS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 10.8,
            },
        ],
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        current_high=10.6,
    )

    assert recommendation.current_high == 10.6
    assert recommendation.current_high_interval_low == 10.6
    assert recommendation.current_high_interval_high == 10.6
    assert recommendation.recommended_bucket is not None
    assert recommendation.recommended_bucket >= 11
    assert all(bucket >= 11 for bucket, _ in recommendation.bucket_probabilities)


def test_paris_recommendation_sets_interval_metadata_for_current_high() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="LFPG",
        forecast_rows=[
            {
                "model": "ICON",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 10.8,
            },
            {
                "model": "UKMO",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 10.2,
            },
        ],
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        current_high=10.0,
        models="ICON,UKMO",
        sigma_c=0.5,
    )

    assert recommendation.current_high_interval_low == 9.5
    assert recommendation.current_high_interval_high == 10.5
    assert recommendation.sigma_effective is not None
    assert recommendation.sigma_effective > 0.5


def test_paris_recommendation_uses_model_bias_and_skill_calibration() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="LFPG",
        forecast_rows=[
            {
                "model": "ICON",
                "run_time": "2026-03-08T00:00:00Z",
                "valid_time": "2026-03-08T13:00:00Z",
                "temperature_c": 16.4,
            },
            {
                "model": "UKMO",
                "run_time": "2026-03-08T00:00:00Z",
                "valid_time": "2026-03-08T13:00:00Z",
                "temperature_c": 17.1,
            },
            {
                "model": "ARPEGE",
                "run_time": "2026-03-08T00:00:00Z",
                "valid_time": "2026-03-08T13:00:00Z",
                "temperature_c": 16.9,
            },
            {
                "model": "GEFS",
                "run_time": "2026-03-08T00:00:00Z",
                "valid_time": "2026-03-08T13:00:00Z",
                "temperature_c": 17.8,
            },
            {
                "model": "ECMWF-IFS",
                "run_time": "2026-03-08T00:00:00Z",
                "valid_time": "2026-03-08T13:00:00Z",
                "temperature_c": 17.1,
            },
        ],
        target_local_date="2026-03-08",
        as_of_utc=datetime(2026, 3, 8, 12, 0, tzinfo=UTC),
        models="ICON,UKMO,ARPEGE,GEFS,ECMWF-IFS",
        current_high=12.0,
        sigma_c=0.9,
    )

    # Raw mean is 17.06C; calibrated blend is lower after warm-bias correction.
    assert recommendation.expected_high is not None
    assert abs(recommendation.expected_high - 16.60) < 0.02
    assert recommendation.recommended_bucket in {16, 17}
    assert recommendation.bucket_probabilities[0][0] in {16, 17}


def test_apply_current_high_floor_falls_back_to_floor_bucket_when_empty() -> None:
    probs = apply_current_high_floor(((9, 0.6), (10, 0.4)), current_high=11.2)

    assert probs == ((12, 1.0),)


def test_fetch_current_high_c_converts_fahrenheit_snapshot(monkeypatch) -> None:
    def fake_fetch_current_station_highs(**_kwargs):  # noqa: ANN001
        return [
            CurrentStationHigh(
                station_code="KATL",
                local_date="2026-03-06",
                logic="wu",
                units="fahrenheit",
                value=68.0,
                time_of_high_utc="2026-03-06T17:00:00Z",
            )
        ]

    monkeypatch.setattr(
        "weather_bot.wethr.high_notifications.fetch_current_station_highs",
        fake_fetch_current_station_highs,
    )

    current_high_c = fetch_current_high_c(api_key="test-key", station_code="KATL")

    assert current_high_c is not None
    assert abs(current_high_c - 20.0) < 1e-6


def test_us_station_uses_us_model_schedule_and_run_hours() -> None:
    schedule = model_run_schedule_for_station("KATL")
    assert schedule == {model: set(hours) for model, hours in US_MODEL_RUN_SCHEDULE.items()}

    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="KATL",
        forecast_rows=[
            {
                "model": "HRRR",
                "run_time": "2026-03-06T12:00:00Z",
                "valid_time": "2026-03-06T19:00:00Z",
                "temperature_f": 75.0,
            },
            {
                "model": "HRRR",
                "run_time": "2026-03-06T13:00:00Z",
                "valid_time": "2026-03-06T20:00:00Z",
                "temperature_f": 76.0,
            },
        ],
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 11, 0, tzinfo=UTC),
    )

    assert {item.model for item in recommendation.model_highs} == {"HRRR", "HRRR_PREV"}
    assert recommendation.station_units == "fahrenheit"
    highs_by_model = {item.model: item.high for item in recommendation.model_highs}
    assert highs_by_model["HRRR"] > highs_by_model["HRRR_PREV"]


def test_us_recommendation_applies_floor_in_fahrenheit_units() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="KATL",
        forecast_rows=[
            {
                "model": "GEFS",
                "run_time": "2026-03-06T06:00:00Z",
                "valid_time": "2026-03-06T18:00:00Z",
                "temperature_f": 74.8,
            },
            {
                "model": "ECMWF-IFS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T18:00:00Z",
                "temperature_f": 75.1,
            },
        ],
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        current_high=75.4,
    )

    assert recommendation.station_units == "fahrenheit"
    assert recommendation.recommended_bucket is not None
    assert recommendation.recommended_bucket >= 76
    assert all(bucket >= 76 for bucket, _ in recommendation.bucket_probabilities)


def test_explicit_models_string_filters_forecast_selection() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="EGLC",
        forecast_rows=[
            {
                "model": "GEFS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 10.0,
            },
            {
                "model": "ICON",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 13.0,
            },
        ],
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        models="GEFS",
    )

    assert [item.model for item in recommendation.model_highs] == ["GEFS"]
    assert recommendation.models_missing == ()


def test_explicit_models_reject_unsupported_model() -> None:
    try:
        build_entry_bucket_recommendation_from_rows(
            station_code="EGLC",
            forecast_rows=[],
            target_local_date="2026-03-06",
            as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
            models="NOT-A-MODEL",
        )
    except ValueError as exc:
        assert "Unsupported forecast model" in str(exc)
    else:
        raise AssertionError("Expected ValueError for unsupported model")


def test_nzwn_timezone_fallback_allows_recommendation_build() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="NZWN",
        forecast_rows=[
            {
                "model": "UKMO",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T14:00:00Z",
                "temperature_c": 18.0,
            },
            {
                "model": "GEM-GDPS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T15:00:00Z",
                "temperature_c": 19.0,
            },
        ],
        target_local_date="2026-03-07",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        models="UKMO,GEM-GDPS",
    )

    assert recommendation.station_timezone == "Pacific/Auckland"
    assert recommendation.station_units == "celsius"

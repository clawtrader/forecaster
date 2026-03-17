from __future__ import annotations

import json
from datetime import UTC, datetime

from weather_bot.wethr.entry_bucket import (
    US_MODEL_RUN_SCHEDULE,
    apply_current_high_floor,
    build_entry_bucket_recommendation_from_rows,
    compute_interval_error_metrics,
    effective_probability_sigma,
    fetch_current_high_native,
    estimate_bucket_probabilities,
    fetch_current_high_c,
    fetch_forecasts,
    metar_interval_half_step_native,
    model_run_schedule_for_station,
    observed_high_interval,
    recommend_entry_bucket_from_api,
)
from weather_bot.wethr.high_notifications import CurrentStationHigh
from weather_bot.wethr.report_calibration import (
    load_station_report_calibrations,
    station_report_calibration,
)
from weather_bot.wethr.resolution_policy import station_resolution_policy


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


def test_report_calibrations_load_station_weights_and_biases() -> None:
    calibrations = load_station_report_calibrations()

    assert {"EGLC", "LFPG", "CYYZ", "NZWN", "LTAC", "KLGA"} <= set(calibrations)
    assert calibrations["CYYZ"].model_weights["GEM-HRDPS"] == 0.25
    assert calibrations["NZWN"].model_bias_offsets_f["ICON"] == -3.0
    assert calibrations["KLGA"].model_weights["HRRR"] == 0.28
    assert calibrations["KLGA"].settlement_rounding_c is False
    assert station_report_calibration("lfpg") is not None


def test_report_station_interval_only_applies_to_integer_observations() -> None:
    low, high = observed_high_interval(
        observed_high=17.0,
        station_code="EGLC",
        station_units="celsius",
    )
    assert (low, high) == (16.5, 17.5)

    low_decimal, high_decimal = observed_high_interval(
        observed_high=17.2,
        station_code="EGLC",
        station_units="celsius",
    )
    assert (low_decimal, high_decimal) == (17.2, 17.2)


def test_station_resolution_policy_marks_official_source_stations() -> None:
    assert station_resolution_policy("LFPG").current_high_strategy == "wethr_high"
    assert station_resolution_policy("NZWN").day_start_local_hour == 9
    assert station_resolution_policy("CYYZ").current_high_strategy == "observations_history"
    assert station_resolution_policy("LTAC").source_kind == "official_daily_max"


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
        models="GEFS,ECMWF-IFS,ICON,UKMO,ARPEGE,GEM-GDPS,JMA",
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


def test_default_model_selection_follows_station_report_recommendations() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="LTAC",
        forecast_rows=[
            {
                "model": "GEM-GDPS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 18.0,
            },
            {
                "model": "ICON",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 17.0,
            },
            {
                "model": "ARPEGE",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 16.0,
            },
            {
                "model": "ECMWF-IFS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 15.0,
            },
            {
                "model": "JMA",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 14.0,
            },
            {
                "model": "GEFS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 22.0,
            },
            {
                "model": "UKMO",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T12:00:00Z",
                "temperature_c": 21.0,
            },
        ],
        target_local_date="2026-03-15",
        as_of_utc=datetime(2026, 3, 15, 9, 0, tzinfo=UTC),
    )

    assert {item.model for item in recommendation.model_highs} == {
        "GEM-GDPS",
        "ICON",
        "ARPEGE",
        "ECMWF-IFS",
        "JMA",
    }
    assert "GEFS" not in recommendation.models_missing
    assert "UKMO" not in recommendation.models_missing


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


def test_future_date_recommendation_does_not_apply_current_day_high_floor(monkeypatch) -> None:
    def fake_fetch_forecasts(**_kwargs):  # noqa: ANN001
        return []

    def fail_fetch_current_high(**_kwargs):  # noqa: ANN001
        raise AssertionError("future-date forecast should not fetch current high")

    monkeypatch.setattr("weather_bot.wethr.entry_bucket.fetch_forecasts", fake_fetch_forecasts)
    monkeypatch.setattr("weather_bot.wethr.entry_bucket.fetch_current_high_native", fail_fetch_current_high)

    recommendation = recommend_entry_bucket_from_api(
        api_key="test-key",
        station_code="LFPG",
        target_local_date="2026-03-17",
        as_of_utc=datetime(2026, 3, 15, 23, 58, tzinfo=UTC),
    )

    assert recommendation.current_high is None
    assert recommendation.expected_high is None
    assert recommendation.bucket_probabilities == ()
    assert recommendation.recommended_bucket is None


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

    # Report-based weights and cooling bias offsets push LFPG below the raw mean.
    assert recommendation.expected_high is not None
    assert abs(recommendation.expected_high - 16.55) < 0.02
    assert recommendation.recommended_bucket in {16, 17}
    assert recommendation.bucket_probabilities[0][0] in {16, 17}


def test_report_calibration_rounds_international_models_in_celsius_settlement_space() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="EGLC",
        forecast_rows=[
            {
                "model": "ICON",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T12:00:00Z",
                "temperature_c": 10.8,
            },
        ],
        target_local_date="2026-03-06",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        models="ICON",
    )

    assert recommendation.expected_high == 11.0
    assert recommendation.recommended_bucket == 11


def test_klga_report_calibration_applies_us_weights_without_celsius_rounding() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="KLGA",
        forecast_rows=[
            {
                "model": "HRRR",
                "run_time": "2026-03-15T13:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_f": 76.0,
            },
            {
                "model": "LAV-MOS",
                "run_time": "2026-03-15T13:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_f": 77.0,
            },
            {
                "model": "ICON",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_f": 78.0,
            },
            {
                "model": "RAP",
                "run_time": "2026-03-15T12:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_f": 75.0,
            },
            {
                "model": "UKMO",
                "run_time": "2026-03-15T06:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_f": 82.0,
            },
        ],
        target_local_date="2026-03-15",
        as_of_utc=datetime(2026, 3, 15, 16, 0, tzinfo=UTC),
        models="HRRR,LAV-MOS,ICON,RAP,UKMO",
    )

    calibrated = {item.model: item for item in recommendation.calibrated_model_highs}

    assert round(calibrated["HRRR"].calibrated_high, 2) == 74.90
    assert round(calibrated["LAV-MOS"].calibrated_high, 2) == 75.70
    assert round(calibrated["ICON"].calibrated_high, 2) == 76.10
    assert round(calibrated["RAP"].calibrated_high, 2) == 73.70
    assert calibrated["UKMO"].weight == 0.0
    assert recommendation.expected_high is not None
    assert abs(recommendation.expected_high - 75.21) < 0.02


def test_toronto_json_exposes_calibrated_model_highs_used_for_pricing() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="CYYZ",
        forecast_rows=[
            {
                "model": "GEFS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 7.02,
            },
            {
                "model": "ECMWF-IFS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 7.6,
            },
            {
                "model": "ICON",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 5.3,
            },
            {
                "model": "GEM-GDPS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 8.3,
            },
            {
                "model": "GEM-HRDPS",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 6.8,
            },
            {
                "model": "JMA",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 7.2,
            },
            {
                "model": "UKMO",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 9.5,
            },
            {
                "model": "ARPEGE",
                "run_time": "2026-03-15T00:00:00Z",
                "valid_time": "2026-03-15T18:00:00Z",
                "temperature_c": 3.1,
            },
        ],
        target_local_date="2026-03-15",
        as_of_utc=datetime(2026, 3, 15, 16, 0, tzinfo=UTC),
    )

    calibrated = {item.model: item for item in recommendation.calibrated_model_highs}

    assert calibrated["ARPEGE"].calibrated_high == 3.0
    assert calibrated["GEM-HRDPS"].calibrated_high == 7.0
    assert calibrated["ICON"].calibrated_high == 4.0
    assert calibrated["GEM-GDPS"].calibrated_high == 8.0
    assert calibrated["UKMO"].calibrated_high == 9.0
    assert "GEFS" not in calibrated
    assert "JMA" not in calibrated
    assert abs(sum(item.weight for item in recommendation.calibrated_model_highs) - 1.0) < 1e-9
    assert recommendation.expected_high == 5.800000000000001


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
        "weather_bot.wethr.entry_bucket.fetch_current_station_highs",
        fake_fetch_current_station_highs,
    )

    current_high_c = fetch_current_high_c(api_key="test-key", station_code="KATL")

    assert current_high_c is not None
    assert abs(current_high_c - 20.0) < 1e-6


def test_official_source_station_current_high_uses_history_window(monkeypatch) -> None:
    class DummyResponse:
        def __init__(self, body: object) -> None:
            self._body = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> DummyResponse:
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

    def fake_urlopen(request, timeout):  # noqa: ANN001
        assert "station_code=NZWN" in request.full_url
        assert "start_time=2026-03-06T20%3A00%3A00Z" in request.full_url
        assert "end_time=2026-03-07T06%3A00%3A00Z" in request.full_url
        assert timeout == 20.0
        return DummyResponse(
            {
                "observations": [
                    {
                        "observation_time": "2026-03-06T19:30:00Z",
                        "temperature_display": 18,
                    },
                    {
                        "observation_time": "2026-03-06T21:00:00Z",
                        "temperature_display": 19,
                    },
                    {
                        "observation_time": "2026-03-07T04:00:00Z",
                        "temperature_display": 21,
                    },
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    current_high = fetch_current_high_native(
        api_key="test-key",
        station_code="NZWN",
        target_local_date="2026-03-07",
        as_of_utc=datetime(2026, 3, 7, 6, 0, tzinfo=UTC),
    )

    assert current_high == 21.0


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
    schedule = model_run_schedule_for_station("CYYZ")
    assert schedule["GEM-HRDPS"] == {0}

    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="NZWN",
        forecast_rows=[
            {
                "model": "UKMO",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T21:00:00Z",
                "temperature_c": 18.0,
            },
            {
                "model": "GEM-GDPS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T22:00:00Z",
                "temperature_c": 19.0,
            },
        ],
        target_local_date="2026-03-07",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        models="UKMO,GEM-GDPS",
    )

    assert recommendation.station_timezone == "Pacific/Auckland"
    assert recommendation.station_units == "celsius"
    assert recommendation.expected_high == 18.0
    assert recommendation.recommended_bucket == 18


def test_nzwn_recommendation_uses_9am_to_9am_policy_window() -> None:
    recommendation = build_entry_bucket_recommendation_from_rows(
        station_code="NZWN",
        forecast_rows=[
            {
                "model": "UKMO",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T19:00:00Z",
                "temperature_c": 17.0,
            },
            {
                "model": "UKMO",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-06T22:00:00Z",
                "temperature_c": 18.0,
            },
            {
                "model": "GEM-GDPS",
                "run_time": "2026-03-06T00:00:00Z",
                "valid_time": "2026-03-07T18:30:00Z",
                "temperature_c": 19.0,
            },
        ],
        target_local_date="2026-03-07",
        as_of_utc=datetime(2026, 3, 6, 10, 0, tzinfo=UTC),
        models="UKMO,GEM-GDPS",
    )

    assert recommendation.station_timezone == "Pacific/Auckland"
    assert [item.model for item in recommendation.model_highs] == ["UKMO", "GEM-GDPS"]
    assert recommendation.expected_high == 18.0

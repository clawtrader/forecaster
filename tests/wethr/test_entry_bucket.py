from __future__ import annotations

import json
from datetime import UTC, datetime

from weather_bot.wethr.entry_bucket import (
    apply_current_high_floor,
    build_entry_bucket_recommendation_from_rows,
    estimate_bucket_probabilities,
    fetch_current_high_c,
    fetch_forecasts,
)
from weather_bot.wethr.high_notifications import CurrentStationHigh


def test_estimate_bucket_probabilities_prefers_modal_bucket() -> None:
    probs = estimate_bucket_probabilities([10.1, 10.2, 9.9, 10.0], sigma_c=0.6)

    assert probs
    assert probs[0][0] == 10
    assert abs(sum(prob for _, prob in probs) - 1.0) < 1e-9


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

    assert recommendation.recommended_bucket_c == 10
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
        current_high_c=10.6,
    )

    assert recommendation.current_high_c == 10.6
    assert recommendation.recommended_bucket_c is not None
    assert recommendation.recommended_bucket_c >= 11
    assert all(bucket >= 11 for bucket, _ in recommendation.bucket_probabilities)


def test_apply_current_high_floor_falls_back_to_floor_bucket_when_empty() -> None:
    probs = apply_current_high_floor(((9, 0.6), (10, 0.4)), current_high_c=11.2)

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

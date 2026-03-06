from __future__ import annotations

import json

from weather_bot.wethr.high_notifications import (
    StationHighTracker,
    fetch_current_station_highs,
    parse_sse_lines,
)


def test_parse_sse_lines_parses_event_frame() -> None:
    lines = [
        "id: 101",
        "event: new_high",
        'data: {"station_code":"KATL"}',
        "",
    ]

    events = list(parse_sse_lines(lines))

    assert len(events) == 1
    assert events[0].event == "new_high"
    assert events[0].event_id == "101"
    assert events[0].data == '{"station_code":"KATL"}'


def test_station_high_tracker_emits_only_increasing_new_high() -> None:
    tracker = StationHighTracker(station_units={"EGLC": "celsius"}, logics=("wu",))

    first_payload = {
        "station_code": "EGLC",
        "logic": "wu",
        "value_c": 14,
        "observation_time_utc": "2026-03-07T12:00:00Z",
        "local_date": "2026-03-07",
        "id": "1",
        "timestamp": "2026-03-07T12:00:05Z",
    }
    second_payload_same = {
        "station_code": "EGLC",
        "logic": "wu",
        "value_c": 14,
        "observation_time_utc": "2026-03-07T12:05:00Z",
        "local_date": "2026-03-07",
        "id": "2",
        "timestamp": "2026-03-07T12:05:05Z",
    }
    third_payload_higher = {
        "station_code": "EGLC",
        "logic": "wu",
        "value_c": 15,
        "observation_time_utc": "2026-03-07T12:10:00Z",
        "local_date": "2026-03-07",
        "id": "3",
        "timestamp": "2026-03-07T12:10:05Z",
    }

    first_updates = tracker.consume_push_event("new_high", first_payload)
    second_updates = tracker.consume_push_event("new_high", second_payload_same)
    third_updates = tracker.consume_push_event("new_high", third_payload_higher)

    assert len(first_updates) == 1
    assert first_updates[0].value == 14.0
    assert first_updates[0].previous_value is None

    assert second_updates == []

    assert len(third_updates) == 1
    assert third_updates[0].previous_value == 14.0
    assert third_updates[0].value == 15.0


def test_observation_updates_track_both_logics() -> None:
    tracker = StationHighTracker(station_units={"KATL": "fahrenheit"}, logics=("wu", "nws"))

    payload = {
        "station_code": "KATL",
        "local_date": "2026-03-07",
        "observation_time_utc": "2026-03-07T18:00:00Z",
        "id": "15",
        "timestamp": "2026-03-07T18:00:01Z",
        "wethr_high": {
            "wu": {"value_f": 74, "value_c": 23, "time_utc": "2026-03-07T17:55:00Z"},
            "nws": {"value_f": 75, "value_c": 24, "time_utc": "2026-03-07T17:56:00Z"},
        },
    }

    updates = tracker.consume_push_event("observation", payload)

    assert len(updates) == 2
    assert {update.logic for update in updates} == {"wu", "nws"}
    assert {update.value for update in updates} == {74.0, 75.0}
    assert all(update.units == "fahrenheit" for update in updates)


def test_seed_high_sets_startup_baseline() -> None:
    tracker = StationHighTracker(station_units={"EGLC": "celsius"}, logics=("wu",))

    seeded = tracker.seed_high(
        station_code="EGLC",
        local_date="2026-03-07",
        logic="wu",
        units="celsius",
        value=16,
        time_of_high_utc="2026-03-07T14:40:00Z",
    )
    duplicate = tracker.seed_high(
        station_code="EGLC",
        local_date="2026-03-07",
        logic="wu",
        units="celsius",
        value=16,
        time_of_high_utc="2026-03-07T14:45:00Z",
    )

    assert seeded is not None
    assert seeded.source_event == "startup_snapshot"
    assert seeded.value == 16.0
    assert duplicate is None


def test_fetch_current_station_highs_reads_observations_api(monkeypatch) -> None:
    class DummyResponse:
        def __init__(self, body: dict[str, object]) -> None:
            self._body = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> DummyResponse:
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

    def fake_urlopen(request, timeout):
        assert "mode=wethr_high" in request.full_url
        assert "logic=wu" in request.full_url
        assert timeout == 20.0
        return DummyResponse(
            {
                "station_code": "EGLC",
                "date": "2026-03-07",
                "wethr_high": 17,
                "time_of_high_utc": "2026-03-07T15:00:00Z",
                "calculation_logic": "wu",
                "units": "celsius",
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    snapshots = fetch_current_station_highs(
        api_key="test-key",
        stations=("EGLC",),
        logic="wu",
    )

    assert len(snapshots) == 1
    assert snapshots[0].station_code == "EGLC"
    assert snapshots[0].value == 17.0
    assert snapshots[0].units == "celsius"
    assert snapshots[0].logic == "wu"

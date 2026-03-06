"""Realtime Wethr push processing focused on station high updates."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping
from urllib.parse import urlencode

DEFAULT_WETHR_STREAM_URL = "https://wethr.net:3443/api/v2/stream"
DEFAULT_WETHR_OBSERVATIONS_URL = "https://wethr.net/api/v2/observations.php"
_VALID_LOGICS = frozenset({"wu", "nws"})


@dataclass(frozen=True, slots=True)
class ServerSentEvent:
    """Parsed Server-Sent Event frame."""

    event: str
    data: str
    event_id: str | None = None
    retry_ms: int | None = None


@dataclass(frozen=True, slots=True)
class HighUpdate:
    """Represents a station high change for a logic/day key."""

    station_code: str
    local_date: str
    logic: str
    units: str
    value: float
    previous_value: float | None
    observation_time_utc: str | None
    source_event: str
    source_event_id: str | None
    source_timestamp_utc: str | None


@dataclass(frozen=True, slots=True)
class CurrentStationHigh:
    """Current high snapshot for one station from observations API."""

    station_code: str
    local_date: str
    logic: str
    units: str
    value: float
    time_of_high_utc: str | None = None


class WethrPushStream:
    """Simple SSE client for Wethr push API."""

    def __init__(
        self,
        api_key: str,
        stations: Iterable[str],
        *,
        base_url: str = DEFAULT_WETHR_STREAM_URL,
        timeout_seconds: float = 90.0,
        last_event_id: str | None = None,
    ) -> None:
        self.api_key = api_key
        self.stations = tuple(stations)
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.last_event_id = last_event_id

    def build_url(self) -> str:
        params = {
            "stations": ",".join(self.stations),
            "api_key": self.api_key,
        }
        if self.last_event_id:
            params["last_event_id"] = self.last_event_id
        return f"{self.base_url}?{urlencode(params)}"

    def iter_events(self) -> Iterator[ServerSentEvent]:
        """Open an SSE stream and yield frames until the connection closes."""

        request = urllib.request.Request(
            self.build_url(),
            headers={"Accept": "text/event-stream", "Cache-Control": "no-cache"},
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
            lines = (line.decode("utf-8", errors="replace").rstrip("\r\n") for line in response)
            yield from parse_sse_lines(lines)


class StationHighTracker:
    """Tracks running daily highs for each station and logic key."""

    def __init__(
        self,
        *,
        station_units: Mapping[str, str] | None = None,
        logics: Iterable[str] = ("wu",),
    ) -> None:
        self._station_units = {code: unit for code, unit in (station_units or {}).items()}
        self._logics = _normalize_logics(logics)
        self._highs: dict[tuple[str, str, str], float] = {}

    def consume_push_event(self, event_name: str, payload: Mapping[str, Any]) -> list[HighUpdate]:
        """Consume a Wethr push payload and return any new high updates."""

        station_code = _get_str(payload, "station_code")
        if not station_code:
            return []

        local_date = self._resolve_local_date(payload)
        source_event_id = _get_str(payload, "id")
        source_timestamp = _get_str(payload, "timestamp")

        event = event_name.strip().lower()
        if event == "new_high":
            return self._consume_new_high(
                station_code,
                local_date,
                payload,
                source_event_id=source_event_id,
                source_timestamp=source_timestamp,
            )

        if event == "observation":
            return self._consume_observation(
                station_code,
                local_date,
                payload,
                source_event_id=source_event_id,
                source_timestamp=source_timestamp,
            )

        if event in {"dsm", "cli"}:
            return self._consume_official_report(
                station_code,
                local_date,
                payload,
                source_event=event,
                source_event_id=source_event_id,
                source_timestamp=source_timestamp,
            )

        return []

    def get_daily_high(self, station_code: str, local_date: str, logic: str = "wu") -> float | None:
        """Return the tracked high value for one station/day/logic key."""

        return self._highs.get((station_code, local_date, logic.lower()))

    def seed_high(
        self,
        station_code: str,
        local_date: str,
        logic: str,
        units: str,
        value: float,
        *,
        time_of_high_utc: str | None = None,
        source_event: str = "startup_snapshot",
    ) -> HighUpdate | None:
        """Seed a known station/day high and return update if it advances state."""

        return self._register_high(
            station_code=station_code,
            local_date=local_date,
            logic=logic.lower(),
            units=units,
            value=value,
            observation_time_utc=time_of_high_utc,
            source_event=source_event,
            source_event_id=None,
            source_timestamp=None,
        )

    def _consume_new_high(
        self,
        station_code: str,
        local_date: str,
        payload: Mapping[str, Any],
        *,
        source_event_id: str | None,
        source_timestamp: str | None,
    ) -> list[HighUpdate]:
        logic = _get_str(payload, "logic", default="wu").lower()
        if logic not in self._logics:
            return []

        parsed = self._extract_native_value(
            station_code,
            value_f=payload.get("value_f"),
            value_c=payload.get("value_c"),
        )
        if parsed is None:
            return []

        value, units = parsed
        observation_time_utc = _get_str(payload, "observation_time_utc")
        update = self._register_high(
            station_code,
            local_date,
            logic,
            units,
            value,
            observation_time_utc,
            source_event="new_high",
            source_event_id=source_event_id,
            source_timestamp=source_timestamp,
        )
        return [update] if update else []

    def _consume_observation(
        self,
        station_code: str,
        local_date: str,
        payload: Mapping[str, Any],
        *,
        source_event_id: str | None,
        source_timestamp: str | None,
    ) -> list[HighUpdate]:
        high_block = payload.get("wethr_high")
        if not isinstance(high_block, Mapping):
            return []

        updates: list[HighUpdate] = []
        for logic in self._logics:
            logic_block = high_block.get(logic)
            if not isinstance(logic_block, Mapping):
                continue

            parsed = self._extract_native_value(
                station_code,
                value_f=logic_block.get("value_f"),
                value_c=logic_block.get("value_c"),
            )
            if parsed is None:
                continue

            value, units = parsed
            observation_time_utc = _get_str(logic_block, "time_utc") or _get_str(
                payload, "observation_time_utc"
            )
            update = self._register_high(
                station_code,
                local_date,
                logic,
                units,
                value,
                observation_time_utc,
                source_event="observation",
                source_event_id=source_event_id,
                source_timestamp=source_timestamp,
            )
            if update:
                updates.append(update)

        return updates

    def _consume_official_report(
        self,
        station_code: str,
        local_date: str,
        payload: Mapping[str, Any],
        *,
        source_event: str,
        source_event_id: str | None,
        source_timestamp: str | None,
    ) -> list[HighUpdate]:
        parsed = self._extract_native_value(
            station_code,
            value_f=payload.get("high_f"),
            value_c=payload.get("high_c"),
        )
        if parsed is None:
            return []

        value, units = parsed
        observation_time_utc = _get_str(payload, "high_time_utc")

        updates: list[HighUpdate] = []
        for logic in self._logics:
            update = self._register_high(
                station_code,
                local_date,
                logic,
                units,
                value,
                observation_time_utc,
                source_event=source_event,
                source_event_id=source_event_id,
                source_timestamp=source_timestamp,
            )
            if update:
                updates.append(update)

        return updates

    def _resolve_local_date(self, payload: Mapping[str, Any]) -> str:
        for date_field in ("local_date", "for_date"):
            date_value = _get_str(payload, date_field)
            if date_value:
                return date_value

        for time_field in ("observation_time_utc", "timestamp"):
            date_from_time = _iso_date_from_timestamp(_get_str(payload, time_field))
            if date_from_time:
                return date_from_time

        return datetime.now(timezone.utc).date().isoformat()

    def _extract_native_value(
        self,
        station_code: str,
        *,
        value_f: Any,
        value_c: Any,
    ) -> tuple[float, str] | None:
        native_units = self._station_units.get(station_code, _default_units(station_code)).lower()
        if native_units == "celsius":
            preferred, fallback = value_c, value_f
            preferred_units, fallback_units = "celsius", "fahrenheit"
        else:
            preferred, fallback = value_f, value_c
            preferred_units, fallback_units = "fahrenheit", "celsius"

        preferred_value = _to_float(preferred)
        if preferred_value is not None:
            return preferred_value, preferred_units

        fallback_value = _to_float(fallback)
        if fallback_value is not None:
            return fallback_value, fallback_units

        return None

    def _register_high(
        self,
        station_code: str,
        local_date: str,
        logic: str,
        units: str,
        value: float,
        observation_time_utc: str | None,
        *,
        source_event: str,
        source_event_id: str | None,
        source_timestamp: str | None,
    ) -> HighUpdate | None:
        key = (station_code, local_date, logic)
        previous = self._highs.get(key)
        if previous is not None and value <= previous:
            return None

        self._highs[key] = value
        return HighUpdate(
            station_code=station_code,
            local_date=local_date,
            logic=logic,
            units=units,
            value=value,
            previous_value=previous,
            observation_time_utc=observation_time_utc,
            source_event=source_event,
            source_event_id=source_event_id,
            source_timestamp_utc=source_timestamp,
        )


class WethrHighNotificationService:
    """Reconnect-capable high update service backed by Wethr SSE stream."""

    def __init__(
        self,
        api_key: str,
        stations: Iterable[str],
        *,
        logics: Iterable[str] = ("wu",),
        station_units: Mapping[str, str] | None = None,
        stream: WethrPushStream | None = None,
        reconnect_delay_seconds: float = 3.0,
    ) -> None:
        self.logics = _normalize_logics(logics)
        self.stream = stream or WethrPushStream(api_key=api_key, stations=stations)
        self.tracker = StationHighTracker(station_units=station_units, logics=self.logics)
        self.reconnect_delay_seconds = reconnect_delay_seconds

    def startup_high_updates(self) -> list[HighUpdate]:
        """Fetch and seed current station highs from observations API."""

        updates: list[HighUpdate] = []
        for logic in self.logics:
            snapshots = fetch_current_station_highs(
                api_key=self.stream.api_key,
                stations=self.stream.stations,
                logic=logic,
            )
            for snapshot in snapshots:
                update = self.tracker.seed_high(
                    station_code=snapshot.station_code,
                    local_date=snapshot.local_date,
                    logic=snapshot.logic,
                    units=snapshot.units,
                    value=snapshot.value,
                    time_of_high_utc=snapshot.time_of_high_utc,
                )
                if update:
                    updates.append(update)
        return updates

    def run(
        self,
        on_high_update: Callable[[HighUpdate], None],
        *,
        emit_startup_highs: bool = False,
        on_push_event: Callable[[str, Mapping[str, Any], str | None], None] | None = None,
    ) -> None:
        """Run forever, invoking callback for each new station high."""

        if emit_startup_highs:
            for update in self.startup_high_updates():
                on_high_update(update)

        while True:
            try:
                for event in self.stream.iter_events():
                    if event.event_id:
                        self.stream.last_event_id = event.event_id

                    payload = _json_object(event.data)
                    if payload is None:
                        continue

                    payload_id = _get_str(payload, "id")
                    resolved_event_id = event.event_id or (payload_id or None)
                    if on_push_event is not None:
                        on_push_event(event.event, payload, resolved_event_id)

                    updates = self.tracker.consume_push_event(event.event, payload)
                    for update in updates:
                        on_high_update(update)

                    if payload_id:
                        self.stream.last_event_id = payload_id
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
                time.sleep(self.reconnect_delay_seconds)


def fetch_current_station_highs(
    api_key: str,
    stations: Iterable[str],
    *,
    logic: str = "wu",
    timeout_seconds: float = 20.0,
    base_url: str = DEFAULT_WETHR_OBSERVATIONS_URL,
) -> list[CurrentStationHigh]:
    """Fetch current wethr_high snapshot for each station using requested logic."""

    normalized_logic = logic.strip().lower()
    if normalized_logic not in _VALID_LOGICS:
        raise ValueError(f"Invalid logic '{logic}'. Expected one of: {sorted(_VALID_LOGICS)}")

    snapshots: list[CurrentStationHigh] = []
    for station_code in stations:
        snapshot = _fetch_current_station_high(
            api_key=api_key,
            station_code=station_code,
            logic=normalized_logic,
            timeout_seconds=timeout_seconds,
            base_url=base_url,
        )
        if snapshot:
            snapshots.append(snapshot)

    return snapshots


def _fetch_current_station_high(
    *,
    api_key: str,
    station_code: str,
    logic: str,
    timeout_seconds: float,
    base_url: str,
) -> CurrentStationHigh | None:
    params = urlencode(
        {
            "station_code": station_code,
            "mode": "wethr_high",
            "logic": logic,
        }
    )
    url = f"{base_url}?{params}"
    request = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if not isinstance(payload, dict):
        return None

    value = _to_float(payload.get("wethr_high"))
    if value is None:
        return None

    resolved_station = _get_str(payload, "station_code", default=station_code)
    local_date = _get_str(payload, "date")
    if not local_date:
        local_date = datetime.now(timezone.utc).date().isoformat()

    units = _get_str(payload, "units", default=_default_units(resolved_station))
    time_of_high = _get_str(payload, "time_of_high_utc")

    return CurrentStationHigh(
        station_code=resolved_station,
        local_date=local_date,
        logic=logic,
        units=units,
        value=value,
        time_of_high_utc=time_of_high or None,
    )


def parse_sse_lines(lines: Iterable[str]) -> Iterator[ServerSentEvent]:
    """Parse SSE protocol lines into event frames."""

    event_name = "message"
    data_parts: list[str] = []
    event_id: str | None = None
    retry_ms: int | None = None

    def flush() -> ServerSentEvent | None:
        nonlocal event_name, data_parts, event_id, retry_ms
        if not data_parts and event_name == "message" and event_id is None and retry_ms is None:
            return None

        event = ServerSentEvent(
            event=event_name or "message",
            data="\n".join(data_parts),
            event_id=event_id,
            retry_ms=retry_ms,
        )
        event_name = "message"
        data_parts = []
        event_id = None
        retry_ms = None
        return event

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            event = flush()
            if event is not None:
                yield event
            continue

        if line.startswith(":"):
            continue

        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]

        if field == "event":
            event_name = value
        elif field == "data":
            data_parts.append(value)
        elif field == "id":
            event_id = value
        elif field == "retry":
            retry_value = _to_int(value)
            if retry_value is not None:
                retry_ms = retry_value

    event = flush()
    if event is not None:
        yield event


def _json_object(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict):
        return payload
    return None


def _normalize_logics(logics: Iterable[str]) -> tuple[str, ...]:
    normalized = tuple(logic.strip().lower() for logic in logics if logic.strip())
    valid = tuple(logic for logic in normalized if logic in _VALID_LOGICS)
    return valid or ("wu",)


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _default_units(station_code: str) -> str:
    if station_code.startswith("K"):
        return "fahrenheit"
    return "celsius"


def _iso_date_from_timestamp(value: str | None) -> str | None:
    if not value:
        return None

    parsed_value = value.strip()
    if not parsed_value:
        return None

    try:
        dt = datetime.fromisoformat(parsed_value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.strptime(parsed_value, "%Y-%m-%d %H:%M:%S")
            dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.date().isoformat()


def _get_str(payload: Mapping[str, Any], key: str, default: str = "") -> str:
    value = payload.get(key)
    if value is None:
        return default
    return str(value)

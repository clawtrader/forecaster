"""Station catalog used for Polymarket weather market integrations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class StationReference:
    """Reference metadata for a market station code."""

    market_name: str
    station_code: str
    region: str
    country: str
    units: str
    timezone: str = ""
    note: str = ""


POLYMARKET_STATIONS: Final[tuple[StationReference, ...]] = (
    StationReference("Atlanta", "KATL", "GA", "USA", "fahrenheit", timezone="America/New_York"),
    StationReference(
        "Chicago (O'Hare)", "KORD", "IL", "USA", "fahrenheit", timezone="America/Chicago"
    ),
    StationReference(
        "Dallas Love Field", "KDAL", "TX", "USA", "fahrenheit", timezone="America/Chicago"
    ),
    StationReference("LaGuardia", "KLGA", "NY", "USA", "fahrenheit", timezone="America/New_York"),
    StationReference("Miami", "KMIA", "FL", "USA", "fahrenheit", timezone="America/New_York"),
    StationReference("Seattle", "KSEA", "WA", "USA", "fahrenheit", timezone="America/Los_Angeles"),
    StationReference(
        "London",
        "EGLC",
        "",
        "United Kingdom",
        "celsius",
        timezone="Europe/London",
    ),
    StationReference(
        "Buenos Aires",
        "SAEZ",
        "",
        "Argentina",
        "celsius",
        timezone="America/Argentina/Buenos_Aires",
    ),
    StationReference(
        "Toronto",
        "CYYZ",
        "",
        "Canada",
        "celsius",
        timezone="America/Toronto",
    ),
    StationReference(
        "Seoul",
        "RKSI",
        "",
        "South Korea",
        "celsius",
        timezone="Asia/Seoul",
    ),
    StationReference(
        "Sao Paulo",
        "SBGR",
        "",
        "Brazil",
        "celsius",
        timezone="America/Sao_Paulo",
    ),
    StationReference(
        "Paris",
        "LFPG",
        "",
        "France",
        "celsius",
        timezone="Europe/Paris",
    ),
    StationReference(
        "Ankara",
        "LTAC",
        "",
        "Turkey",
        "celsius",
        timezone="Europe/Istanbul",
    ),
    StationReference(
        "Lucknow",
        "VILK",
        "",
        "India",
        "celsius",
        timezone="Asia/Kolkata",
    ),
    StationReference(
        "Munich",
        "EDDM",
        "",
        "Germany",
        "celsius",
        timezone="Europe/Berlin",
    ),
)


def station_codes() -> tuple[str, ...]:
    """Return the station codes as an ordered tuple for stream subscription."""

    return tuple(station.station_code for station in POLYMARKET_STATIONS)


def station_units_by_code() -> dict[str, str]:
    """Return native unit mapping keyed by station code."""

    return {station.station_code: station.units for station in POLYMARKET_STATIONS}


def station_timezones_by_code() -> dict[str, str]:
    """Return timezone mapping keyed by station code where available."""

    return {
        station.station_code: station.timezone
        for station in POLYMARKET_STATIONS
        if station.timezone
    }

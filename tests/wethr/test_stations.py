from pathlib import Path

from weather_bot.wethr.stations import (
    station_codes,
    station_timezones_by_code,
    station_units_by_code,
)


def test_station_codes_include_required_markets() -> None:
    codes = set(station_codes())
    required = {
        "KATL",
        "KORD",
        "KDAL",
        "KLGA",
        "KMIA",
        "KSEA",
        "LTAC",
        "SAEZ",
        "LFPG",
        "SBGR",
        "RKSI",
        "CYYZ",
        "VILK",
        "EDDM",
        "EGLC",
    }

    assert required.issubset(codes)


def test_units_mapping_is_expected_for_us_and_international() -> None:
    units = station_units_by_code()

    assert units["KATL"] == "fahrenheit"
    assert units["KLGA"] == "fahrenheit"
    assert units["EGLC"] == "celsius"
    assert units["SAEZ"] == "celsius"
    assert units["RKSI"] == "celsius"


def test_timezone_mapping_includes_updated_international_codes() -> None:
    timezones = station_timezones_by_code()

    assert timezones["KATL"] == "America/New_York"
    assert timezones["KORD"] == "America/Chicago"
    assert timezones["KSEA"] == "America/Los_Angeles"
    assert timezones["EGLC"] == "Europe/London"
    assert timezones["SAEZ"] == "America/Argentina/Buenos_Aires"
    assert timezones["RKSI"] == "Asia/Seoul"
    assert timezones["VILK"] == "Asia/Kolkata"
    assert timezones["EDDM"] == "Europe/Berlin"


def test_station_codes_match_reference_yaml() -> None:
    yaml_path = Path("docs/polymarket_station_reference.yaml")
    lines = yaml_path.read_text(encoding="utf-8").splitlines()

    in_stations = False
    yaml_codes: set[str] = set()
    for raw_line in lines:
        line = raw_line.strip()
        if line == "stations:":
            in_stations = True
            continue
        if line == "resolution_examples:":
            break
        if in_stations and line.startswith("station_code:"):
            yaml_codes.add(line.split(":", 1)[1].strip())

    assert yaml_codes == set(station_codes())

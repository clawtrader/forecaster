"""Load station calibration guidance from local markdown reports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from weather_bot.wethr.stations import station_units_by_code

REPORT_SUFFIX = "_report.md"
WEIGHT_TABLE_HEADER = "| Model | Suggested Weight |"
BIAS_TABLE_HEADER = "| Model | Bias Offset To Apply |"
MODEL_ROW_RE = re.compile(r"^\|\s*([A-Z0-9-]+)\s*\|\s*([^|]+?)\s*\|$")
NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


@dataclass(frozen=True, slots=True)
class StationReportCalibration:
    """Parsed station-level blend and bias guidance from a markdown report."""

    station_code: str
    report_path: str
    model_weights: dict[str, float]
    model_bias_offsets_f: dict[str, float]
    settlement_rounding_c: bool = True
    metar_interval_half_step_c: float = 0.5


@lru_cache(maxsize=1)
def load_station_report_calibrations() -> dict[str, StationReportCalibration]:
    """Return report-derived calibrations keyed by station code."""

    calibrations: dict[str, StationReportCalibration] = {}
    for report_dir in _default_report_dirs():
        if not report_dir.is_dir():
            continue
        for path in sorted(report_dir.glob(f"*{REPORT_SUFFIX}")):
            calibration = _parse_report_file(path)
            if calibration is None:
                continue
            calibrations[calibration.station_code] = calibration
    return calibrations


def station_report_calibration(station_code: str) -> StationReportCalibration | None:
    """Return report-derived calibration for one station, if present."""

    return load_station_report_calibrations().get(station_code.strip().upper())


def _default_report_dirs() -> tuple[Path, ...]:
    repo_root = Path(__file__).resolve().parents[3]
    return (
        repo_root / "international_reports",
        repo_root / "us_station_reports",
    )


def _parse_report_file(path: Path) -> StationReportCalibration | None:
    station_code = path.stem[: -len("_report")].upper()
    lines = path.read_text(encoding="utf-8").splitlines()
    model_weights = _parse_model_table(lines, WEIGHT_TABLE_HEADER)
    model_bias_offsets_f = _parse_bias_table(lines)
    if not model_weights and not model_bias_offsets_f:
        return None
    station_units = station_units_by_code().get(station_code, "celsius").lower()
    return StationReportCalibration(
        station_code=station_code,
        report_path=str(path),
        model_weights=model_weights,
        model_bias_offsets_f=model_bias_offsets_f,
        settlement_rounding_c=(station_units == "celsius"),
        metar_interval_half_step_c=0.5 if station_units == "celsius" else 0.0,
    )


def _parse_model_table(lines: list[str], header: str) -> dict[str, float]:
    rows = _extract_table_rows(lines, header)
    parsed: dict[str, float] = {}
    for row in rows:
        match = MODEL_ROW_RE.match(row)
        if not match:
            continue
        model, raw_value = match.groups()
        try:
            parsed[model.strip().upper()] = float(raw_value.strip())
        except ValueError:
            continue
    return parsed


def _parse_bias_table(lines: list[str]) -> dict[str, float]:
    rows = _extract_table_rows(lines, BIAS_TABLE_HEADER)
    parsed: dict[str, float] = {}
    for row in rows:
        match = MODEL_ROW_RE.match(row)
        if not match:
            continue
        model, raw_value = match.groups()
        midpoint = _range_midpoint(raw_value)
        if midpoint is None:
            continue
        parsed[model.strip().upper()] = midpoint
    return parsed


def _extract_table_rows(lines: list[str], header: str) -> list[str]:
    for index, line in enumerate(lines):
        if line.strip() != header:
            continue
        rows: list[str] = []
        for row in lines[index + 2 :]:
            stripped = row.strip()
            if not stripped.startswith("|"):
                break
            rows.append(stripped)
        return rows
    return []


def _range_midpoint(value: str) -> float | None:
    numbers = [float(item) for item in NUMBER_RE.findall(value)]
    if not numbers:
        return None
    if len(numbers) == 1:
        return numbers[0]
    return sum(numbers[:2]) / 2.0

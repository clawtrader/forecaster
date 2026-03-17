"""Station-specific market resolution policy for forecast alignment."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StationResolutionPolicy:
    """Resolution-source and day-window rules for one station."""

    station_code: str
    source_kind: str
    docs_url: str
    day_start_local_hour: int = 0
    day_start_local_minute: int = 0
    current_high_strategy: str = "wethr_high"
    current_high_logic: str | None = "wu"
    notes: str = ""


_DEFAULT_POLICY = StationResolutionPolicy(
    station_code="*",
    source_kind="weather_underground",
    docs_url="https://wethr.net/edu/api-docs",
    day_start_local_hour=0,
    day_start_local_minute=0,
    current_high_strategy="wethr_high",
    current_high_logic="wu",
    notes="Default policy: WU/Polymarket logic uses local-time station day windows.",
)

_EXPLICIT_POLICIES: dict[str, StationResolutionPolicy] = {
    "LFPG": StationResolutionPolicy(
        station_code="LFPG",
        source_kind="weather_underground",
        docs_url="https://wethr.net/edu/market/paris",
        current_high_strategy="wethr_high",
        current_high_logic="wu",
        notes="Paris guide explicitly resolves from Weather Underground historical data in Celsius.",
    ),
    "NZWN": StationResolutionPolicy(
        station_code="NZWN",
        source_kind="official_daily_max",
        docs_url="https://wethr.net/edu/market/wellington",
        day_start_local_hour=9,
        current_high_strategy="observations_history",
        current_high_logic=None,
        notes="Wellington guide states the observation day runs from 9 AM to 9 AM local time.",
    ),
    "CYYZ": StationResolutionPolicy(
        station_code="CYYZ",
        source_kind="official_daily_max",
        docs_url="https://wethr.net/edu/market/toronto",
        current_high_strategy="observations_history",
        current_high_logic=None,
        notes="Toronto guide resolves from the official ECCC daily maximum in Celsius.",
    ),
    "LTAC": StationResolutionPolicy(
        station_code="LTAC",
        source_kind="official_daily_max",
        docs_url="https://wethr.net/edu/market/ankara",
        current_high_strategy="observations_history",
        current_high_logic=None,
        notes=(
            "Ankara guide resolves from official daily maximum data; no non-midnight offset is documented, "
            "so local calendar day is used."
        ),
    ),
}


def station_resolution_policy(station_code: str) -> StationResolutionPolicy:
    """Return station-specific resolution policy, falling back to the default."""

    code = station_code.strip().upper()
    policy = _EXPLICIT_POLICIES.get(code)
    if policy is not None:
        return policy
    return StationResolutionPolicy(
        station_code=code,
        source_kind=_DEFAULT_POLICY.source_kind,
        docs_url=_DEFAULT_POLICY.docs_url,
        day_start_local_hour=_DEFAULT_POLICY.day_start_local_hour,
        day_start_local_minute=_DEFAULT_POLICY.day_start_local_minute,
        current_high_strategy=_DEFAULT_POLICY.current_high_strategy,
        current_high_logic=_DEFAULT_POLICY.current_high_logic,
        notes=_DEFAULT_POLICY.notes,
    )


def station_resolution_policies() -> dict[str, StationResolutionPolicy]:
    """Return explicit station policies."""

    return dict(_EXPLICIT_POLICIES)

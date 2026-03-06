#!/usr/bin/env python3
"""Monitor Wethr push stream with reconnect and last_event_id replay."""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from weather_bot.wethr import WethrPushStream, fetch_current_station_highs, station_codes


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stations",
        default=",".join(station_codes()),
        help="Comma-separated station codes. Default: all configured station codes.",
    )
    parser.add_argument(
        "--logic",
        default="wu",
        choices=("wu", "nws", "all"),
        help="Filter high/low logic events. Default: wu.",
    )
    parser.add_argument(
        "--state-file",
        default="logs/wethr_last_event_id.txt",
        help="File path used to persist last_event_id for replay.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=90.0,
        help="Socket timeout for the stream connection.",
    )
    parser.add_argument(
        "--reconnect-delay-seconds",
        type=float,
        default=3.0,
        help="Delay before reconnect after disconnect/error.",
    )
    return parser.parse_args()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_last_event_id(state_file: Path) -> str | None:
    if not state_file.exists():
        return None
    raw = state_file.read_text(encoding="utf-8").strip()
    return raw or None


def save_last_event_id(state_file: Path, event_id: str) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(event_id, encoding="utf-8")


def parse_payload(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}
    if isinstance(payload, dict):
        return payload
    return {"raw": raw}


def should_print_event(event_name: str, payload: dict[str, Any], logic_filter: str) -> bool:
    if logic_filter == "all":
        return True
    event_logic = payload.get("logic")
    if event_name in {"new_high", "new_low"} and event_logic is not None:
        return str(event_logic).lower() == logic_filter
    return True


def format_event_line(event_name: str, payload: dict[str, Any], last_event_id: str | None) -> str:
    station = payload.get("station_code", "-")
    payload_id = payload.get("id", "-")
    if event_name == "connected":
        stations = payload.get("stations", "-")
        return f"{utc_now()} event=connected stations={stations} id={payload_id} replay_from={last_event_id}"
    if event_name == "heartbeat":
        return f"{utc_now()} event=heartbeat id={payload_id} replay_from={last_event_id}"
    if event_name in {"new_high", "new_low"}:
        return (
            f"{utc_now()} event={event_name} station={station} logic={payload.get('logic', '-')} "
            f"value_f={payload.get('value_f', '-')} value_c={payload.get('value_c', '-')} "
            f"prev_f={payload.get('prev_value_f', '-')} prev_c={payload.get('prev_value_c', '-')} "
            f"obs_utc={payload.get('observation_time_utc', '-')} id={payload_id}"
        )
    if event_name == "observation":
        return (
            f"{utc_now()} event=observation station={station} "
            f"temp_f={payload.get('temperature_fahrenheit', '-')} "
            f"temp_c={payload.get('temperature_celsius', '-')} "
            f"obs_utc={payload.get('observation_time_utc', '-')} id={payload_id}"
        )
    return f"{utc_now()} event={event_name} station={station} id={payload_id}"


def main() -> None:
    args = parse_args()
    api_key = os.environ.get("WETHR_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("WETHR_API_KEY is required (export it or load from .env first).")

    stations = tuple(code.strip().upper() for code in args.stations.split(",") if code.strip())
    state_file = Path(args.state_file)
    last_event_id = load_last_event_id(state_file)

    print(f"{utc_now()} monitor_start stations={','.join(stations)} logic_filter={args.logic}")
    if last_event_id:
        print(f"{utc_now()} resume_from last_event_id={last_event_id}")

    startup_logics = ("wu", "nws") if args.logic == "all" else (args.logic,)
    for startup_logic in startup_logics:
        try:
            snapshots = fetch_current_station_highs(
                api_key=api_key,
                stations=stations,
                logic=startup_logic,
            )
            for snapshot in snapshots:
                print(
                    f"{utc_now()} event=startup_high station={snapshot.station_code} "
                    f"logic={snapshot.logic} value={snapshot.value} {snapshot.units} "
                    f"date={snapshot.local_date} time_of_high_utc={snapshot.time_of_high_utc or '-'}"
                )
        except Exception as exc:
            print(
                f"{utc_now()} startup_high_error logic={startup_logic} "
                f"error={type(exc).__name__} message={exc}"
            )

    while True:
        stream = WethrPushStream(
            api_key=api_key,
            stations=stations,
            timeout_seconds=args.timeout_seconds,
            last_event_id=last_event_id,
        )
        print(f"{utc_now()} connecting url={stream.base_url} stations={','.join(stations)}")

        try:
            for event in stream.iter_events():
                payload = parse_payload(event.data)

                if event.event_id:
                    last_event_id = event.event_id
                    save_last_event_id(state_file, last_event_id)

                payload_id = payload.get("id")
                if payload_id is not None:
                    last_event_id = str(payload_id)
                    save_last_event_id(state_file, last_event_id)

                if should_print_event(event.event, payload, args.logic):
                    print(format_event_line(event.event, payload, last_event_id))
        except KeyboardInterrupt:
            print(f"{utc_now()} monitor_stop")
            break
        except Exception as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 409:
                last_event_id = None
                if state_file.exists():
                    state_file.unlink()
                print(f"{utc_now()} replay_reset reason=http_409_conflict")
            print(
                f"{utc_now()} disconnected error={type(exc).__name__} "
                f"message={exc} reconnect_in={args.reconnect_delay_seconds}s"
            )
            time.sleep(args.reconnect_delay_seconds)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta

import httpx


def _headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"}


def _default_window() -> tuple[str, str]:
    now = datetime.now(tz=UTC).replace(minute=0, second=0, microsecond=0)
    start = now.isoformat().replace("+00:00", "Z")
    end = (now + timedelta(hours=24)).isoformat().replace("+00:00", "Z")
    return start, end


def cmd_observations(args: argparse.Namespace) -> None:
    base = args.base_url.rstrip("/")
    url = f"{base}/observations.php"
    params = {"station_code": args.station, "mode": args.mode}
    if args.mode == "wethr_high" and not args.logic:
        raise SystemExit("--logic is required when --mode wethr_high (use: wu|nws)")
    if args.logic:
        params["logic"] = args.logic
    if args.obs_type:
        params["observation_type"] = args.obs_type
    if args.mode == "history":
        start, end = _default_window()
        params["start_time"] = args.start or start
        params["end_time"] = args.end or end

    with httpx.Client(timeout=20) as c:
        r = c.get(url, params=params, headers=_headers(args.api_key))
        r.raise_for_status()
        print(json.dumps(r.json(), indent=2, sort_keys=True))


def cmd_forecasts(args: argparse.Namespace) -> None:
    base = args.base_url.rstrip("/")
    url = f"{base}/forecasts.php"
    start, end = _default_window()
    params = {
        "location_name": args.station,
        "start_valid_time": args.start or start,
        "end_valid_time": args.end or end,
    }
    if args.model:
        params["model"] = args.model

    with httpx.Client(timeout=20) as c:
        r = c.get(url, params=params, headers=_headers(args.api_key))
        r.raise_for_status()
        payload = r.json()
        print(json.dumps(payload, indent=2, sort_keys=True))


def cmd_nws(args: argparse.Namespace) -> None:
    base = args.base_url.rstrip("/")
    url = f"{base}/nws_forecasts.php"
    params = {"station_code": args.station}
    if args.date:
        params["date"] = args.date
    if args.mode != "latest":
        params["mode"] = args.mode

    with httpx.Client(timeout=20) as c:
        r = c.get(url, params=params, headers=_headers(args.api_key))
        r.raise_for_status()
        print(json.dumps(r.json(), indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Probe Wethr API v2 endpoints")
    p.add_argument("--api-key", required=True)
    p.add_argument("--base-url", default="https://wethr.net/api/v2")

    sub = p.add_subparsers(dest="cmd", required=True)

    po = sub.add_parser("observations")
    po.add_argument("--station", required=True)
    po.add_argument("--mode", default="latest", choices=["latest", "wethr_high", "history"])
    po.add_argument("--logic", choices=["wu", "nws"])
    po.add_argument("--obs-type", dest="obs_type")
    po.add_argument("--start", default="")
    po.add_argument("--end", default="")
    po.set_defaults(func=cmd_observations)

    pf = sub.add_parser("forecasts")
    pf.add_argument("--station", required=True)
    pf.add_argument("--model", default="")
    pf.add_argument("--start", default="")
    pf.add_argument("--end", default="")
    pf.set_defaults(func=cmd_forecasts)

    pn = sub.add_parser("nws")
    pn.add_argument("--station", required=True)
    pn.add_argument("--date", default="")
    pn.add_argument("--mode", default="latest", choices=["latest", "history"])
    pn.set_defaults(func=cmd_nws)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

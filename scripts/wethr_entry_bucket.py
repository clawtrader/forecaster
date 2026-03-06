#!/usr/bin/env python3
"""Compute forecast-based entry bucket recommendations for weather markets."""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict

from weather_bot.wethr import (
    all_station_codes,
    recommend_entry_bucket_from_api,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stations",
        default=",".join(all_station_codes()),
        help="Comma-separated station codes. Default: all configured stations.",
    )
    parser.add_argument(
        "--models",
        default="",
        help="Optional comma-separated model list override. Example: GEFS,ECMWF-IFS,ICON",
    )
    parser.add_argument(
        "--date",
        default="",
        help="Target station-local date in YYYY-MM-DD. Default: each station local today.",
    )
    parser.add_argument(
        "--sigma-c",
        type=float,
        default=0.9,
        help="Smoothing width for bucket probability estimation in station-native units.",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=3,
        help="How many top buckets to print in text mode.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print full JSON payload instead of text summary.",
    )
    return parser.parse_args()


def _format_probability_pairs(top_items: list[tuple[int, float]], unit_label: str) -> str:
    return ", ".join(f"{bucket}{unit_label}={prob:.3f}" for bucket, prob in top_items) or "-"


def main() -> None:
    args = parse_args()
    api_key = os.environ.get("WETHR_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("WETHR_API_KEY is required (export it or source .env).")

    stations = tuple(code.strip().upper() for code in args.stations.split(",") if code.strip())
    models = tuple(model.strip().upper() for model in args.models.split(",") if model.strip()) or None
    target_date = args.date.strip() or None

    results = []
    for station in stations:
        recommendation = recommend_entry_bucket_from_api(
            api_key=api_key,
            station_code=station,
            target_local_date=target_date,
            models=models,
            sigma_c=args.sigma_c,
        )
        results.append(recommendation)

    if args.json:
        print(json.dumps([asdict(item) for item in results], indent=2, sort_keys=True))
        return

    for item in results:
        top_buckets = list(item.bucket_probabilities[: max(1, args.top_n)])
        unit_label = "F" if item.station_units == "fahrenheit" else "C"
        print(
            f"station={item.station_code} date={item.target_local_date} "
            f"units={item.station_units} current_high={item.current_high} "
            f"entry_bucket={item.recommended_bucket} expected_high={item.expected_high}"
        )
        print(f"  top_buckets: {_format_probability_pairs(top_buckets, unit_label)}")
        print(
            f"  models_used={len(item.model_highs)} models_missing={','.join(item.models_missing) or '-'}"
        )


if __name__ == "__main__":
    main()

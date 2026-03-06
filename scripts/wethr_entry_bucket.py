#!/usr/bin/env python3
"""Compute forecast-based entry bucket recommendations for weather markets."""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict

from weather_bot.wethr import (
    ENTRY_MODELS_00Z,
    FOCUS_ENTRY_STATIONS,
    recommend_entry_bucket_from_api,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stations",
        default=",".join(FOCUS_ENTRY_STATIONS),
        help="Comma-separated station codes. Default: EGLC,LFPG,EDDM",
    )
    parser.add_argument(
        "--models",
        default=",".join(ENTRY_MODELS_00Z),
        help="Comma-separated model names. Default: configured 00Z model set.",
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
        help="Smoothing width for bucket probability estimation in C degrees.",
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


def _format_probability_pairs(top_items: list[tuple[int, float]]) -> str:
    return ", ".join(f"{bucket}C={prob:.3f}" for bucket, prob in top_items) or "-"


def main() -> None:
    args = parse_args()
    api_key = os.environ.get("WETHR_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("WETHR_API_KEY is required (export it or source .env).")

    stations = tuple(code.strip().upper() for code in args.stations.split(",") if code.strip())
    models = tuple(model.strip().upper() for model in args.models.split(",") if model.strip())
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
        print(
            f"station={item.station_code} date={item.target_local_date} "
            f"current_high_c={item.current_high_c} "
            f"entry_bucket_c={item.recommended_bucket_c} expected_high_c={item.expected_high_c}"
        )
        print(f"  top_buckets: {_format_probability_pairs(top_buckets)}")
        print(
            f"  models_used={len(item.model_highs)} models_missing={','.join(item.models_missing) or '-'}"
        )


if __name__ == "__main__":
    main()

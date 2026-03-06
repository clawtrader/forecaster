#!/usr/bin/env python3
"""Dry-run scaffold for one-market pilot trading engine."""

from __future__ import annotations

import argparse
import asyncio
import os
from typing import Callable

from weather_bot.trading import (
    InMemoryAccountGateway,
    InMemoryMarketDataGateway,
    PilotEngineConfig,
    PilotTradingEngine,
    WeatherHighEvent,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market-id", required=True, help="Condition/market id label.")
    parser.add_argument("--station", required=True, help="Wethr station code (e.g., EGLC).")
    parser.add_argument(
        "--bucket-token",
        action="append",
        default=[],
        help="Bucket to token mapping in '<bucket>:<token_id>' format (repeatable).",
    )
    parser.add_argument(
        "--quote",
        action="append",
        default=[],
        help="Top-of-book quote in '<bucket>:<best_bid>:<best_ask>' format (repeatable).",
    )
    parser.add_argument(
        "--weather-high",
        action="append",
        default=[],
        help="Inject weather high update '<value>:<units>' (e.g. 17.4:celsius).",
    )
    parser.add_argument("--models", default="", help="Comma-separated forecast model override.")
    parser.add_argument("--target-date", default=None, help="Optional target local date YYYY-MM-DD.")
    parser.add_argument("--cycles", type=int, default=1, help="Number of engine cycles to run.")
    parser.add_argument("--poll-interval", type=float, default=2.0, help="Loop interval seconds.")
    parser.add_argument("--min-edge", type=float, default=0.06, help="Minimum edge threshold.")
    parser.add_argument("--order-size", type=float, default=5.0, help="Order size.")
    parser.add_argument(
        "--api-key-env",
        default="WETHR_API_KEY",
        help="Environment variable name containing Wethr API key.",
    )
    parser.add_argument(
        "--live-orders",
        action="store_true",
        help="Disable dry-run mode and call account gateway place/cancel methods.",
    )
    return parser.parse_args()


def parse_bucket_tokens(raw_items: list[str]) -> dict[int, str]:
    mappings: dict[int, str] = {}
    for raw in raw_items:
        bucket_str, token_id = raw.split(":", 1)
        mappings[int(bucket_str.strip())] = token_id.strip()
    return mappings


def parse_quotes(raw_items: list[str], bucket_tokens: dict[int, str]) -> dict[int, tuple[float, float]]:
    quotes: dict[int, tuple[float, float]] = {}
    for raw in raw_items:
        bucket_str, bid_str, ask_str = raw.split(":", 2)
        bucket = int(bucket_str.strip())
        if bucket not in bucket_tokens:
            raise ValueError(f"Quote bucket {bucket} is missing a token mapping.")
        quotes[bucket] = (float(bid_str), float(ask_str))
    return quotes


def parse_weather_highs(
    raw_items: list[str],
    *,
    station_code: str,
) -> list[WeatherHighEvent]:
    events: list[WeatherHighEvent] = []
    for raw in raw_items:
        value_str, units = raw.split(":", 1)
        events.append(
            WeatherHighEvent(
                station_code=station_code,
                value=float(value_str),
                units=units.strip().lower(),
                source="cli_injected",
            )
        )
    return events


async def run() -> None:
    args = parse_args()
    api_key = os.environ.get(args.api_key_env, "").strip()
    if not api_key:
        raise SystemExit(f"{args.api_key_env} is required.")

    bucket_tokens = parse_bucket_tokens(args.bucket_token)
    if not bucket_tokens:
        raise SystemExit("At least one --bucket-token mapping is required.")

    model_tuple = tuple(item.strip().upper() for item in args.models.split(",") if item.strip()) or None

    config = PilotEngineConfig(
        market_id=args.market_id,
        station_code=args.station.strip().upper(),
        wethr_api_key=api_key,
        bucket_token_ids=bucket_tokens,
        target_local_date=args.target_date,
        forecast_models=model_tuple,
        min_edge=args.min_edge,
        order_size=args.order_size,
        poll_interval_seconds=args.poll_interval,
        dry_run=not args.live_orders,
    )

    market_gateway = InMemoryMarketDataGateway()
    account_gateway = InMemoryAccountGateway()
    for bucket, (bid, ask) in parse_quotes(args.quote, bucket_tokens).items():
        token_id = bucket_tokens[bucket]
        market_gateway.set_quote(token_id=token_id, best_bid=bid, best_ask=ask)

    engine = PilotTradingEngine(
        config,
        market_gateway=market_gateway,
        account_gateway=account_gateway,
    )

    for event in parse_weather_highs(args.weather_high, station_code=config.station_code):
        engine.submit_weather_high(event)

    await engine.run(max_cycles=args.cycles)


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()

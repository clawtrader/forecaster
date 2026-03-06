#!/usr/bin/env python3
"""Run reactive mode for one market: Wethr new highs -> Polymarket rotation."""

from __future__ import annotations

import argparse
import asyncio
import os

from weather_bot.trading import PyClobExecutionGateway, ReactiveEngineConfig, ReactiveModeEngine


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--condition-id", required=True, help="Polymarket condition id.")
    parser.add_argument("--station", required=True, help="Wethr station code.")
    parser.add_argument(
        "--bucket-token",
        action="append",
        default=[],
        help="Bucket token mapping '<bucket>:<token_id>' (repeat).",
    )
    parser.add_argument(
        "--models",
        default="",
        help="Optional forecast model override, comma-separated.",
    )
    parser.add_argument("--target-date", default=None, help="Optional local target date YYYY-MM-DD.")
    parser.add_argument("--held-bucket", type=int, default=None, help="Current manually-held bucket.")
    parser.add_argument("--held-size", type=float, default=0.0, help="Current manually-held size.")
    parser.add_argument("--order-size", type=float, default=5.0, help="Buy size for bucket rotation.")
    parser.add_argument("--min-edge", type=float, default=0.03, help="Minimum edge to enter new bucket.")
    parser.add_argument(
        "--forecast-refresh-seconds",
        type=float,
        default=900.0,
        help="Periodic forecast refresh interval.",
    )
    parser.add_argument(
        "--logic",
        default="wu",
        choices=("wu", "nws"),
        help="Wethr logic for high tracking.",
    )
    parser.add_argument(
        "--log-market-events",
        action="store_true",
        help="Log parsed market WS events (bid/ask updates).",
    )
    parser.add_argument(
        "--log-user-events",
        action="store_true",
        help="Log parsed user WS fill events.",
    )
    parser.add_argument(
        "--log-push-events",
        action="store_true",
        help="Log Wethr push events (including observation/new_high heartbeat visibility).",
    )
    return parser.parse_args()


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is required.")
    return value


def _required_env_any(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    joined = ", ".join(names)
    raise SystemExit(f"One of [{joined}] is required.")


def _optional_env(*names: str) -> str | None:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _optional_int_env(default: int, *names: str) -> int:
    raw = _optional_env(*names)
    if raw is None:
        return default
    return int(raw)


def parse_bucket_tokens(raw_items: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for raw in raw_items:
        bucket_str, token_id = raw.split(":", 1)
        mapping[int(bucket_str.strip())] = token_id.strip()
    if not mapping:
        raise SystemExit("At least one --bucket-token entry is required.")
    return mapping


async def run() -> None:
    args = parse_args()

    wethr_api_key = _required_env("WETHR_API_KEY")
    poly_private_key = _required_env_any(
        "POLYMARKET_PRIVATE_KEY",
        "POLY_PRIVATE_KEY",
        "CLOB_PRIVATE_KEY",
    )
    poly_api_key = _optional_env("POLY_API_KEY", "CLOB_API_KEY")
    poly_api_secret = _optional_env("POLY_API_SECRET", "CLOB_API_SECRET")
    poly_api_passphrase = _optional_env("POLY_API_PASSPHRASE", "CLOB_API_PASSPHRASE")
    chain_id = _optional_int_env(137, "POLY_CHAIN_ID", "CLOB_CHAIN_ID")
    signature_type = _optional_int_env(0, "POLY_SIGNATURE_TYPE", "CLOB_SIGNATURE_TYPE")
    funder = _optional_env("POLY_FUNDER", "CLOB_FUNDER")
    clob_host = _optional_env("POLY_CLOB_HOST", "CLOB_HOST")
    market_ws_url = _optional_env("POLY_MARKET_WS_URL", "CLOB_MARKET_WS_URL")
    user_ws_url = _optional_env("POLY_USER_WS_URL", "CLOB_USER_WS_URL")

    supplied_count = sum(
        1 for item in (poly_api_key, poly_api_secret, poly_api_passphrase) if item is not None
    )
    if supplied_count not in (0, 3):
        raise SystemExit(
            "API creds must be all-or-none: POLY_API_KEY, POLY_API_SECRET, POLY_API_PASSPHRASE "
            "(or CLOB_API_KEY, CLOB_API_SECRET, CLOB_API_PASSPHRASE)."
        )

    bucket_tokens = parse_bucket_tokens(args.bucket_token)
    forecast_models = tuple(part.strip().upper() for part in args.models.split(",") if part.strip()) or None

    gateway = PyClobExecutionGateway(
        private_key=poly_private_key,
        api_key=poly_api_key,
        api_secret=poly_api_secret,
        api_passphrase=poly_api_passphrase,
        chain_id=chain_id,
        signature_type=signature_type,
        funder=funder,
        host=clob_host or "https://clob.polymarket.com",
    )
    config = ReactiveEngineConfig(
        condition_id=args.condition_id.strip(),
        station_code=args.station.strip().upper(),
        wethr_api_key=wethr_api_key,
        bucket_token_ids=bucket_tokens,
        held_bucket=args.held_bucket,
        held_size=args.held_size,
        order_size=args.order_size,
        min_edge=args.min_edge,
        target_local_date=args.target_date,
        forecast_models=forecast_models,
        logic=args.logic,
        forecast_refresh_seconds=args.forecast_refresh_seconds,
        market_ws_url=market_ws_url or "wss://ws-subscriptions-clob.polymarket.com/ws/market",
        user_ws_url=user_ws_url or "wss://ws-subscriptions-clob.polymarket.com/ws/user",
        log_market_events=args.log_market_events,
        log_user_events=args.log_user_events,
        log_push_events=args.log_push_events,
    )
    engine = ReactiveModeEngine(config, execution_gateway=gateway)
    await engine.run_forever()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()

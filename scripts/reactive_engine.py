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
    parser.add_argument(
        "--order-size",
        type=float,
        default=5.0,
        help="Default buy size (shares) for bucket rotation when --buy-size-seq is not set.",
    )
    parser.add_argument(
        "--buy-size-seq",
        default="",
        help=(
            "Optional comma-separated buy sizes (shares) for successive rotations. "
            "Example: 10,15 (first rotation=10, second+=15)."
        ),
    )
    parser.add_argument(
        "--buy-mode",
        default="limit",
        choices=("limit", "market"),
        help="Buy execution mode for rebalance entries.",
    )
    parser.add_argument(
        "--rebalance-mode",
        default="sell_first",
        choices=("sell_first", "buy_first"),
        help="Whether to sell invalidated bucket first or buy target first.",
    )
    parser.add_argument(
        "--market-buy-amount-usd",
        type=float,
        default=None,
        help=(
            "Optional fixed USDC notional for market buys. "
            "If set, overrides share-derived notional in market buy mode."
        ),
    )
    parser.add_argument(
        "--market-buy-order-type",
        default="FAK",
        choices=("FOK", "FAK"),
        help="Order type for market buys (used only when --buy-mode market).",
    )
    parser.add_argument(
        "--market-sell-order-type",
        default="FOK",
        choices=("FOK", "FAK"),
        help="Order type for market sells when exiting invalidated buckets.",
    )
    parser.add_argument("--min-edge", type=float, default=0.03, help="Minimum edge to enter new bucket.")
    parser.add_argument(
        "--forecast-refresh-seconds",
        type=float,
        default=900.0,
        help="Periodic forecast refresh interval.",
    )
    parser.add_argument(
        "--logics",
        default="wu,nws",
        help="Comma-separated Wethr logics for high tracking (default: wu,nws).",
    )
    parser.add_argument(
        "--logic",
        default=None,
        choices=("wu", "nws"),
        help="Deprecated alias for single-logic mode.",
    )
    parser.add_argument(
        "--trigger-sources",
        default="new_high,observation",
        help=(
            "Comma-separated Wethr push event sources that trigger rebalance. "
            "Default: new_high,observation. Example: new_high,observation"
        ),
    )
    parser.add_argument(
        "--high-poll-seconds",
        type=float,
        default=20.0,
        help="Fallback poll interval (seconds) for wethr_high checks; 0 disables polling.",
    )
    parser.add_argument(
        "--allow-selling",
        action="store_true",
        help="Allow exiting invalidated buckets (default is buy-only, no sells).",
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


def parse_buy_size_sequence(raw: str) -> tuple[float, ...] | None:
    if not raw.strip():
        return None
    values: list[float] = []
    for part in raw.split(","):
        value_raw = part.strip()
        if not value_raw:
            continue
        try:
            value = float(value_raw)
        except ValueError as exc:
            raise SystemExit(f"Invalid buy size '{value_raw}' in --buy-size-seq.") from exc
        if value <= 0:
            raise SystemExit("--buy-size-seq values must be positive.")
        values.append(value)
    return tuple(values) or None


def parse_trigger_sources(raw: str) -> tuple[str, ...]:
    allowed = {"new_high", "observation", "dsm", "cli"}
    parsed: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        source = part.strip().lower()
        if not source or source in seen:
            continue
        if source not in allowed:
            raise SystemExit(
                f"Invalid trigger source '{source}'. Allowed: {sorted(allowed)}"
            )
        parsed.append(source)
        seen.add(source)
    if not parsed:
        raise SystemExit("At least one trigger source is required.")
    return tuple(parsed)


def parse_logics(raw: str) -> tuple[str, ...]:
    allowed = {"wu", "nws"}
    parsed: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        logic = part.strip().lower()
        if not logic or logic in seen:
            continue
        if logic not in allowed:
            raise SystemExit(f"Invalid logic '{logic}'. Allowed: {sorted(allowed)}")
        parsed.append(logic)
        seen.add(logic)
    if not parsed:
        raise SystemExit("At least one logic is required.")
    return tuple(parsed)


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
    buy_size_sequence = parse_buy_size_sequence(args.buy_size_seq)
    trigger_sources = parse_trigger_sources(args.trigger_sources)
    logics = parse_logics(args.logic or args.logics)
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
        buy_size_sequence=buy_size_sequence,
        buy_mode=args.buy_mode,
        rebalance_mode=args.rebalance_mode,
        market_buy_amount_usd=args.market_buy_amount_usd,
        market_buy_order_type=args.market_buy_order_type,
        market_sell_order_type=args.market_sell_order_type,
        min_edge=args.min_edge,
        target_local_date=args.target_date,
        forecast_models=forecast_models,
        logics=logics,
        trigger_sources=trigger_sources,
        high_poll_seconds=args.high_poll_seconds,
        buy_only=not args.allow_selling,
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

#!/usr/bin/env python3
"""Run one native Polymarket fast-loop trading cycle."""

from __future__ import annotations

import argparse
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from weather_bot.trading import (
    FileFastLoopStateStore,
    FastLoopResult,
    PolymarketFastLoopConfig,
    PolymarketFastLoopEngine,
    PolymarketUserFillTracker,
    PyClobExecutionGateway,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Execute real trades.")
    parser.add_argument("--asset", default="BTC", choices=("BTC", "ETH", "SOL"))
    parser.add_argument("--window", default="5m", choices=("5m", "15m"))
    parser.add_argument("--entry-threshold", type=float, default=0.05)
    parser.add_argument("--min-momentum-pct", type=float, default=0.5)
    parser.add_argument("--max-position-usd", type=float, default=5.0)
    parser.add_argument("--lookback-minutes", type=int, default=5)
    parser.add_argument("--min-time-remaining", type=int, default=60)
    parser.add_argument("--max-spread-pct", type=float, default=0.10)
    parser.add_argument("--min-depth-usd", type=float, default=0.0)
    parser.add_argument("--daily-budget-usd", type=float, default=10.0)
    parser.add_argument("--trade-cooldown-seconds", type=int, default=60)
    parser.add_argument("--buy-mode", default="market", choices=("market", "limit"))
    parser.add_argument("--market-buy-order-type", default="FAK", choices=("FAK", "FOK"))
    parser.add_argument(
        "--take-profit-limit-sell",
        action="store_true",
        help="After a live market entry, immediately place a resting take-profit limit sell.",
    )
    parser.add_argument("--take-profit-price-delta", type=float, default=0.03)
    parser.add_argument(
        "--take-profit-aggressive",
        action="store_true",
        help="Price the take-profit sell more aggressively using the current bid/ask.",
    )
    parser.add_argument("--take-profit-price-step", type=float, default=0.01)
    parser.add_argument("--take-profit-post-only", action="store_true")
    parser.add_argument(
        "--disable-exit-on-reversal",
        action="store_true",
        help="Keep managing the take-profit order even if momentum flips.",
    )
    parser.add_argument("--exit-reversal-momentum-pct", type=float, default=0.05)
    parser.add_argument("--force-exit-seconds", type=int, default=30)
    parser.add_argument("--market-sell-order-type", default="FAK", choices=("FAK", "FOK"))
    parser.add_argument("--use-fair-value", action="store_true")
    parser.add_argument("--fair-value-min-edge", type=float, default=0.05)
    parser.add_argument("--annual-vol", type=float, default=0.55)
    parser.add_argument("--disable-volume-confidence", action="store_true")
    parser.add_argument(
        "--use-coingecko-confirmation",
        action="store_true",
        help="Use installed CoinGecko CLI as a slower confirmation feed.",
    )
    parser.add_argument("--coingecko-cli-bin", default="cg")
    parser.add_argument("--coingecko-refresh-seconds", type=int, default=300)
    parser.add_argument("--coingecko-min-momentum-pct", type=float, default=0.05)
    parser.add_argument("--coingecko-cache-path", default=".coingecko_fast_loop_prices.json")
    parser.add_argument("--state-path", default=".polymarket_fast_loop_state.json")
    parser.add_argument("--markets-url", default="https://gamma-api.polymarket.com/markets")
    parser.add_argument("--fee-rate-url", default="https://clob.polymarket.com/fee-rate")
    parser.add_argument("--binance-klines-url", default="https://api.binance.com/api/v3/klines")
    parser.add_argument(
        "--loop-seconds",
        type=float,
        default=0.0,
        help="Run continuously, sleeping this many seconds between cycles. 0 disables looping.",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=0,
        help="Optional max cycle count when --loop-seconds is enabled. 0 means run forever.",
    )
    return parser.parse_args()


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


def main() -> None:
    args = parse_args()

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
    clob_host = _optional_env("POLY_CLOB_HOST", "CLOB_HOST") or "https://clob.polymarket.com"

    supplied_count = sum(
        1 for item in (poly_api_key, poly_api_secret, poly_api_passphrase) if item is not None
    )
    if supplied_count not in (0, 3):
        raise SystemExit(
            "API creds must be all-or-none: POLY_API_KEY, POLY_API_SECRET, POLY_API_PASSPHRASE "
            "(or CLOB_API_KEY, CLOB_API_SECRET, CLOB_API_PASSPHRASE)."
        )

    gateway = PyClobExecutionGateway(
        private_key=poly_private_key,
        api_key=poly_api_key,
        api_secret=poly_api_secret,
        api_passphrase=poly_api_passphrase,
        chain_id=chain_id,
        signature_type=signature_type,
        funder=funder,
        host=clob_host,
    )

    config = PolymarketFastLoopConfig(
        asset=args.asset,
        window=args.window,
        entry_threshold=args.entry_threshold,
        min_momentum_pct=args.min_momentum_pct,
        max_position_usd=args.max_position_usd,
        lookback_minutes=args.lookback_minutes,
        min_time_remaining=args.min_time_remaining,
        max_spread_pct=args.max_spread_pct,
        min_depth_usd=args.min_depth_usd,
        daily_budget_usd=args.daily_budget_usd,
        trade_cooldown_seconds=args.trade_cooldown_seconds,
        buy_mode=args.buy_mode,
        market_buy_order_type=args.market_buy_order_type,
        take_profit_limit_sell=args.take_profit_limit_sell,
        take_profit_price_delta=args.take_profit_price_delta,
        take_profit_aggressive=args.take_profit_aggressive,
        take_profit_price_step=args.take_profit_price_step,
        take_profit_post_only=args.take_profit_post_only,
        exit_on_reversal=not args.disable_exit_on_reversal,
        exit_reversal_momentum_pct=args.exit_reversal_momentum_pct,
        force_exit_seconds=args.force_exit_seconds,
        market_sell_order_type=args.market_sell_order_type,
        use_fair_value=args.use_fair_value,
        fair_value_min_edge=args.fair_value_min_edge,
        annual_vol=args.annual_vol,
        volume_confidence=not args.disable_volume_confidence,
        use_coingecko_confirmation=args.use_coingecko_confirmation,
        coingecko_cli_bin=args.coingecko_cli_bin,
        coingecko_refresh_seconds=args.coingecko_refresh_seconds,
        coingecko_min_momentum_pct=args.coingecko_min_momentum_pct,
        coingecko_cache_path=args.coingecko_cache_path,
        markets_url=args.markets_url,
        fee_rate_url=args.fee_rate_url,
        binance_klines_url=args.binance_klines_url,
    )

    state_store = FileFastLoopStateStore(Path(args.state_path))
    fill_tracker = None
    if args.live:
        fill_tracker = PolymarketUserFillTracker(
            url=config.user_ws_url,
            auth=gateway.websocket_auth(),
        )
    engine = PolymarketFastLoopEngine(
        config,
        execution_gateway=gateway,
        state_store=state_store,
        fill_tracker=fill_tracker,
        dry_run=not args.live,
    )
    try:
        if args.loop_seconds > 0:
            cycle = 0
            try:
                while True:
                    cycle += 1
                    now = datetime.now(UTC).isoformat()
                    print(f"cycle={cycle} now_utc={now}")
                    _print_result(engine.run_cycle())
                    if args.iterations > 0 and cycle >= args.iterations:
                        return
                    time.sleep(args.loop_seconds)
            except KeyboardInterrupt:
                return
        else:
            _print_result(engine.run_cycle())
    finally:
        engine.close()


def _print_result(result: FastLoopResult) -> None:
    market = result.market
    decision = result.decision
    order_id = result.order_id
    exit_order_id = result.exit_order_id
    if market is not None:
        print(f"market={market.question}")
    print(f"reason={result.reason}")
    if decision is not None:
        print(
            "decision="
            f"{decision.side} amount_usd={decision.amount_usd:.2f} "
            f"yes_mid={decision.market_yes_price:.3f} edge={decision.edge:.3f}"
        )
        simulation = decision.exit_simulation
        if simulation is not None:
            print(
                "exit_plan="
                f"mode={simulation.mode} price={simulation.exit_price:.3f} "
                f"shares={simulation.shares:.4f} projected_pnl_usd={simulation.projected_pnl_usd:+.4f} "
                f"projected_pnl_pct={simulation.projected_pnl_pct:+.4f} "
                f"mark_to_bid_pnl_usd={simulation.mark_to_bid_pnl_usd:+.4f} "
                f"immediate_fill={str(simulation.immediate_fill).lower()}"
            )
    if order_id:
        print(f"order_id={order_id}")
    if exit_order_id:
        print(f"exit_order_id={exit_order_id}")


if __name__ == "__main__":
    main()

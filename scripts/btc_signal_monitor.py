#!/usr/bin/env python3
"""Show BTC spot momentum from Binance and cached BTC confirmation from CoinGecko."""

from __future__ import annotations

import argparse
import time
from datetime import UTC, datetime

from weather_bot.trading.polymarket_fast_loop import (
    BINANCE_KLINES_URL,
    CoinGeckoCLIProvider,
    BinanceSignalProvider,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loop-seconds", type=float, default=1.0)
    parser.add_argument("--lookback-minutes", type=int, default=3)
    parser.add_argument("--coingecko-cli-bin", default="cg")
    parser.add_argument(
        "--coingecko-refresh-seconds",
        type=int,
        default=300,
        help="How often to refresh CoinGecko. Default 300s is safer for Demo/free.",
    )
    parser.add_argument(
        "--coingecko-cache-path",
        default=".btc_signal_monitor_coingecko.json",
    )
    parser.add_argument(
        "--binance-klines-url",
        default=BINANCE_KLINES_URL,
    )
    parser.add_argument("--iterations", type=int, default=0)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    binance = BinanceSignalProvider(klines_url=args.binance_klines_url)
    coingecko = CoinGeckoCLIProvider(
        cli_bin=args.coingecko_cli_bin,
        refresh_seconds=args.coingecko_refresh_seconds,
        cache_path=args.coingecko_cache_path,
    )

    iteration = 0
    try:
        while True:
            iteration += 1
            now = datetime.now(UTC)
            try:
                binance_snapshot = binance.snapshot(
                    asset="BTC",
                    lookback_minutes=args.lookback_minutes,
                )
                binance_error = None
            except Exception as exc:  # pragma: no cover - network path
                binance_snapshot = None
                binance_error = f"{type(exc).__name__}: {exc}"

            try:
                coingecko_snapshot = coingecko.confirmation(asset="BTC", now_utc=now)
                coingecko_error = None
            except Exception as exc:  # pragma: no cover - network path
                coingecko_snapshot = None
                coingecko_error = f"{type(exc).__name__}: {exc}"

            print(f"cycle={iteration} now_utc={now.isoformat()}")
            if binance_snapshot is None:
                if binance_error is not None:
                    print(f"binance reason=fetch_error error={binance_error}")
                else:
                    print("binance reason=missing_signal")
            else:
                print(
                    "binance "
                    f"price_then={binance_snapshot.price_then:.2f} "
                    f"price_now={binance_snapshot.price_now:.2f} "
                    f"momentum_pct={binance_snapshot.momentum_pct:+.4f} "
                    f"direction={binance_snapshot.direction} "
                    f"volume_ratio={binance_snapshot.volume_ratio:.3f}"
                )

            if coingecko_snapshot is None:
                if coingecko_error is not None:
                    print(f"coingecko reason=fetch_error error={coingecko_error}")
                else:
                    print("coingecko reason=missing_signal")
            else:
                previous = (
                    f"{coingecko_snapshot.previous_price:.2f}"
                    if coingecko_snapshot.previous_price is not None
                    else "na"
                )
                momentum = (
                    f"{coingecko_snapshot.momentum_pct:+.4f}"
                    if coingecko_snapshot.momentum_pct is not None
                    else "na"
                )
                print(
                    "coingecko "
                    f"previous_price={previous} "
                    f"current_price={coingecko_snapshot.current_price:.2f} "
                    f"momentum_pct={momentum} "
                    f"as_of_utc={coingecko_snapshot.as_of_utc}"
                )

            if args.iterations > 0 and iteration >= args.iterations:
                return
            time.sleep(max(args.loop_seconds, 0.1))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Visual BTC signal dashboard for Binance momentum."""

from __future__ import annotations

import argparse
import curses
import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Deque

from weather_bot.trading.polymarket_fast_loop import (
    BINANCE_KLINES_URL,
    BinanceSignalProvider,
    MomentumSnapshot,
)


@dataclass(frozen=True, slots=True)
class DashboardSignal:
    label: str
    detail: str
    color: int


@dataclass(frozen=True, slots=True)
class DashboardSample:
    captured_at: datetime
    binance: MomentumSnapshot | None
    binance_error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loop-seconds", type=float, default=1.0)
    parser.add_argument("--lookback-minutes", type=int, default=3)
    parser.add_argument("--binance-klines-url", default=BINANCE_KLINES_URL)
    parser.add_argument("--min-binance-momentum-pct", type=float, default=0.10)
    parser.add_argument("--history-size", type=int, default=20)
    parser.add_argument("--iterations", type=int, default=0)
    parser.add_argument("--no-curses", action="store_true")
    return parser.parse_args()


class DashboardState:
    def __init__(self, *, history_size: int) -> None:
        self._history: Deque[DashboardSample] = deque(maxlen=max(history_size, 5))
        self._cycle = 0

    @property
    def cycle(self) -> int:
        return self._cycle

    @property
    def history(self) -> tuple[DashboardSample, ...]:
        return tuple(self._history)

    @property
    def latest(self) -> DashboardSample | None:
        if not self._history:
            return None
        return self._history[-1]

    def add(self, sample: DashboardSample) -> None:
        self._cycle += 1
        self._history.append(sample)


def _fetch_sample(
    *,
    binance: BinanceSignalProvider,
    lookback_minutes: int,
) -> DashboardSample:
    now = datetime.now(UTC)
    try:
        binance_snapshot = binance.snapshot(asset="BTC", lookback_minutes=lookback_minutes)
        binance_error = None
    except Exception as exc:  # pragma: no cover - network path
        binance_snapshot = None
        binance_error = f"{type(exc).__name__}: {exc}"

    return DashboardSample(
        captured_at=now,
        binance=binance_snapshot,
        binance_error=binance_error,
    )


def _signal_view(
    sample: DashboardSample,
    *,
    min_binance_momentum_pct: float,
) -> DashboardSignal:
    if sample.binance is None:
        return DashboardSignal("NO BINANCE", "Cannot form a BTC signal without Binance spot.", 3)

    binance_momentum = abs(sample.binance.momentum_pct)
    if binance_momentum < min_binance_momentum_pct:
        return DashboardSignal(
            "WAIT",
            f"Binance momentum {sample.binance.momentum_pct:+.4f}% is below {min_binance_momentum_pct:.4f}%.",
            3,
        )

    direction = "LONG YES" if sample.binance.direction == "up" else "LONG NO"
    return DashboardSignal(direction, "Binance momentum is above the trigger.", 2)


def _format_float(value: float | None, *, decimals: int = 2, signed: bool = False) -> str:
    if value is None:
        return "na"
    if signed:
        return f"{value:+.{decimals}f}"
    return f"{value:.{decimals}f}"


def _sparkline(values: list[float], *, width: int) -> str:
    if not values or width <= 0:
        return ""
    glyphs = " .:-=+*#%@"
    padded = values[-width:]
    lo = min(padded)
    hi = max(padded)
    if math.isclose(lo, hi):
        index = len(glyphs) // 2
        return glyphs[index] * len(padded)
    chars: list[str] = []
    for value in padded:
        scale = (value - lo) / (hi - lo)
        index = min(int(scale * (len(glyphs) - 1)), len(glyphs) - 1)
        chars.append(glyphs[index])
    return "".join(chars)


def _draw_line(stdscr: curses.window, row: int, text: str, *, color: int = 0) -> None:
    height, width = stdscr.getmaxyx()
    if row >= height:
        return
    clipped = text[: max(width - 1, 0)]
    stdscr.addstr(row, 0, clipped, curses.color_pair(color))


def _render_dashboard(
    stdscr: curses.window,
    *,
    state: DashboardState,
    signal: DashboardSignal,
    min_binance_momentum_pct: float,
) -> None:
    stdscr.erase()
    sample = state.latest
    if sample is None:
        _draw_line(stdscr, 0, "Waiting for first sample...")
        stdscr.refresh()
        return

    curses.curs_set(0)
    header = (
        f"BTC Signal Dashboard  cycle={state.cycle}  now_utc={sample.captured_at.isoformat()}  "
        "q=quit"
    )
    _draw_line(stdscr, 0, header, color=1)
    _draw_line(stdscr, 1, "=" * max(len(header), 20), color=1)

    _draw_line(stdscr, 3, f"Signal: {signal.label}", color=signal.color)
    _draw_line(stdscr, 4, f"Why: {signal.detail}")
    _draw_line(
        stdscr,
        5,
        f"Threshold: binance={min_binance_momentum_pct:.4f}%",
    )

    row = 7
    _draw_line(stdscr, row, "Binance", color=1)
    row += 1
    if sample.binance is None:
        _draw_line(stdscr, row, f"error={sample.binance_error or 'missing_signal'}", color=3)
        row += 2
    else:
        _draw_line(
            stdscr,
            row,
            "  "
            f"prev={sample.binance.price_then:.2f}  "
            f"now={sample.binance.price_now:.2f}  "
            f"momentum={sample.binance.momentum_pct:+.4f}%  "
            f"direction={sample.binance.direction}",
            color=2 if abs(sample.binance.momentum_pct) >= min_binance_momentum_pct else 3,
        )
        row += 1
        _draw_line(
            stdscr,
            row,
            "  "
            f"volume_ratio={sample.binance.volume_ratio:.3f}  "
            f"open_ref={_format_float(sample.binance.open_reference_price)}",
        )
        row += 2

    recent = list(state.history)
    binance_momentums = [entry.binance.momentum_pct for entry in recent if entry.binance is not None]

    _draw_line(stdscr, row, "Momentum History", color=1)
    row += 1
    _draw_line(
        stdscr,
        row,
        "  Binance    "
        + _sparkline(binance_momentums, width=max(stdscr.getmaxyx()[1] - 14, 10))
        + (
            f"  last={binance_momentums[-1]:+.4f}%"
            if binance_momentums
            else "  last=na"
        ),
    )

    stdscr.refresh()


def _run_curses(
    stdscr: curses.window,
    *,
    args: argparse.Namespace,
    binance: BinanceSignalProvider,
) -> None:
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_CYAN, -1)
    curses.init_pair(2, curses.COLOR_GREEN, -1)
    curses.init_pair(3, curses.COLOR_YELLOW, -1)
    curses.init_pair(4, curses.COLOR_RED, -1)
    stdscr.nodelay(True)
    stdscr.timeout(100)

    state = DashboardState(history_size=args.history_size)
    next_refresh = 0.0
    while True:
        key = stdscr.getch()
        if key in (ord("q"), ord("Q")):
            return

        now = time.monotonic()
        if now >= next_refresh:
            state.add(
                _fetch_sample(
                    binance=binance,
                    lookback_minutes=args.lookback_minutes,
                )
            )
            signal = _signal_view(
                state.latest,
                min_binance_momentum_pct=args.min_binance_momentum_pct,
            )
            _render_dashboard(
                stdscr,
                state=state,
                signal=signal,
                min_binance_momentum_pct=args.min_binance_momentum_pct,
            )
            next_refresh = now + max(args.loop_seconds, 0.2)
            if args.iterations > 0 and state.cycle >= args.iterations:
                return
        time.sleep(0.05)


def _run_plain(
    *,
    args: argparse.Namespace,
    binance: BinanceSignalProvider,
) -> None:
    state = DashboardState(history_size=args.history_size)
    while True:
        state.add(
            _fetch_sample(
                binance=binance,
                lookback_minutes=args.lookback_minutes,
            )
        )
        sample = state.latest
        assert sample is not None
        signal = _signal_view(
            sample,
            min_binance_momentum_pct=args.min_binance_momentum_pct,
        )
        print(f"cycle={state.cycle} now_utc={sample.captured_at.isoformat()}")
        if sample.binance is None:
            print(f"binance error={sample.binance_error or 'missing_signal'}")
        else:
            print(
                "binance "
                f"prev={sample.binance.price_then:.2f} "
                f"now={sample.binance.price_now:.2f} "
                f"momentum={sample.binance.momentum_pct:+.4f}% "
                f"direction={sample.binance.direction} "
                f"volume_ratio={sample.binance.volume_ratio:.3f}"
            )
        print(f"signal={signal.label} detail={signal.detail}")
        if args.iterations > 0 and state.cycle >= args.iterations:
            return
        time.sleep(max(args.loop_seconds, 0.2))


def main() -> None:
    args = parse_args()
    binance = BinanceSignalProvider(klines_url=args.binance_klines_url)
    if args.no_curses:
        _run_plain(args=args, binance=binance)
        return
    curses.wrapper(_run_curses, args=args, binance=binance)


if __name__ == "__main__":
    main()

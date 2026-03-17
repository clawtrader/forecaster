"""Native Polymarket fast-loop trading module."""

from __future__ import annotations

import asyncio
import json
import math
import re
import subprocess
import threading
import uuid
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from weather_bot.trading.pilot_engine import TopOfBook
from weather_bot.trading.reactive_engine import (
    POLYMARKET_USER_WS_URL,
    PolymarketUserChannel,
    UserFillEvent,
    UserWsAuth,
)

POLYMARKET_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
POLYMARKET_FEE_RATE_URL = "https://clob.polymarket.com/fee-rate"
BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
SECONDS_PER_YEAR = 31_536_000
POLY_FEE_RATE = 0.25
POLY_FEE_EXPONENT = 2
MIN_SHARES_PER_ORDER = 5.0
NEW_YORK_TZ = ZoneInfo("America/New_York")

ASSET_SYMBOLS = {
    "BTC": "BTCUSDT",
    "ETH": "ETHUSDT",
    "SOL": "SOLUSDT",
}

ASSET_PATTERNS = {
    "BTC": ("bitcoin up or down",),
    "ETH": ("ethereum up or down",),
    "SOL": ("solana up or down",),
}

ASSET_SLUG_PREFIX = {
    "BTC": "btc-updown",
    "ETH": "eth-updown",
    "SOL": "sol-updown",
}

WINDOW_SECONDS = {
    "5m": 300,
    "15m": 900,
}

Logger = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class PolymarketFastLoopConfig:
    """Configuration for one-cycle Polymarket fast-loop execution."""

    asset: str = "BTC"
    window: str = "5m"
    entry_threshold: float = 0.05
    min_momentum_pct: float = 0.5
    max_position_usd: float = 5.0
    lookback_minutes: int = 5
    min_time_remaining: int = 60
    max_spread_pct: float = 0.10
    min_depth_usd: float = 0.0
    daily_budget_usd: float = 10.0
    trade_cooldown_seconds: int = 60
    buy_mode: str = "market"
    market_buy_order_type: str = "FAK"
    limit_order_type: str = "GTC"
    take_profit_limit_sell: bool = False
    take_profit_price_delta: float = 0.03
    take_profit_aggressive: bool = False
    take_profit_price_step: float = 0.01
    take_profit_post_only: bool = False
    exit_on_reversal: bool = True
    exit_reversal_momentum_pct: float = 0.05
    force_exit_seconds: int = 30
    market_sell_order_type: str = "FAK"
    use_fair_value: bool = False
    fair_value_min_edge: float = 0.05
    annual_vol: float = 0.55
    volume_confidence: bool = True
    low_volume_ratio_threshold: float = 0.5
    use_coingecko_confirmation: bool = False
    coingecko_cli_bin: str = "cg"
    coingecko_refresh_seconds: int = 300
    coingecko_min_momentum_pct: float = 0.05
    coingecko_cache_path: str = ".coingecko_fast_loop_prices.json"
    markets_url: str = POLYMARKET_MARKETS_URL
    fee_rate_url: str = POLYMARKET_FEE_RATE_URL
    binance_klines_url: str = BINANCE_KLINES_URL
    user_ws_url: str = POLYMARKET_USER_WS_URL


@dataclass(frozen=True, slots=True)
class FastMarket:
    """Discovered Polymarket fast market."""

    condition_id: str
    question: str
    market_slug: str
    yes_token_id: str
    no_token_id: str
    end_time_utc: datetime
    taker_base_fee_bps: int = 0


@dataclass(frozen=True, slots=True)
class MomentumSnapshot:
    """Short-horizon market signal for one fast-loop cycle."""

    asset: str
    price_now: float
    price_then: float
    momentum_pct: float
    direction: str
    volume_ratio: float
    open_reference_price: float | None = None


@dataclass(frozen=True, slots=True)
class OrderBookSummary:
    """Best levels and optional depth for one token."""

    best_bid: float
    best_ask: float
    spread_pct: float
    bid_depth_usd: float | None = None
    ask_depth_usd: float | None = None

    @property
    def midpoint(self) -> float:
        return (self.best_bid + self.best_ask) / 2.0


@dataclass(frozen=True, slots=True)
class FastLoopDecision:
    """Trade decision for one cycle."""

    market: FastMarket
    side: str
    token_id: str
    amount_usd: float
    market_yes_price: float
    execution_price: float
    edge: float
    rationale: str
    momentum: MomentumSnapshot
    order_book: OrderBookSummary
    exit_simulation: "ExitSimulation" | None = None


@dataclass(frozen=True, slots=True)
class FastLoopResult:
    """Result of one strategy cycle."""

    executed: bool
    dry_run: bool
    reason: str
    market: FastMarket | None = None
    decision: FastLoopDecision | None = None
    order_id: str | None = None
    exit_order_id: str | None = None


@dataclass(frozen=True, slots=True)
class ExitSimulation:
    """Simulated take-profit exit plan using the current CLOB top-of-book."""

    exit_price: float
    shares: float
    best_bid: float
    best_ask: float
    projected_pnl_usd: float
    projected_pnl_pct: float
    mark_to_bid_pnl_usd: float
    mark_to_bid_pnl_pct: float
    immediate_fill: bool
    mode: str


@dataclass(slots=True)
class OpenPosition:
    """Open fast-loop position tracked from confirmed inventory."""

    condition_id: str
    market_slug: str
    token_id: str
    side: str
    question: str
    shares: float
    entry_price: float
    amount_usd: float
    end_time_utc: str
    entered_at_utc: str
    entry_order_id: str | None = None
    inventory_before_shares: float = 0.0
    awaiting_fill: bool = False
    realized_pnl_usd: float = 0.0
    exit_order_id: str | None = None
    exit_price: float | None = None


@dataclass(slots=True)
class FastLoopState:
    """Local state used for budgeting and dedup."""

    date_utc: str
    spent_usd: float = 0.0
    trades: int = 0
    last_trade_at_utc: str | None = None
    realized_pnl_usd: float = 0.0
    wins: int = 0
    losses: int = 0
    traded_condition_ids: dict[str, str] = field(default_factory=dict)
    market_mid_references: dict[str, float] = field(default_factory=dict)
    open_position: OpenPosition | None = None


@dataclass(frozen=True, slots=True)
class CoinGeckoConfirmation:
    """Slower confirmation snapshot from the CoinGecko CLI."""

    asset: str
    current_price: float
    previous_price: float | None
    momentum_pct: float | None
    as_of_utc: str


class FastLoopExecutionGateway(Protocol):
    """Subset of execution features required by the fast-loop bot."""

    def websocket_auth(self) -> UserWsAuth:
        """Return user websocket auth credentials."""

    def get_top_of_book(self, token_ids: Sequence[str]) -> Mapping[str, TopOfBook]:
        """Fetch top-of-book for each requested token."""

    def place_limit_buy(
        self,
        *,
        token_id: str,
        price: float,
        size: float,
        client_order_id: str,
    ) -> str | None:
        """Place limit buy order."""

    def place_market_buy(
        self,
        *,
        token_id: str,
        amount_usdc: float,
        order_type: str = "FAK",
    ) -> str | None:
        """Place market buy order."""

    def place_limit_sell(
        self,
        *,
        token_id: str,
        price: float,
        size: float,
        client_order_id: str,
        post_only: bool = False,
    ) -> str | None:
        """Place resting take-profit sell order."""

    def get_collateral_available_usdc(self) -> float | None:
        """Return available USDC buying power if known."""

    def get_token_sellable_shares(self, token_id: str) -> float | None:
        """Return sellable conditional token shares if known."""

    def is_order_open(
        self,
        *,
        order_id: str,
        condition_id: str,
        token_id: str | None = None,
    ) -> bool | None:
        """Return whether an order is still open, if known."""


class FastMarketDiscoverer(Protocol):
    """Discover live fast markets."""

    def discover(self, *, asset: str, window: str) -> tuple[FastMarket, ...]:
        """Return candidate markets."""


class SignalProvider(Protocol):
    """Produce a short-horizon signal for one asset."""

    def snapshot(
        self,
        *,
        asset: str,
        lookback_minutes: int,
        market_open_time_utc: datetime | None = None,
    ) -> MomentumSnapshot | None:
        """Return current momentum snapshot."""


class CoinGeckoProvider(Protocol):
    """Optional CoinGecko CLI confirmation provider."""

    def confirmation(self, *, asset: str, now_utc: datetime) -> CoinGeckoConfirmation | None:
        """Return current confirmation snapshot for one asset."""


class StateStore(Protocol):
    """Persist local state for budgeting and dedup."""

    def load(self, *, now_utc: datetime) -> FastLoopState:
        """Load state for the current UTC day."""

    def save(self, state: FastLoopState) -> None:
        """Persist state."""


class FillTracker(Protocol):
    """Optional live fill reconciliation source."""

    def ensure_condition(self, condition_id: str) -> None:
        """Ensure the tracker is subscribed to one market."""

    def drain(self) -> tuple[UserFillEvent, ...]:
        """Return queued fill events."""

    def close(self) -> None:
        """Stop background work."""


class NullFillTracker:
    """No-op fill tracker for dry-run and tests without live WS."""

    def ensure_condition(self, condition_id: str) -> None:
        del condition_id

    def drain(self) -> tuple[UserFillEvent, ...]:
        return ()

    def close(self) -> None:
        return None


class PolymarketUserFillTracker:
    """Background Polymarket user-channel consumer for exact fill reconciliation."""

    def __init__(
        self,
        *,
        url: str,
        auth: UserWsAuth,
        logger: Logger | None = None,
    ) -> None:
        self._url = url
        self._auth = auth
        self._log = logger or (lambda message: print(message))
        self._fills: deque[UserFillEvent] = deque()
        self._lock = threading.Lock()
        self._condition_id: str | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    def ensure_condition(self, condition_id: str) -> None:
        if self._condition_id == condition_id and self._thread and self._thread.is_alive():
            return
        self.close()
        self._condition_id = condition_id
        thread = threading.Thread(
            target=self._run_forever,
            args=(condition_id,),
            name=f"fastloop-user-fill-{condition_id[:8]}",
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def drain(self) -> tuple[UserFillEvent, ...]:
        with self._lock:
            fills = tuple(self._fills)
            self._fills.clear()
        return fills

    def close(self) -> None:
        loop = self._loop
        stop = self._stop
        thread = self._thread
        self._condition_id = None
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
        self._thread = None
        self._loop = None
        self._stop = None

    def _run_forever(self, condition_id: str) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop = asyncio.Event()
        self._loop = loop
        self._stop = stop
        channel = PolymarketUserChannel(
            url=self._url,
            condition_id=condition_id,
            auth=self._auth,
            log_events=False,
            logger=self._log,
        )
        try:
            loop.run_until_complete(channel.run_forever(self._enqueue_fill, stop=stop))
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def _enqueue_fill(self, fill: UserFillEvent) -> None:
        with self._lock:
            self._fills.append(fill)


class FileFastLoopStateStore:
    """JSON state store for budget and dedup tracking."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self, *, now_utc: datetime) -> FastLoopState:
        today = now_utc.date().isoformat()
        if not self._path.exists():
            return FastLoopState(date_utc=today)
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return FastLoopState(date_utc=today)
        if str(payload.get("date_utc", "")) != today:
            return FastLoopState(date_utc=today)
        return FastLoopState(
            date_utc=today,
            spent_usd=_to_float(payload.get("spent_usd")) or 0.0,
            trades=int(payload.get("trades") or 0),
            last_trade_at_utc=_non_empty_str(payload.get("last_trade_at_utc")),
            realized_pnl_usd=_to_float(payload.get("realized_pnl_usd")) or 0.0,
            wins=int(payload.get("wins") or 0),
            losses=int(payload.get("losses") or 0),
            traded_condition_ids={
                str(key): str(value)
                for key, value in (payload.get("traded_condition_ids") or {}).items()
                if str(key).strip() and str(value).strip()
            },
            market_mid_references={
                str(key): float(value)
                for key, value in (payload.get("market_mid_references") or {}).items()
                if str(key).strip() and _to_float(value) is not None
            },
            open_position=_decode_open_position(payload.get("open_position")),
        )

    def save(self, state: FastLoopState) -> None:
        payload = {
            "date_utc": state.date_utc,
            "spent_usd": round(state.spent_usd, 6),
            "trades": state.trades,
            "last_trade_at_utc": state.last_trade_at_utc,
            "realized_pnl_usd": round(state.realized_pnl_usd, 6),
            "wins": state.wins,
            "losses": state.losses,
            "traded_condition_ids": state.traded_condition_ids,
            "market_mid_references": {
                key: round(value, 6) for key, value in state.market_mid_references.items()
            },
            "open_position": _encode_open_position(state.open_position),
        }
        self._path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


class PolymarketFastMarketDiscoverer:
    """Discover live fast markets directly from Polymarket."""

    def __init__(
        self,
        *,
        markets_url: str = POLYMARKET_MARKETS_URL,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._markets_url = markets_url
        self._timeout_seconds = timeout_seconds

    def discover(self, *, asset: str, window: str) -> tuple[FastMarket, ...]:
        normalized_asset = asset.strip().upper()
        slug_prefix = ASSET_SLUG_PREFIX.get(normalized_asset)
        if slug_prefix is None:
            return ()

        rows: list[Mapping[str, Any]] = []
        seen_slugs: set[str] = set()
        for slug in _candidate_fast_market_slugs(asset=normalized_asset, window=window):
            query = urlencode({"slug": slug})
            payload = _http_json(
                f"{self._markets_url}?{query}",
                timeout_seconds=self._timeout_seconds,
            )
            if not isinstance(payload, list):
                continue
            for row in payload:
                if not isinstance(row, Mapping):
                    continue
                row_slug = _non_empty_str(row.get("market_slug") or row.get("slug"))
                if not row_slug or row_slug in seen_slugs:
                    continue
                seen_slugs.add(row_slug)
                rows.append(row)

        if rows:
            return tuple(
                market
                for market in (_build_fast_market(row, asset=normalized_asset, window=window) for row in rows)
                if market is not None
            )

        payload = _http_json(self._markets_url, timeout_seconds=self._timeout_seconds)
        fallback_rows = payload.get("data") if isinstance(payload, Mapping) else payload
        if not isinstance(fallback_rows, list):
            return ()
        return tuple(
            market
            for market in (
                _build_fast_market(row, asset=normalized_asset, window=window) for row in fallback_rows
            )
            if market is not None
        )


class BinanceSignalProvider:
    """Binance-based fast-loop signal provider."""

    def __init__(
        self,
        *,
        klines_url: str = BINANCE_KLINES_URL,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._klines_url = klines_url
        self._timeout_seconds = timeout_seconds

    def snapshot(
        self,
        *,
        asset: str,
        lookback_minutes: int,
        market_open_time_utc: datetime | None = None,
    ) -> MomentumSnapshot | None:
        symbol = ASSET_SYMBOLS.get(asset.strip().upper())
        if symbol is None:
            return None

        query = urlencode(
            {
                "symbol": symbol,
                "interval": "1m",
                "limit": max(lookback_minutes, 2),
            }
        )
        payload = _http_json(
            f"{self._klines_url}?{query}",
            timeout_seconds=self._timeout_seconds,
        )
        if not isinstance(payload, list) or len(payload) < 2:
            return None

        try:
            price_then = float(payload[0][1])
            price_now = float(payload[-1][4])
            volumes = [float(candle[5]) for candle in payload]
        except (TypeError, ValueError, IndexError):
            return None

        momentum_pct = ((price_now - price_then) / price_then) * 100.0 if price_then > 0 else 0.0
        direction = "up" if momentum_pct >= 0 else "down"
        average_volume = sum(volumes) / len(volumes) if volumes else 0.0
        latest_volume = volumes[-1] if volumes else 0.0
        volume_ratio = latest_volume / average_volume if average_volume > 0 else 1.0
        open_reference_price = self._fetch_reference_price(symbol, market_open_time_utc)
        return MomentumSnapshot(
            asset=asset.strip().upper(),
            price_now=price_now,
            price_then=price_then,
            momentum_pct=momentum_pct,
            direction=direction,
            volume_ratio=volume_ratio,
            open_reference_price=open_reference_price,
        )

    def _fetch_reference_price(self, symbol: str, market_open_time_utc: datetime | None) -> float | None:
        if market_open_time_utc is None:
            return None
        query = urlencode(
            {
                "symbol": symbol,
                "interval": "1m",
                "startTime": int(market_open_time_utc.timestamp() * 1000),
                "limit": 1,
            }
        )
        payload = _http_json(
            f"{self._klines_url}?{query}",
            timeout_seconds=self._timeout_seconds,
        )
        if not isinstance(payload, list) or not payload:
            return None
        try:
            return float(payload[0][4])
        except (TypeError, ValueError, IndexError):
            return None


class CoinGeckoCLIProvider:
    """Rate-limit-aware confirmation provider backed by the installed `cg` CLI."""

    COIN_IDS = {
        "BTC": "bitcoin",
        "ETH": "ethereum",
        "SOL": "solana",
    }

    def __init__(
        self,
        *,
        cli_bin: str = "cg",
        refresh_seconds: int = 300,
        cache_path: str = ".coingecko_fast_loop_prices.json",
        logger: Logger | None = None,
    ) -> None:
        self._cli_bin = cli_bin
        self._refresh_seconds = max(refresh_seconds, 60)
        self._cache_path = Path(cache_path)
        self._log = logger or (lambda message: print(message))

    def confirmation(self, *, asset: str, now_utc: datetime) -> CoinGeckoConfirmation | None:
        normalized_asset = asset.strip().upper()
        coin_id = self.COIN_IDS.get(normalized_asset)
        if coin_id is None:
            return None

        cache = self._load_cache()
        refreshed = False
        last_updated = _parse_iso_datetime(cache.get("last_updated_utc"))
        if last_updated is None or (now_utc - last_updated).total_seconds() >= self._refresh_seconds:
            new_prices = self._fetch_prices()
            if new_prices is not None:
                previous_prices = cache.get("current_prices", {})
                if isinstance(previous_prices, Mapping):
                    cache["previous_prices"] = {
                        str(key): float(value)
                        for key, value in previous_prices.items()
                        if _to_float(value) is not None
                    }
                cache["current_prices"] = new_prices
                cache["last_updated_utc"] = now_utc.isoformat()
                self._save_cache(cache)
                refreshed = True

        current_prices = cache.get("current_prices", {})
        previous_prices = cache.get("previous_prices", {})
        current_price = _to_float(current_prices.get(coin_id)) if isinstance(current_prices, Mapping) else None
        previous_price = _to_float(previous_prices.get(coin_id)) if isinstance(previous_prices, Mapping) else None
        as_of_utc = _non_empty_str(cache.get("last_updated_utc")) or now_utc.isoformat()
        if current_price is None:
            return None

        momentum_pct: float | None = None
        if previous_price is not None and previous_price > 0:
            momentum_pct = ((current_price - previous_price) / previous_price) * 100.0

        self._log(
            "fast_loop_coingecko "
            f"asset={normalized_asset} current_price={current_price:.2f} "
            f"previous_price={previous_price if previous_price is not None else 'na'} "
            f"momentum_pct={momentum_pct if momentum_pct is not None else 'na'} "
            f"refreshed={str(refreshed).lower()} as_of_utc={as_of_utc}"
        )
        return CoinGeckoConfirmation(
            asset=normalized_asset,
            current_price=current_price,
            previous_price=previous_price,
            momentum_pct=momentum_pct,
            as_of_utc=as_of_utc,
        )

    def _fetch_prices(self) -> dict[str, float] | None:
        command = [
            self._cli_bin,
            "price",
            "--ids",
            "bitcoin,ethereum,solana",
            "-o",
            "json",
        ]
        try:
            completed = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self._log(f"fast_loop_coingecko_error message={exc}")
            return None

        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            self._log(f"fast_loop_coingecko_error message={exc}")
            return None

        prices: dict[str, float] = {}
        for coin_id in self.COIN_IDS.values():
            if not isinstance(payload, Mapping):
                continue
            coin_row = payload.get(coin_id)
            if not isinstance(coin_row, Mapping):
                continue
            price = _to_float(coin_row.get("usd"))
            if price is None:
                continue
            prices[coin_id] = price
        return prices or None

    def _load_cache(self) -> dict[str, Any]:
        if not self._cache_path.exists():
            return {}
        try:
            payload = json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        if not isinstance(payload, Mapping):
            return {}
        return dict(payload)

    def _save_cache(self, cache: Mapping[str, Any]) -> None:
        self._cache_path.write_text(
            json.dumps(cache, indent=2, sort_keys=True),
            encoding="utf-8",
        )


class PolymarketFastLoopEngine:
    """One-cycle trading loop for Polymarket fast markets."""

    def __init__(
        self,
        config: PolymarketFastLoopConfig,
        *,
        execution_gateway: FastLoopExecutionGateway,
        market_discoverer: FastMarketDiscoverer | None = None,
        signal_provider: SignalProvider | None = None,
        coingecko_provider: CoinGeckoProvider | None = None,
        state_store: StateStore | None = None,
        fill_tracker: FillTracker | None = None,
        logger: Logger | None = None,
        dry_run: bool = True,
    ) -> None:
        self.config = config
        self._execution = execution_gateway
        self._discoverer = market_discoverer or PolymarketFastMarketDiscoverer(
            markets_url=config.markets_url
        )
        self._signal_provider = signal_provider or BinanceSignalProvider(
            klines_url=config.binance_klines_url
        )
        self._coingecko_provider = coingecko_provider
        state_path = Path(".polymarket_fast_loop_state.json")
        self._state_store = state_store or FileFastLoopStateStore(state_path)
        self._log = logger or (lambda message: print(message))
        self._dry_run = dry_run
        self._fill_tracker = fill_tracker or NullFillTracker()
        if self._coingecko_provider is None and config.use_coingecko_confirmation:
            self._coingecko_provider = CoinGeckoCLIProvider(
                cli_bin=config.coingecko_cli_bin,
                refresh_seconds=config.coingecko_refresh_seconds,
                cache_path=config.coingecko_cache_path,
                logger=self._log,
            )

    def close(self) -> None:
        self._fill_tracker.close()

    def run_cycle(self, *, now_utc: datetime | None = None) -> FastLoopResult:
        now = _to_utc_datetime(now_utc or datetime.now(UTC))
        state = self._state_store.load(now_utc=now)
        fill_result = self._apply_pending_fills(state)
        if fill_result is not None:
            self._state_store.save(state)
            return fill_result
        self._log_state_stats(state)
        if state.open_position is not None:
            self._fill_tracker.ensure_condition(state.open_position.condition_id)
            result = self._manage_open_position(state=state, now_utc=now)
            self._state_store.save(state)
            return result

        markets = self._discoverer.discover(asset=self.config.asset, window=self.config.window)
        market = self._select_market(markets, now_utc=now)
        if market is None:
            self._log(
                "fast_loop_cycle "
                f"asset={self.config.asset} window={self.config.window} reason=no_tradeable_market"
            )
            return FastLoopResult(executed=False, dry_run=self._dry_run, reason="no_tradeable_market")

        remaining_seconds = (market.end_time_utc - now).total_seconds()
        self._log(
            "fast_loop_market "
            f"asset={self.config.asset} slug={market.market_slug} "
            f"end_time_utc={market.end_time_utc.isoformat()} remaining_seconds={remaining_seconds:.1f} "
            f"question={market.question}"
        )

        cooldown_reason = self._cooldown_reason(market=market, state=state, now_utc=now)
        if cooldown_reason is not None:
            self._log(
                "fast_loop_skip "
                f"reason={cooldown_reason} condition_id={market.condition_id}"
            )
            return FastLoopResult(
                executed=False,
                dry_run=self._dry_run,
                reason=cooldown_reason,
                market=market,
            )

        decision = self._build_decision(market=market, state=state, now_utc=now)
        if decision is None:
            return FastLoopResult(
                executed=False,
                dry_run=self._dry_run,
                reason="signal_rejected",
                market=market,
            )

        self._log_take_profit_stats(decision)
        if self._dry_run:
            return FastLoopResult(
                executed=False,
                dry_run=True,
                reason="dry_run",
                market=market,
                decision=decision,
            )

        inventory_before_shares = self._execution.get_token_sellable_shares(decision.token_id)
        if inventory_before_shares is None:
            inventory_before_shares = 0.0
        try:
            order_id = self._execute(decision)
        except Exception as exc:
            self._log(f"fast_loop_execution_error {_format_execution_exception(exc)}")
            return FastLoopResult(
                executed=False,
                dry_run=False,
                reason="execution_error",
                market=market,
                decision=decision,
            )
        confirmed_shares = self._confirmed_entry_shares(
            token_id=decision.token_id,
            inventory_before_shares=inventory_before_shares,
        )
        exit_order_id = None
        self._fill_tracker.ensure_condition(decision.market.condition_id)
        if confirmed_shares is not None and confirmed_shares > 0:
            try:
                exit_order_id = self._place_take_profit_limit_sell(
                    decision,
                    shares=confirmed_shares,
                )
            except Exception as exc:
                self._log(f"fast_loop_take_profit_error {_format_execution_exception(exc)}")
        self._record_trade(state=state, market=market, amount_usd=decision.amount_usd, now_utc=now)
        self._record_open_position(
            state=state,
            decision=decision,
            now_utc=now,
            entry_order_id=order_id,
            inventory_before_shares=inventory_before_shares,
            confirmed_shares=confirmed_shares,
            exit_order_id=exit_order_id,
        )
        self._state_store.save(state)
        return FastLoopResult(
            executed=True,
            dry_run=False,
            reason="executed",
            market=market,
            decision=decision,
            order_id=order_id,
            exit_order_id=exit_order_id,
        )

    def _manage_open_position(
        self,
        *,
        state: FastLoopState,
        now_utc: datetime,
    ) -> FastLoopResult:
        position = state.open_position
        assert position is not None
        self._refresh_open_position_inventory(position)

        end_time = _parse_iso_datetime(position.end_time_utc) or now_utc
        remaining_seconds = max((end_time - now_utc).total_seconds(), 0.0)
        book = _summarize_top_of_book(self._execution, position.token_id)
        self._log(
            "fast_loop_position "
            f"condition_id={position.condition_id} side={position.side} shares={position.shares:.4f} "
            f"entry_price={position.entry_price:.3f} remaining_seconds={remaining_seconds:.1f} "
            f"awaiting_fill={str(position.awaiting_fill).lower()} "
            f"entry_order_id={position.entry_order_id or 'na'} "
            f"exit_order_id={position.exit_order_id or 'na'}"
        )
        if position.entry_price <= 0 or self._is_implausible_share_count(
            amount_usd=position.amount_usd,
            shares=position.shares,
        ):
            self._log(
                "fast_loop_position_cleared "
                f"reason=invalid_position_state condition_id={position.condition_id} "
                f"token_id={position.token_id} shares={position.shares:.4f} "
                f"entry_price={position.entry_price:.6f}"
            )
            state.open_position = None
            return FastLoopResult(
                executed=False,
                dry_run=self._dry_run,
                reason="stale_position_cleared",
            )
        if book is None:
            if remaining_seconds <= 0:
                self._log(
                    "fast_loop_position_cleared "
                    f"reason=expired_missing_book condition_id={position.condition_id} "
                    f"token_id={position.token_id}"
                )
                state.open_position = None
                return FastLoopResult(
                    executed=False,
                    dry_run=self._dry_run,
                    reason="stale_position_cleared",
                )
            return FastLoopResult(executed=False, dry_run=self._dry_run, reason="position_missing_book")
        if position.awaiting_fill or position.shares <= 0:
            self._log(
                "fast_loop_exit_waiting_inventory "
                f"condition_id={position.condition_id} token_id={position.token_id} "
                f"shares={position.shares:.4f}"
            )
            return FastLoopResult(
                executed=False,
                dry_run=self._dry_run,
                reason="waiting_inventory",
            )
        if position.shares < MIN_SHARES_PER_ORDER:
            self._log(
                "fast_loop_position_cleared "
                f"reason=dust_inventory condition_id={position.condition_id} "
                f"token_id={position.token_id} shares={position.shares:.4f}"
            )
            self._finalize_closed_position(state, position)
            state.open_position = None
            return FastLoopResult(
                executed=False,
                dry_run=self._dry_run,
                reason="dust_position_cleared",
            )

        simulation = self._simulate_take_profit_exit_for_position(position=position)
        if simulation is not None:
            self._log_take_profit_position_stats(position, simulation)

        market_open_time = end_time - timedelta(seconds=WINDOW_SECONDS.get(self.config.window, 300))
        momentum = self._signal_provider.snapshot(
            asset=self.config.asset,
            lookback_minutes=self.config.lookback_minutes,
            market_open_time_utc=market_open_time,
        )
        reversal = self._position_reversal(position=position, momentum=momentum)
        near_expiry = remaining_seconds <= self.config.force_exit_seconds
        if reversal or near_expiry:
            reason = "signal_reversal" if reversal else "near_expiry"
            return self._force_exit_position(
                state=state,
                position=position,
                book=book,
                now_utc=now_utc,
                reason=reason,
            )

        if simulation is None or not self.config.take_profit_limit_sell:
            return FastLoopResult(executed=False, dry_run=self._dry_run, reason="holding_position")

        if not self._dry_run and position.exit_order_id:
            exit_order_open = self._execution.is_order_open(
                order_id=position.exit_order_id,
                condition_id=position.condition_id,
                token_id=position.token_id,
            )
            if exit_order_open is False:
                self._log(
                    "fast_loop_exit_missing "
                    f"condition_id={position.condition_id} order_id={position.exit_order_id}"
                )
                position.exit_order_id = None
            elif exit_order_open is None:
                self._log(
                    "fast_loop_exit_unverified "
                    f"condition_id={position.condition_id} order_id={position.exit_order_id}"
                )

        needs_reprice = (
            position.exit_price is None
            or abs(simulation.exit_price - position.exit_price) >= self.config.take_profit_price_step
            or not position.exit_order_id
        )
        if not needs_reprice:
            return FastLoopResult(executed=False, dry_run=self._dry_run, reason="holding_position")

        if not self._dry_run and position.exit_order_id:
            self._execution.cancel_market_orders(position.condition_id)
            position.exit_order_id = None

        sellable_shares = self._execution.get_token_sellable_shares(position.token_id)
        if sellable_shares is not None:
            if sellable_shares <= 0:
                self._log(
                    "fast_loop_exit_waiting_inventory "
                    f"condition_id={position.condition_id} token_id={position.token_id} "
                    f"sellable_shares={sellable_shares:.4f}"
                )
                return FastLoopResult(
                    executed=False,
                    dry_run=self._dry_run,
                    reason="waiting_inventory",
                )
            if sellable_shares < position.shares:
                prior_shares = position.shares
                self._log(
                    "fast_loop_exit_partial_inventory "
                    f"condition_id={position.condition_id} token_id={position.token_id} "
                    f"sellable_shares={sellable_shares:.4f} tracked_shares={position.shares:.4f}"
                )
                position.shares = sellable_shares
                closed_shares = max(prior_shares - position.shares, 0.0)
                if closed_shares > 0 and position.exit_price is not None:
                    position.realized_pnl_usd += self._estimate_realized_pnl(
                        entry_price=position.entry_price,
                        exit_price=position.exit_price,
                        shares=closed_shares,
                    )
                if position.shares < MIN_SHARES_PER_ORDER:
                    self._log(
                        "fast_loop_position_cleared "
                        f"reason=dust_inventory condition_id={position.condition_id} "
                        f"token_id={position.token_id} shares={position.shares:.4f}"
                    )
                    self._finalize_closed_position(state, position)
                    state.open_position = None
                    return FastLoopResult(
                        executed=False,
                        dry_run=self._dry_run,
                        reason="dust_position_cleared",
                    )

        exit_order_id = position.exit_order_id
        if not self._dry_run:
            client_order_id = _new_client_order_id(position.condition_id, f"{position.side}-tp")
            try:
                exit_order_id = self._execution.place_limit_sell(
                    token_id=position.token_id,
                    price=simulation.exit_price,
                    size=position.shares,
                    client_order_id=client_order_id,
                    post_only=self.config.take_profit_post_only,
                )
            except Exception as exc:
                self._log(f"fast_loop_take_profit_error {_format_execution_exception(exc)}")
                return FastLoopResult(
                    executed=False,
                    dry_run=False,
                    reason="exit_reprice_error",
                )
        elif not exit_order_id:
            exit_order_id = "dry-repriced-exit"

        position.exit_order_id = exit_order_id
        position.exit_price = simulation.exit_price
        self._log(
            "fast_loop_exit_reprice "
            f"condition_id={position.condition_id} price={simulation.exit_price:.3f} "
            f"shares={position.shares:.4f} order_id={exit_order_id or 'na'}"
        )
        return FastLoopResult(
            executed=not self._dry_run,
            dry_run=self._dry_run,
            reason="exit_repriced",
            order_id=None,
            exit_order_id=exit_order_id,
        )

    def _select_market(
        self,
        markets: Sequence[FastMarket],
        *,
        now_utc: datetime,
    ) -> FastMarket | None:
        max_remaining = WINDOW_SECONDS.get(self.config.window, 300) * 2
        candidates: list[tuple[float, FastMarket]] = []
        for market in markets:
            remaining = (market.end_time_utc - now_utc).total_seconds()
            if remaining <= self.config.min_time_remaining:
                continue
            if remaining > max_remaining:
                continue
            candidates.append((remaining, market))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    def _cooldown_reason(
        self,
        *,
        market: FastMarket,
        state: FastLoopState,
        now_utc: datetime,
    ) -> str | None:
        traded_at = state.traded_condition_ids.get(market.condition_id)
        if traded_at and _parse_iso_datetime(traded_at) is not None:
            return "already_traded_market"
        if not state.last_trade_at_utc:
            return None
        last_trade = _parse_iso_datetime(state.last_trade_at_utc)
        if last_trade is None:
            return None
        delta = (now_utc - last_trade).total_seconds()
        if delta < self.config.trade_cooldown_seconds:
            return "cooldown_active"
        return None

    def _build_decision(
        self,
        *,
        market: FastMarket,
        state: FastLoopState,
        now_utc: datetime,
    ) -> FastLoopDecision | None:
        yes_book = _summarize_top_of_book(self._execution, market.yes_token_id)
        if yes_book is None:
            self._log(f"fast_loop_skip reason=missing_yes_book condition_id={market.condition_id}")
            return None

        if yes_book.spread_pct > self.config.max_spread_pct:
            self._log(
                "fast_loop_skip "
                f"reason=wide_spread condition_id={market.condition_id} spread_pct={yes_book.spread_pct:.4f}"
            )
            return None

        if self.config.min_depth_usd > 0:
            bid_depth = yes_book.bid_depth_usd or 0.0
            ask_depth = yes_book.ask_depth_usd or 0.0
            if min(bid_depth, ask_depth) < self.config.min_depth_usd:
                self._log(
                    "fast_loop_skip "
                    f"reason=thin_book condition_id={market.condition_id} "
                    f"bid_depth_usd={bid_depth:.2f} ask_depth_usd={ask_depth:.2f}"
                )
                return None

        market_open_time = market.end_time_utc - timedelta(
            seconds=WINDOW_SECONDS.get(self.config.window, 300)
        )
        momentum = self._signal_provider.snapshot(
            asset=self.config.asset,
            lookback_minutes=self.config.lookback_minutes,
            market_open_time_utc=market_open_time,
        )
        if momentum is None:
            self._log(f"fast_loop_skip reason=missing_signal condition_id={market.condition_id}")
            return None

        reference_yes_mid = state.market_mid_references.get(market.condition_id)
        if reference_yes_mid is None:
            reference_yes_mid = yes_book.midpoint
            state.market_mid_references[market.condition_id] = reference_yes_mid
        polymarket_delta_mid = yes_book.midpoint - reference_yes_mid

        self._log(
            "fast_loop_signal "
            f"asset={momentum.asset} price_then={momentum.price_then:.2f} "
            f"price_now={momentum.price_now:.2f} momentum_pct={momentum.momentum_pct:+.4f} "
            f"direction={momentum.direction} volume_ratio={momentum.volume_ratio:.3f} "
            f"yes_bid={yes_book.best_bid:.3f} yes_ask={yes_book.best_ask:.3f} "
            f"yes_mid={yes_book.midpoint:.3f} "
            f"bot_open_yes_mid={reference_yes_mid:.3f} "
            f"polymarket_delta_mid={polymarket_delta_mid:+.3f}"
        )

        momentum_floor = 0.01 if self.config.use_fair_value else self.config.min_momentum_pct
        if abs(momentum.momentum_pct) < momentum_floor:
            self._log(
                "fast_loop_skip "
                f"reason=momentum_too_small momentum_pct={momentum.momentum_pct:.4f} "
                f"threshold={momentum_floor:.4f}"
            )
            return None

        if (
            self.config.volume_confidence
            and momentum.volume_ratio < self.config.low_volume_ratio_threshold
        ):
            self._log(
                "fast_loop_skip "
                f"reason=low_volume volume_ratio={momentum.volume_ratio:.4f} "
                f"threshold={self.config.low_volume_ratio_threshold:.4f}"
            )
            return None

        if self._coingecko_provider is not None:
            confirmation = self._coingecko_provider.confirmation(
                asset=self.config.asset,
                now_utc=now_utc,
            )
            if (
                confirmation is not None
                and confirmation.momentum_pct is not None
                and abs(confirmation.momentum_pct) >= self.config.coingecko_min_momentum_pct
            ):
                confirmation_direction = "up" if confirmation.momentum_pct >= 0 else "down"
                if confirmation_direction != momentum.direction:
                    self._log(
                        "fast_loop_skip "
                        f"reason=coingecko_conflict binance_direction={momentum.direction} "
                        f"coingecko_direction={confirmation_direction} "
                        f"coingecko_momentum_pct={confirmation.momentum_pct:+.4f}"
                    )
                    return None

        market_yes_price = yes_book.midpoint
        remaining_seconds = max((market.end_time_utc - now_utc).total_seconds(), 0.0)
        side, edge, rationale = self._signal_edge(
            market_yes_price=market_yes_price,
            momentum=momentum,
            remaining_seconds=remaining_seconds,
        )
        if side is None or edge is None or rationale is None:
            return None

        if edge <= 0:
            self._log(
                "fast_loop_skip "
                f"reason=market_priced_in condition_id={market.condition_id} edge={edge:.4f}"
            )
            return None

        fee_bps = market.taker_base_fee_bps or self._lookup_fee_rate(market.yes_token_id)
        buy_price = market_yes_price if side == "yes" else (1.0 - market_yes_price)
        minimum_edge = _minimum_fee_adjusted_edge(buy_price=buy_price) if fee_bps > 0 else 0.0
        if edge < minimum_edge:
            self._log(
                "fast_loop_skip "
                f"reason=fee_adjusted_edge edge={edge:.4f} minimum_edge={minimum_edge:.4f}"
            )
            return None

        remaining_budget = max(self.config.daily_budget_usd - state.spent_usd, 0.0)
        if remaining_budget <= 0:
            self._log(
                "fast_loop_skip "
                f"reason=daily_budget_exhausted spent_usd={state.spent_usd:.2f} "
                f"budget_usd={self.config.daily_budget_usd:.2f}"
            )
            return None

        collateral_available = self._execution.get_collateral_available_usdc()
        if collateral_available is not None and collateral_available <= 0:
            self._log("fast_loop_skip reason=insufficient_collateral collateral_available_usdc=0.0000")
            return None
        amount_usd = min(
            self.config.max_position_usd,
            remaining_budget,
            collateral_available if collateral_available is not None else self.config.max_position_usd,
        )
        token_id = market.yes_token_id if side == "yes" else market.no_token_id
        target_book = _summarize_top_of_book(self._execution, token_id)
        if target_book is None:
            self._log(
                "fast_loop_skip "
                f"reason=missing_target_book condition_id={market.condition_id} side={side}"
            )
            return None
        execution_price = target_book.best_ask
        estimated_shares = amount_usd / execution_price if execution_price > 0 else 0.0
        if estimated_shares < MIN_SHARES_PER_ORDER:
            self._log(
                "fast_loop_skip "
                f"reason=order_too_small amount_usd={amount_usd:.2f} shares={estimated_shares:.2f}"
            )
            return None
        exit_simulation = None
        if self.config.take_profit_limit_sell:
            exit_simulation = self._simulate_take_profit_exit(
                token_id=token_id,
                entry_price=execution_price,
                amount_usd=amount_usd,
            )

        self._log(
            "fast_loop_decision "
            f"side={side} token_id={token_id} amount_usd={amount_usd:.2f} "
            f"market_yes_price={market_yes_price:.3f} execution_price={execution_price:.3f} "
            f"edge={edge:.4f} rationale={rationale}"
        )
        return FastLoopDecision(
            market=market,
            side=side,
            token_id=token_id,
            amount_usd=amount_usd,
            market_yes_price=market_yes_price,
            execution_price=execution_price,
            edge=edge,
            rationale=rationale,
            momentum=momentum,
            order_book=target_book,
            exit_simulation=exit_simulation,
        )

    def _signal_edge(
        self,
        *,
        market_yes_price: float,
        momentum: MomentumSnapshot,
        remaining_seconds: float,
    ) -> tuple[str | None, float | None, str | None]:
        if (
            self.config.use_fair_value
            and momentum.open_reference_price is not None
            and momentum.open_reference_price > 0
            and remaining_seconds > 30
        ):
            log_return = math.log(momentum.price_now / momentum.open_reference_price)
            sigma_tau = self.config.annual_vol * math.sqrt(remaining_seconds / SECONDS_PER_YEAR)
            d_value = log_return / sigma_tau if sigma_tau > 0 else 0.0
            fair_yes = _norm_cdf(d_value)
            edge = fair_yes - market_yes_price
            if abs(edge) < self.config.fair_value_min_edge:
                self._log(
                    "fast_loop_skip "
                    f"reason=fair_value_edge edge={edge:.4f} "
                    f"threshold={self.config.fair_value_min_edge:.4f}"
                )
                return None, None, None
            side = "yes" if edge > 0 else "no"
            rationale = (
                f"fair_yes={fair_yes:.3f} market_yes={market_yes_price:.3f} "
                f"edge={edge:+.3f} d={d_value:.2f}"
            )
            return side, abs(edge), rationale

        if momentum.direction == "up":
            side = "yes"
            edge = (0.50 + self.config.entry_threshold) - market_yes_price
            rationale = (
                f"{self.config.asset} up {momentum.momentum_pct:+.3f}% "
                f"while yes_mid={market_yes_price:.3f}"
            )
            return side, edge, rationale

        side = "no"
        edge = market_yes_price - (0.50 - self.config.entry_threshold)
        rationale = (
            f"{self.config.asset} down {momentum.momentum_pct:+.3f}% "
            f"while yes_mid={market_yes_price:.3f}"
        )
        return side, edge, rationale

    def _execute(self, decision: FastLoopDecision) -> str | None:
        mode = self.config.buy_mode.strip().lower()
        if mode == "market":
            return self._execution.place_market_buy(
                token_id=decision.token_id,
                amount_usdc=decision.amount_usd,
                order_type=self.config.market_buy_order_type,
            )

        shares = decision.amount_usd / decision.execution_price
        client_order_id = _new_client_order_id(decision.market.condition_id, decision.side)
        return self._execution.place_limit_buy(
            token_id=decision.token_id,
            price=_clamp_price(decision.execution_price),
            size=shares,
            client_order_id=client_order_id,
        )

    def _lookup_fee_rate(self, token_id: str) -> int:
        query = urlencode({"token_id": token_id})
        try:
            payload = _http_json(
                f"{self.config.fee_rate_url}?{query}",
                timeout_seconds=5.0,
            )
        except Exception:
            return 0
        if not isinstance(payload, Mapping):
            return 0
        return int(_to_float(payload.get("base_fee")) or 0)

    def _place_take_profit_limit_sell(
        self,
        decision: FastLoopDecision,
        *,
        shares: float | None = None,
    ) -> str | None:
        if not self.config.take_profit_limit_sell:
            return None

        if self.config.buy_mode.strip().lower() != "market":
            self._log(
                "fast_loop_take_profit_skip "
                f"reason=unsupported_buy_mode buy_mode={self.config.buy_mode}"
            )
            return None

        if decision.execution_price <= 0:
            self._log("fast_loop_take_profit_skip reason=invalid_execution_price")
            return None

        simulation = decision.exit_simulation
        if simulation is None:
            self._log("fast_loop_take_profit_skip reason=missing_exit_simulation")
            return None

        target_price = simulation.exit_price
        resolved_shares = shares if shares is not None else simulation.shares
        if resolved_shares < MIN_SHARES_PER_ORDER:
            self._log(
                "fast_loop_take_profit_skip "
                f"reason=order_too_small shares={resolved_shares:.4f}"
            )
            return None

        client_order_id = _new_client_order_id(decision.market.condition_id, f"{decision.side}-tp")
        self._log(
            "fast_loop_take_profit "
            f"token_id={decision.token_id} size={resolved_shares:.4f} "
            f"price={target_price:.3f} post_only={str(self.config.take_profit_post_only).lower()}"
        )
        return self._execution.place_limit_sell(
            token_id=decision.token_id,
            price=target_price,
            size=resolved_shares,
            client_order_id=client_order_id,
            post_only=self.config.take_profit_post_only,
        )

    def _simulate_take_profit_exit(
        self,
        *,
        token_id: str,
        entry_price: float,
        amount_usd: float,
    ) -> ExitSimulation | None:
        if entry_price <= 0:
            return None

        book = _summarize_top_of_book(self._execution, token_id)
        if book is None:
            return None

        shares = round(amount_usd / entry_price, 4)
        if shares <= 0:
            return None

        desired_price = _clamp_price(entry_price + max(self.config.take_profit_price_delta, 0.0))
        step = max(self.config.take_profit_price_step, 0.001)
        exit_price = max(desired_price, book.best_ask)
        mode = "resting"
        immediate_fill = False

        if self.config.take_profit_aggressive:
            if book.best_bid >= desired_price:
                exit_price = _clamp_price(book.best_bid)
                mode = "cross_best_bid"
                immediate_fill = True
            else:
                inside_spread = _clamp_price(max(book.best_bid + step, desired_price))
                if inside_spread < book.best_ask:
                    exit_price = inside_spread
                    mode = "inside_spread"
                else:
                    exit_price = _clamp_price(max(desired_price, book.best_ask))
                    mode = "join_best_ask"
        else:
            immediate_fill = exit_price <= book.best_bid

        projected_pnl_usd = round((exit_price - entry_price) * shares, 6)
        projected_pnl_pct = round(((exit_price / entry_price) - 1.0) * 100.0, 4)
        mark_to_bid_pnl_usd = round((book.best_bid - entry_price) * shares, 6)
        mark_to_bid_pnl_pct = round(((book.best_bid / entry_price) - 1.0) * 100.0, 4)
        return ExitSimulation(
            exit_price=exit_price,
            shares=shares,
            best_bid=book.best_bid,
            best_ask=book.best_ask,
            projected_pnl_usd=projected_pnl_usd,
            projected_pnl_pct=projected_pnl_pct,
            mark_to_bid_pnl_usd=mark_to_bid_pnl_usd,
            mark_to_bid_pnl_pct=mark_to_bid_pnl_pct,
            immediate_fill=immediate_fill,
            mode=mode,
        )

    def _simulate_take_profit_exit_for_position(
        self,
        *,
        position: OpenPosition,
    ) -> ExitSimulation | None:
        if position.entry_price <= 0 or position.shares <= 0:
            return None

        book = _summarize_top_of_book(self._execution, position.token_id)
        if book is None:
            return None

        desired_price = _clamp_price(position.entry_price + max(self.config.take_profit_price_delta, 0.0))
        step = max(self.config.take_profit_price_step, 0.001)
        exit_price = max(desired_price, book.best_ask)
        mode = "resting"
        immediate_fill = False

        if self.config.take_profit_aggressive:
            if book.best_bid >= desired_price:
                exit_price = _clamp_price(book.best_bid)
                mode = "cross_best_bid"
                immediate_fill = True
            else:
                inside_spread = _clamp_price(max(book.best_bid + step, desired_price))
                if inside_spread < book.best_ask:
                    exit_price = inside_spread
                    mode = "inside_spread"
                else:
                    exit_price = _clamp_price(max(desired_price, book.best_ask))
                    mode = "join_best_ask"
        else:
            immediate_fill = exit_price <= book.best_bid

        projected_pnl_usd = round((exit_price - position.entry_price) * position.shares, 6)
        projected_pnl_pct = round(((exit_price / position.entry_price) - 1.0) * 100.0, 4)
        mark_to_bid_pnl_usd = round((book.best_bid - position.entry_price) * position.shares, 6)
        mark_to_bid_pnl_pct = round(((book.best_bid / position.entry_price) - 1.0) * 100.0, 4)
        return ExitSimulation(
            exit_price=exit_price,
            shares=position.shares,
            best_bid=book.best_bid,
            best_ask=book.best_ask,
            projected_pnl_usd=projected_pnl_usd,
            projected_pnl_pct=projected_pnl_pct,
            mark_to_bid_pnl_usd=mark_to_bid_pnl_usd,
            mark_to_bid_pnl_pct=mark_to_bid_pnl_pct,
            immediate_fill=immediate_fill,
            mode=mode,
        )

    def _position_reversal(
        self,
        *,
        position: OpenPosition,
        momentum: MomentumSnapshot | None,
    ) -> bool:
        if not self.config.exit_on_reversal or momentum is None:
            return False
        if abs(momentum.momentum_pct) < self.config.exit_reversal_momentum_pct:
            return False
        if position.side == "yes":
            return momentum.direction == "down"
        return momentum.direction == "up"

    def _force_exit_position(
        self,
        *,
        state: FastLoopState,
        position: OpenPosition,
        book: OrderBookSummary,
        now_utc: datetime,
        reason: str,
    ) -> FastLoopResult:
        if position.entry_price <= 0:
            self._log(
                "fast_loop_position_cleared "
                f"reason=invalid_entry_price condition_id={position.condition_id} "
                f"token_id={position.token_id} shares={position.shares:.4f}"
            )
            state.open_position = None
            return FastLoopResult(
                executed=False,
                dry_run=self._dry_run,
                reason="stale_position_cleared",
            )
        estimated_pnl_usd = round((book.best_bid - position.entry_price) * position.shares, 6)
        estimated_pnl_pct = round(((book.best_bid / position.entry_price) - 1.0) * 100.0, 4)
        self._log(
            "fast_loop_force_exit "
            f"condition_id={position.condition_id} reason={reason} "
            f"shares={position.shares:.4f} best_bid={book.best_bid:.3f} "
            f"estimated_pnl_usd={estimated_pnl_usd:+.4f} estimated_pnl_pct={estimated_pnl_pct:+.4f}"
        )

        order_id = None
        if not self._dry_run:
            if position.exit_order_id:
                try:
                    self._execution.cancel_market_orders(position.condition_id)
                    position.exit_order_id = None
                except Exception as exc:
                    self._log(f"fast_loop_cancel_error {_format_execution_exception(exc)}")
            sellable_shares = self._execution.get_token_sellable_shares(position.token_id)
            if sellable_shares is not None and sellable_shares <= 0:
                self._log(
                    "fast_loop_force_exit_waiting_inventory "
                    f"condition_id={position.condition_id} token_id={position.token_id}"
                )
                return FastLoopResult(
                    executed=False,
                    dry_run=False,
                    reason="waiting_inventory",
                )
            if sellable_shares is not None:
                position.shares = min(position.shares, sellable_shares)
            try:
                order_id = self._execution.place_market_sell(
                    token_id=position.token_id,
                    size=position.shares,
                    order_type=self.config.market_sell_order_type,
                )
            except Exception as exc:
                self._log(f"fast_loop_force_exit_error {_format_execution_exception(exc)}")
                return FastLoopResult(
                    executed=False,
                    dry_run=False,
                    reason="force_exit_error",
                )

        position.realized_pnl_usd += estimated_pnl_usd
        self._finalize_closed_position(state, position)
        state.open_position = None
        return FastLoopResult(
            executed=not self._dry_run,
            dry_run=self._dry_run,
            reason="position_forced_exit",
            order_id=order_id,
        )

    def _record_open_position(
        self,
        *,
        state: FastLoopState,
        decision: FastLoopDecision,
        now_utc: datetime,
        entry_order_id: str | None,
        inventory_before_shares: float | None,
        confirmed_shares: float | None,
        exit_order_id: str | None,
    ) -> None:
        shares = round(confirmed_shares or 0.0, 4)
        exit_price = decision.exit_simulation.exit_price if decision.exit_simulation is not None else None
        state.open_position = OpenPosition(
            condition_id=decision.market.condition_id,
            market_slug=decision.market.market_slug,
            token_id=decision.token_id,
            side=decision.side,
            question=decision.market.question,
            shares=shares,
            entry_price=decision.execution_price,
            amount_usd=decision.amount_usd,
            end_time_utc=decision.market.end_time_utc.isoformat(),
            entered_at_utc=now_utc.isoformat(),
            entry_order_id=entry_order_id,
            inventory_before_shares=round(max(inventory_before_shares or 0.0, 0.0), 6),
            awaiting_fill=shares <= 0,
            realized_pnl_usd=0.0,
            exit_order_id=exit_order_id,
            exit_price=exit_price,
        )

    def _confirmed_entry_shares(
        self,
        *,
        token_id: str,
        inventory_before_shares: float | None,
    ) -> float | None:
        sellable_shares = self._execution.get_token_sellable_shares(token_id)
        if sellable_shares is None:
            return None
        return round(max(sellable_shares - inventory_before_shares, 0.0), 4)

    def _refresh_open_position_inventory(self, position: OpenPosition) -> None:
        if not position.awaiting_fill:
            return
        confirmed_shares = self._confirmed_entry_shares(
            token_id=position.token_id,
            inventory_before_shares=position.inventory_before_shares,
        )
        if confirmed_shares is None or confirmed_shares <= 0:
            return
        if self._is_implausible_share_count(amount_usd=position.amount_usd, shares=confirmed_shares):
            self._log(
                "fast_loop_inventory_suspect "
                f"condition_id={position.condition_id} token_id={position.token_id} "
                f"amount_usd={position.amount_usd:.2f} shares={confirmed_shares:.4f}"
            )
            return
        position.shares = confirmed_shares
        position.awaiting_fill = False
        if position.amount_usd > 0 and confirmed_shares > 0:
            position.entry_price = round(position.amount_usd / confirmed_shares, 6)
        self._log(
            "fast_loop_entry_confirmed "
            f"condition_id={position.condition_id} token_id={position.token_id} "
            f"shares={position.shares:.4f} entry_price={position.entry_price:.3f}"
        )

    def _apply_pending_fills(self, state: FastLoopState) -> FastLoopResult | None:
        fills = self._fill_tracker.drain()
        if not fills or state.open_position is None:
            return None
        position = state.open_position
        for fill in fills:
            if fill.token_id != position.token_id:
                continue
            side = fill.side.strip().upper()
            size = max(fill.size, 0.0)
            if size <= 0:
                continue
            if side == "BUY" and position.awaiting_fill and fill.order_id == position.entry_order_id:
                position.shares = round(position.shares + size, 4)
                position.awaiting_fill = position.shares <= 0
                self._log(
                    "fast_loop_fill_reconciled "
                    f"kind=entry condition_id={position.condition_id} "
                    f"order_id={fill.order_id or 'na'} size={size:.4f} "
                    f"shares={position.shares:.4f}"
                )
                continue
            if side != "SELL":
                continue
            realized_exit_price = position.exit_price if position.exit_price is not None else position.entry_price
            position.realized_pnl_usd += self._estimate_realized_pnl(
                entry_price=position.entry_price,
                exit_price=realized_exit_price,
                shares=size,
            )
            position.shares = round(max(position.shares - size, 0.0), 4)
            self._log(
                "fast_loop_fill_reconciled "
                f"kind=exit condition_id={position.condition_id} "
                f"order_id={fill.order_id or 'na'} size={size:.4f} "
                f"shares={position.shares:.4f}"
            )
            if position.shares < MIN_SHARES_PER_ORDER:
                self._log(
                    "fast_loop_position_cleared "
                    f"reason=filled_exit_dust condition_id={position.condition_id} "
                    f"token_id={position.token_id} shares={position.shares:.4f}"
                )
                self._finalize_closed_position(state, position)
                state.open_position = None
                return FastLoopResult(
                    executed=False,
                    dry_run=self._dry_run,
                    reason="dust_position_cleared",
                )
        return None

    def _is_implausible_share_count(self, *, amount_usd: float, shares: float) -> bool:
        if amount_usd <= 0 or shares <= 0:
            return False
        # A token price below 0.001 is not a realistic execution price for this bot.
        max_reasonable_shares = amount_usd / 0.001
        return shares > max_reasonable_shares

    def _estimate_realized_pnl(self, *, entry_price: float, exit_price: float, shares: float) -> float:
        if entry_price <= 0 or shares <= 0:
            return 0.0
        return round((exit_price - entry_price) * shares, 6)

    def _finalize_closed_position(self, state: FastLoopState, position: OpenPosition) -> None:
        realized_pnl_usd = round(position.realized_pnl_usd, 6)
        state.realized_pnl_usd += realized_pnl_usd
        if realized_pnl_usd >= 0:
            state.wins += 1
        else:
            state.losses += 1
        self._log(
            "fast_loop_realized "
            f"condition_id={position.condition_id} realized_pnl_usd={realized_pnl_usd:+.4f} "
            f"entry_price={position.entry_price:.3f}"
        )

    def _log_take_profit_position_stats(
        self,
        position: OpenPosition,
        simulation: ExitSimulation,
    ) -> None:
        self._log(
            "fast_loop_position_stats "
            f"condition_id={position.condition_id} mode={simulation.mode} "
            f"exit_price={simulation.exit_price:.3f} shares={simulation.shares:.4f} "
            f"best_bid={simulation.best_bid:.3f} best_ask={simulation.best_ask:.3f} "
            f"immediate_fill={str(simulation.immediate_fill).lower()} "
            f"projected_pnl_usd={simulation.projected_pnl_usd:+.4f} "
            f"projected_pnl_pct={simulation.projected_pnl_pct:+.4f} "
            f"mark_to_bid_pnl_usd={simulation.mark_to_bid_pnl_usd:+.4f} "
            f"mark_to_bid_pnl_pct={simulation.mark_to_bid_pnl_pct:+.4f}"
        )

    def _log_state_stats(self, state: FastLoopState) -> None:
        self._log(
            "fast_loop_stats "
            f"spent_usd={state.spent_usd:.2f} trades={state.trades} "
            f"realized_pnl_usd={state.realized_pnl_usd:+.4f} "
            f"wins={state.wins} losses={state.losses} "
            f"open_position={str(state.open_position is not None).lower()}"
        )

    def _log_take_profit_stats(self, decision: FastLoopDecision) -> None:
        simulation = decision.exit_simulation
        if simulation is None:
            return

        self._log(
            "fast_loop_take_profit_stats "
            f"token_id={decision.token_id} mode={simulation.mode} "
            f"exit_price={simulation.exit_price:.3f} shares={simulation.shares:.4f} "
            f"best_bid={simulation.best_bid:.3f} best_ask={simulation.best_ask:.3f} "
            f"immediate_fill={str(simulation.immediate_fill).lower()} "
            f"projected_pnl_usd={simulation.projected_pnl_usd:+.4f} "
            f"projected_pnl_pct={simulation.projected_pnl_pct:+.4f} "
            f"mark_to_bid_pnl_usd={simulation.mark_to_bid_pnl_usd:+.4f} "
            f"mark_to_bid_pnl_pct={simulation.mark_to_bid_pnl_pct:+.4f}"
        )

    def _record_trade(
        self,
        *,
        state: FastLoopState,
        market: FastMarket,
        amount_usd: float,
        now_utc: datetime,
    ) -> None:
        state.spent_usd += amount_usd
        state.trades += 1
        state.last_trade_at_utc = now_utc.isoformat()
        state.traded_condition_ids[market.condition_id] = now_utc.isoformat()


def _http_json(url: str, *, timeout_seconds: float) -> Any:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "weather-bot-fast-loop/1.0"},
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        return json.loads(response.read().decode("utf-8"))


def _question_matches_asset(question: str, asset: str) -> bool:
    normalized = question.strip().lower()
    patterns = ASSET_PATTERNS.get(asset.strip().upper(), ())
    return any(pattern in normalized for pattern in patterns)


def _parse_question_window(question: str) -> str | None:
    match = re.search(
        r"(\d{1,2}:\d{2}(?:AM|PM))-(\d{1,2}:\d{2}(?:AM|PM))\s*ET$",
        question.strip(),
    )
    if match is None:
        return None
    start_raw, end_raw = match.group(1), match.group(2)
    try:
        start = datetime.strptime(start_raw, "%I:%M%p")
        end = datetime.strptime(end_raw, "%I:%M%p")
    except ValueError:
        return None
    delta_seconds = (end - start).total_seconds()
    if delta_seconds <= 0:
        delta_seconds += 24 * 60 * 60
    minutes = round(delta_seconds / 60.0)
    if minutes == 5:
        return "5m"
    if minutes == 15:
        return "15m"
    return None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    text = _non_empty_str(raw)
    if not text:
        return None
    try:
        return _to_utc_datetime(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def _extract_binary_tokens(raw_tokens: Any, *, outcomes: Any = None, clob_token_ids: Any = None) -> tuple[str, str] | None:
    if isinstance(raw_tokens, list):
        yes_token_id: str | None = None
        no_token_id: str | None = None
        fallback: list[str] = []
        for raw_token in raw_tokens:
            if not isinstance(raw_token, Mapping):
                continue
            token_id = _non_empty_str(raw_token.get("token_id") or raw_token.get("tokenId"))
            if not token_id:
                continue
            fallback.append(token_id)
            outcome = _non_empty_str(raw_token.get("outcome"), default="").lower()
            if outcome in {"yes", "up"} and yes_token_id is None:
                yes_token_id = token_id
            if outcome in {"no", "down"} and no_token_id is None:
                no_token_id = token_id

        if yes_token_id and no_token_id:
            return yes_token_id, no_token_id
        if len(fallback) >= 2:
            return fallback[0], fallback[1]

    parsed_ids: list[str] = []
    if isinstance(clob_token_ids, str):
        try:
            loaded = json.loads(clob_token_ids)
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, list):
            parsed_ids = [str(value) for value in loaded if str(value).strip()]
    elif isinstance(clob_token_ids, list):
        parsed_ids = [str(value) for value in clob_token_ids if str(value).strip()]

    parsed_outcomes: list[str] = []
    if isinstance(outcomes, str):
        try:
            loaded = json.loads(outcomes)
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, list):
            parsed_outcomes = [str(value).strip().lower() for value in loaded if str(value).strip()]
    elif isinstance(outcomes, list):
        parsed_outcomes = [str(value).strip().lower() for value in outcomes if str(value).strip()]

    if len(parsed_ids) >= 2:
        if len(parsed_outcomes) >= 2:
            pairs = list(zip(parsed_outcomes, parsed_ids))
            yes_token_id = next((token_id for outcome, token_id in pairs if outcome in {"yes", "up"}), None)
            no_token_id = next((token_id for outcome, token_id in pairs if outcome in {"no", "down"}), None)
            if yes_token_id and no_token_id:
                return yes_token_id, no_token_id
        return parsed_ids[0], parsed_ids[1]
    return None


def _build_fast_market(row: Any, *, asset: str, window: str) -> FastMarket | None:
    if not isinstance(row, Mapping):
        return None
    if not bool(row.get("active", True)):
        return None
    if bool(row.get("closed", False)):
        return None
    accepting_orders = row.get("accepting_orders", row.get("acceptingOrders", True))
    if not bool(accepting_orders):
        return None

    question = str(row.get("question") or "").strip()
    if not _question_matches_asset(question, asset):
        return None
    if _parse_question_window(question) != window:
        return None

    end_time = _parse_iso_datetime(
        row.get("end_date_iso") or row.get("endDate") or row.get("end_time")
    )
    if end_time is None:
        return None

    token_ids = _extract_binary_tokens(
        row.get("tokens"),
        outcomes=row.get("outcomes"),
        clob_token_ids=row.get("clobTokenIds"),
    )
    if token_ids is None:
        return None

    condition_id = _non_empty_str(row.get("condition_id") or row.get("conditionId"))
    slug = _non_empty_str(row.get("market_slug") or row.get("slug"))
    if not condition_id or not slug:
        return None

    taker_base_fee = int(_to_float(row.get("taker_base_fee") or row.get("takerBaseFee") or 0) or 0)
    return FastMarket(
        condition_id=condition_id,
        question=question,
        market_slug=slug,
        yes_token_id=token_ids[0],
        no_token_id=token_ids[1],
        end_time_utc=end_time,
        taker_base_fee_bps=taker_base_fee,
    )


def _candidate_fast_market_slugs(*, asset: str, window: str, now_utc: datetime | None = None) -> tuple[str, ...]:
    prefix = ASSET_SLUG_PREFIX.get(asset.strip().upper())
    if prefix is None:
        return ()
    now = _to_utc_datetime(now_utc or datetime.now(UTC)).astimezone(NEW_YORK_TZ)
    window_minutes = 5 if window == "5m" else 15
    aligned_minute = (now.minute // window_minutes) * window_minutes
    aligned_start = now.replace(minute=aligned_minute, second=0, microsecond=0)
    offsets = (-window_minutes, 0, window_minutes, window_minutes * 2, window_minutes * 3)
    slugs: list[str] = []
    seen: set[str] = set()
    for offset in offsets:
        start = aligned_start + timedelta(minutes=offset)
        end = start + timedelta(minutes=window_minutes)
        slug = f"{prefix}-{window}-{int(end.timestamp())}"
        if slug in seen:
            continue
        slugs.append(slug)
        seen.add(slug)
    return tuple(slugs)


def _summarize_top_of_book(
    gateway: FastLoopExecutionGateway,
    token_id: str,
) -> OrderBookSummary | None:
    top = gateway.get_top_of_book((token_id,)).get(token_id)
    if top is None or top.best_bid is None or top.best_ask is None:
        return None

    depth_reader = getattr(gateway, "get_order_book_summary", None)
    if callable(depth_reader):
        payload = depth_reader(token_id)
        if isinstance(payload, Mapping):
            bid_depth = _to_float(payload.get("bid_depth_usd"))
            ask_depth = _to_float(payload.get("ask_depth_usd"))
        else:
            bid_depth = None
            ask_depth = None
    else:
        bid_depth = None
        ask_depth = None

    midpoint = (top.best_bid + top.best_ask) / 2.0
    spread_pct = (top.best_ask - top.best_bid) / midpoint if midpoint > 0 else 0.0
    return OrderBookSummary(
        best_bid=top.best_bid,
        best_ask=top.best_ask,
        spread_pct=spread_pct,
        bid_depth_usd=bid_depth,
        ask_depth_usd=ask_depth,
    )


def _minimum_fee_adjusted_edge(*, buy_price: float) -> float:
    effective_fee_rate = POLY_FEE_RATE * (buy_price * (1.0 - buy_price)) ** POLY_FEE_EXPONENT
    fee_per_share = buy_price * effective_fee_rate
    return (fee_per_share * 2.0) + 0.02


def _norm_cdf(value: float) -> float:
    a1 = 0.319381530
    a2 = -0.356563782
    a3 = 1.781477937
    a4 = -1.821255978
    a5 = 1.330274429
    k = 1.0 / (1.0 + 0.2316419 * abs(value))
    poly = k * (a1 + k * (a2 + k * (a3 + k * (a4 + k * a5))))
    normal = 1.0 - math.exp(-0.5 * value * value) * poly / math.sqrt(2.0 * math.pi)
    return normal if value >= 0 else 1.0 - normal


def _to_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _non_empty_str(value: Any, default: str | None = None) -> str | None:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _encode_open_position(position: OpenPosition | None) -> Mapping[str, Any] | None:
    if position is None:
        return None
    return {
        "condition_id": position.condition_id,
        "market_slug": position.market_slug,
        "token_id": position.token_id,
        "side": position.side,
        "question": position.question,
        "shares": round(position.shares, 6),
        "entry_price": round(position.entry_price, 6),
        "amount_usd": round(position.amount_usd, 6),
        "end_time_utc": position.end_time_utc,
        "entered_at_utc": position.entered_at_utc,
        "entry_order_id": position.entry_order_id,
        "inventory_before_shares": round(position.inventory_before_shares, 6),
        "awaiting_fill": position.awaiting_fill,
        "realized_pnl_usd": round(position.realized_pnl_usd, 6),
        "exit_order_id": position.exit_order_id,
        "exit_price": round(position.exit_price, 6) if position.exit_price is not None else None,
    }


def _decode_open_position(value: Any) -> OpenPosition | None:
    if not isinstance(value, Mapping):
        return None
    condition_id = _non_empty_str(value.get("condition_id"))
    market_slug = _non_empty_str(value.get("market_slug"))
    token_id = _non_empty_str(value.get("token_id"))
    side = _non_empty_str(value.get("side"))
    question = _non_empty_str(value.get("question"))
    end_time_utc = _non_empty_str(value.get("end_time_utc"))
    entered_at_utc = _non_empty_str(value.get("entered_at_utc"))
    shares = _to_float(value.get("shares"))
    entry_price = _to_float(value.get("entry_price"))
    amount_usd = _to_float(value.get("amount_usd"))
    if not all((condition_id, market_slug, token_id, side, question, end_time_utc, entered_at_utc)):
        return None
    if shares is None or entry_price is None or amount_usd is None:
        return None
    return OpenPosition(
        condition_id=condition_id,
        market_slug=market_slug,
        token_id=token_id,
        side=side,
        question=question,
        shares=shares,
        entry_price=entry_price,
        amount_usd=amount_usd,
        end_time_utc=end_time_utc,
        entered_at_utc=entered_at_utc,
        entry_order_id=_non_empty_str(value.get("entry_order_id")),
        inventory_before_shares=_to_float(value.get("inventory_before_shares")) or 0.0,
        awaiting_fill=bool(value.get("awaiting_fill", False)),
        realized_pnl_usd=_to_float(value.get("realized_pnl_usd")) or 0.0,
        exit_order_id=_non_empty_str(value.get("exit_order_id")),
        exit_price=_to_float(value.get("exit_price")),
    )


def _format_execution_exception(exc: Exception) -> str:
    error_type = type(exc).__name__
    status_code = getattr(exc, "status_code", None)
    error_msg = getattr(exc, "error_msg", None)
    rendered = str(error_msg if error_msg is not None else exc)
    lower = rendered.lower()

    likely_cause = "unknown"
    if status_code in {401, 403} or "invalid api key" in lower or "unauthorized" in lower:
        likely_cause = "auth"
    elif status_code == 400 or "price (" in lower or "min:" in lower or "invalid" in lower:
        likely_cause = "order_validation"
    elif "timeout" in lower:
        likely_cause = "timeout"
    elif "dns" in lower or "name or service not known" in lower:
        likely_cause = "dns"
    elif "request exception" in lower or "connection" in lower or "network" in lower:
        likely_cause = "network"

    message = rendered.replace("\n", " ").strip() or "na"
    return (
        f"error={error_type} status_code={status_code if status_code is not None else 'na'} "
        f"likely_cause={likely_cause} message={message}"
    )


def _clamp_price(price: float) -> float:
    return round(min(max(price, 0.001), 0.999), 3)


def _new_client_order_id(condition_id: str, side: str) -> str:
    suffix = uuid.uuid4().hex[:10]
    return f"fastloop-{condition_id}-{side}-{suffix}"

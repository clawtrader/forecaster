"""Reactive trading engine for one Polymarket weather market."""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable, Mapping, Protocol, Sequence

from weather_bot.trading.pilot_engine import TopOfBook, WeatherHighEvent
from weather_bot.wethr import (
    HighUpdate,
    WethrHighNotificationService,
    fetch_current_station_highs,
    station_units_by_code,
)
from weather_bot.wethr.entry_bucket import (
    EntryBucketRecommendation,
    apply_current_high_floor,
    recommend_entry_bucket_from_api,
)

POLYMARKET_CLOB_HOST = "https://clob.polymarket.com"
POLYMARKET_MARKET_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
POLYMARKET_USER_WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/user"

Logger = Callable[[str], None]
ForecastProvider = Callable[..., EntryBucketRecommendation]


def default_forecast_provider(**kwargs: object) -> EntryBucketRecommendation:
    return recommend_entry_bucket_from_api(**kwargs)


@dataclass(frozen=True, slots=True)
class ReactiveEngineConfig:
    """Configuration for reactive mode."""

    condition_id: str
    station_code: str
    wethr_api_key: str
    bucket_token_ids: Mapping[int, str]
    held_bucket: int | None = None
    held_size: float = 0.0
    order_size: float = 5.0
    buy_size_sequence: tuple[float, ...] | None = None
    buy_mode: str = "limit"
    rebalance_mode: str = "sell_first"
    market_buy_amount_usd: float | None = None
    market_buy_order_type: str = "FAK"
    market_sell_order_type: str = "FOK"
    min_edge: float = 0.03
    target_local_date: str | None = None
    forecast_models: tuple[str, ...] | None = None
    logics: tuple[str, ...] = ("wu", "nws")
    trigger_sources: tuple[str, ...] = ("new_high",)
    high_poll_seconds: float = 20.0
    buy_only: bool = True
    forecast_refresh_seconds: float = 900.0
    market_ws_url: str = POLYMARKET_MARKET_WS_URL
    user_ws_url: str = POLYMARKET_USER_WS_URL
    log_market_events: bool = False
    log_user_events: bool = False
    log_push_events: bool = False


@dataclass(frozen=True, slots=True)
class UserWsAuth:
    """Authentication payload for Polymarket user WS channel."""

    api_key: str
    secret: str
    passphrase: str


@dataclass(frozen=True, slots=True)
class MarketBookEvent:
    """Best bid/ask update from market WS."""

    token_id: str
    best_bid: float | None
    best_ask: float | None
    as_of_utc: str


@dataclass(frozen=True, slots=True)
class UserFillEvent:
    """User fill/position delta update parsed from user WS."""

    token_id: str
    side: str
    size: float
    order_id: str | None = None
    as_of_utc: str | None = None


class ReactiveExecutionGateway(Protocol):
    """Execution and fallback market-data interface."""

    def websocket_auth(self) -> UserWsAuth:
        """Return user WS auth credentials."""

    def get_top_of_book(self, token_ids: Sequence[str]) -> Mapping[str, TopOfBook]:
        """Fetch current top of book by token."""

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
        """Place immediate market buy by USDC notional."""

    def place_market_sell(
        self,
        *,
        token_id: str,
        size: float,
        order_type: str = "FOK",
    ) -> str | None:
        """Place immediate sell order."""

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

    def cancel_market_orders(self, condition_id: str) -> None:
        """Cancel all open orders for one market."""

    def is_order_open(
        self,
        *,
        order_id: str,
        condition_id: str,
        token_id: str | None = None,
    ) -> bool | None:
        """Return whether an order is still open, if it can be determined."""


@dataclass(slots=True)
class InMemoryReactiveExecutionGateway:
    """Local dry-run gateway for tests and development."""

    books: dict[str, TopOfBook] = field(default_factory=dict)
    book_depths: dict[str, tuple[float, float]] = field(default_factory=dict)
    placed_buys: list[tuple[str, float, float, str]] = field(default_factory=list)
    placed_market_buys: list[tuple[str, float, str]] = field(default_factory=list)
    placed_sells: list[tuple[str, float]] = field(default_factory=list)
    placed_limit_sells: list[tuple[str, float, float, str, bool]] = field(default_factory=list)
    canceled_markets: list[str] = field(default_factory=list)
    collateral_available_usdc: float | None = 1_000.0
    token_sellable_shares: dict[str, float] = field(default_factory=dict)
    open_order_ids: set[str] = field(default_factory=set)

    def websocket_auth(self) -> UserWsAuth:
        return UserWsAuth(api_key="dry", secret="dry", passphrase="dry")

    def get_top_of_book(self, token_ids: Sequence[str]) -> Mapping[str, TopOfBook]:
        return {token_id: self.books[token_id] for token_id in token_ids if token_id in self.books}

    def get_order_book_summary(self, token_id: str, levels: int = 5) -> Mapping[str, float] | None:
        del levels
        top = self.books.get(token_id)
        if top is None or top.best_bid is None or top.best_ask is None:
            return None
        bid_depth_usd, ask_depth_usd = self.book_depths.get(token_id, (0.0, 0.0))
        midpoint = (top.best_bid + top.best_ask) / 2.0
        spread_pct = (top.best_ask - top.best_bid) / midpoint if midpoint > 0 else 0.0
        return {
            "best_bid": top.best_bid,
            "best_ask": top.best_ask,
            "spread_pct": spread_pct,
            "bid_depth_usd": bid_depth_usd,
            "ask_depth_usd": ask_depth_usd,
        }

    def set_book(
        self,
        token_id: str,
        *,
        bid: float | None,
        ask: float | None,
        bid_depth_usd: float = 0.0,
        ask_depth_usd: float = 0.0,
    ) -> None:
        self.books[token_id] = TopOfBook(
            token_id=token_id,
            best_bid=bid,
            best_ask=ask,
            as_of_utc=datetime.now(UTC).isoformat(),
        )
        self.book_depths[token_id] = (bid_depth_usd, ask_depth_usd)

    def place_limit_buy(
        self,
        *,
        token_id: str,
        price: float,
        size: float,
        client_order_id: str,
    ) -> str:
        self.placed_buys.append((token_id, price, size, client_order_id))
        order_id = f"dry-buy-{len(self.placed_buys)}"
        self.open_order_ids.add(order_id)
        return order_id

    def place_market_buy(
        self,
        *,
        token_id: str,
        amount_usdc: float,
        order_type: str = "FAK",
    ) -> str:
        self.placed_market_buys.append((token_id, amount_usdc, order_type))
        return f"dry-market-buy-{len(self.placed_market_buys)}"

    def place_market_sell(
        self,
        *,
        token_id: str,
        size: float,
        order_type: str = "FOK",
    ) -> str:
        self.placed_sells.append((token_id, size))
        return f"dry-sell-{len(self.placed_sells)}"

    def place_limit_sell(
        self,
        *,
        token_id: str,
        price: float,
        size: float,
        client_order_id: str,
        post_only: bool = False,
    ) -> str:
        self.placed_limit_sells.append((token_id, price, size, client_order_id, post_only))
        order_id = f"dry-limit-sell-{len(self.placed_limit_sells)}"
        self.open_order_ids.add(order_id)
        return order_id

    def cancel_market_orders(self, condition_id: str) -> None:
        self.open_order_ids.clear()
        self.canceled_markets.append(condition_id)

    def is_order_open(
        self,
        *,
        order_id: str,
        condition_id: str,
        token_id: str | None = None,
    ) -> bool:
        del condition_id, token_id
        return order_id in self.open_order_ids

    def get_collateral_available_usdc(self) -> float | None:
        return self.collateral_available_usdc

    def get_token_sellable_shares(self, token_id: str) -> float | None:
        return self.token_sellable_shares.get(token_id)


class PyClobExecutionGateway:
    """Polymarket CLOB execution gateway using py-clob-client."""

    def __init__(
        self,
        *,
        private_key: str,
        api_key: str | None = None,
        api_secret: str | None = None,
        api_passphrase: str | None = None,
        chain_id: int = 137,
        signature_type: int = 0,
        funder: str | None = None,
        host: str = POLYMARKET_CLOB_HOST,
    ) -> None:
        try:
            from py_clob_client.client import ClobClient
            from py_clob_client.clob_types import (
                ApiCreds,
                AssetType,
                BalanceAllowanceParams,
                MarketOrderArgs,
                OpenOrderParams,
                OrderArgs,
                OrderType,
            )
            from py_clob_client.order_builder.constants import BUY, SELL
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise RuntimeError(
                "py-clob-client is required. Install it with: .venv/bin/pip install py-clob-client"
            ) from exc

        self._AssetType = AssetType
        self._BalanceAllowanceParams = BalanceAllowanceParams
        self._OpenOrderParams = OpenOrderParams
        self._OrderArgs = OrderArgs
        self._MarketOrderArgs = MarketOrderArgs
        self._OrderType = OrderType
        self._BUY = BUY
        self._SELL = SELL

        kwargs: dict[str, Any] = {
            "key": private_key,
            "chain_id": chain_id,
            "signature_type": signature_type,
        }
        if funder:
            kwargs["funder"] = funder
        self._client = ClobClient(host, **kwargs)
        provided = [bool(api_key), bool(api_secret), bool(api_passphrase)]
        if any(provided) and not all(provided):
            raise ValueError(
                "Provide all API credential fields together: api_key, api_secret, api_passphrase."
            )

        if all(provided):
            assert api_key is not None and api_secret is not None and api_passphrase is not None
            try:
                creds = ApiCreds(
                    api_key=api_key,
                    api_secret=api_secret,
                    api_passphrase=api_passphrase,
                )
            except TypeError:
                creds = ApiCreds(
                    key=api_key,
                    secret=api_secret,
                    passphrase=api_passphrase,
                )
            ws_auth = UserWsAuth(api_key=api_key, secret=api_secret, passphrase=api_passphrase)
        else:
            creds = self._client.create_or_derive_api_creds()
            ws_auth = UserWsAuth(
                api_key=str(getattr(creds, "api_key", getattr(creds, "key", ""))),
                secret=str(getattr(creds, "api_secret", getattr(creds, "secret", ""))),
                passphrase=str(getattr(creds, "api_passphrase", getattr(creds, "passphrase", ""))),
            )

        self._client.set_api_creds(creds)
        self._ws_auth = ws_auth

    def websocket_auth(self) -> UserWsAuth:
        return self._ws_auth

    def get_top_of_book(self, token_ids: Sequence[str]) -> Mapping[str, TopOfBook]:
        books: dict[str, TopOfBook] = {}
        for token_id in token_ids:
            try:
                raw_book = self._client.get_order_book(_normalize_token_id(token_id))
            except Exception as exc:
                if _is_missing_order_book_error(exc):
                    continue
                raise
            best_bid = _best_price(getattr(raw_book, "bids", None), pick="max")
            best_ask = _best_price(getattr(raw_book, "asks", None), pick="min")
            books[token_id] = TopOfBook(
                token_id=token_id,
                best_bid=best_bid,
                best_ask=best_ask,
                as_of_utc=datetime.now(UTC).isoformat(),
            )
        return books

    def get_order_book_summary(self, token_id: str, levels: int = 5) -> Mapping[str, float] | None:
        try:
            raw_book = self._client.get_order_book(_normalize_token_id(token_id))
        except Exception as exc:
            if _is_missing_order_book_error(exc):
                return None
            raise
        bids = _normalize_order_levels(getattr(raw_book, "bids", None))
        asks = _normalize_order_levels(getattr(raw_book, "asks", None))
        if not bids or not asks:
            return None

        best_bid = max(level["price"] for level in bids)
        best_ask = min(level["price"] for level in asks)
        midpoint = (best_bid + best_ask) / 2.0
        spread_pct = (best_ask - best_bid) / midpoint if midpoint > 0 else 0.0
        bid_depth_usd = sum(level["price"] * level["size"] for level in bids[:levels])
        ask_depth_usd = sum(level["price"] * level["size"] for level in asks[:levels])
        return {
            "best_bid": best_bid,
            "best_ask": best_ask,
            "spread_pct": spread_pct,
            "bid_depth_usd": bid_depth_usd,
            "ask_depth_usd": ask_depth_usd,
        }

    def place_limit_buy(
        self,
        *,
        token_id: str,
        price: float,
        size: float,
        client_order_id: str,
    ) -> str | None:
        order = self._OrderArgs(
            token_id=_normalize_token_id(token_id),
            price=price,
            size=size,
            side=self._BUY,
        )
        signed = self._client.create_order(order)
        response = self._client.post_order(signed, self._OrderType.GTC)
        return _extract_order_id(response) or client_order_id

    def place_market_buy(
        self,
        *,
        token_id: str,
        amount_usdc: float,
        order_type: str = "FAK",
    ) -> str | None:
        resolved_order_type = self._resolve_order_type(order_type)
        order = self._MarketOrderArgs(
            token_id=_normalize_token_id(token_id),
            amount=amount_usdc,
            side=self._BUY,
            order_type=resolved_order_type,
        )
        signed = self._client.create_market_order(order)
        response = self._client.post_order(signed, resolved_order_type)
        return _extract_order_id(response)

    def place_market_sell(
        self,
        *,
        token_id: str,
        size: float,
        order_type: str = "FOK",
    ) -> str | None:
        resolved_order_type = self._resolve_order_type(order_type)
        order = self._MarketOrderArgs(
            token_id=_normalize_token_id(token_id),
            amount=size,
            side=self._SELL,
            order_type=resolved_order_type,
        )
        signed = self._client.create_market_order(order)
        response = self._client.post_order(signed, resolved_order_type)
        return _extract_order_id(response)

    def place_limit_sell(
        self,
        *,
        token_id: str,
        price: float,
        size: float,
        client_order_id: str,
        post_only: bool = False,
    ) -> str | None:
        order = self._OrderArgs(
            token_id=_normalize_token_id(token_id),
            price=price,
            size=size,
            side=self._SELL,
        )
        signed = self._client.create_order(order)
        response = self._client.post_order(signed, self._OrderType.GTC, post_only=post_only)
        return _extract_order_id(response) or client_order_id

    def cancel_market_orders(self, condition_id: str) -> None:
        self._client.cancel_market_orders(market=condition_id)

    def is_order_open(
        self,
        *,
        order_id: str,
        condition_id: str,
        token_id: str | None = None,
    ) -> bool | None:
        try:
            params_kwargs: dict[str, Any] = {"market": condition_id}
            if token_id:
                params_kwargs["asset_id"] = _normalize_token_id(token_id)
            orders = self._client.get_orders(self._OpenOrderParams(**params_kwargs))
        except Exception:
            return None
        for order in orders:
            if not isinstance(order, Mapping):
                continue
            current_id = _extract_order_id(order)
            if current_id == order_id:
                return True
        return False

    def get_collateral_available_usdc(self) -> float | None:
        try:
            return _parse_balance_allowance_available(
                self._client.get_balance_allowance(
                    self._BalanceAllowanceParams(asset_type=self._AssetType.COLLATERAL)
                )
            )
        except Exception:
            return None

    def get_token_sellable_shares(self, token_id: str) -> float | None:
        try:
            return _parse_balance_allowance_available(
                self._client.get_balance_allowance(
                    self._BalanceAllowanceParams(
                        asset_type=self._AssetType.CONDITIONAL,
                        token_id=_normalize_token_id(token_id),
                    )
                )
            )
        except Exception:
            return None

    def _resolve_order_type(self, order_type: str) -> Any:
        normalized = order_type.strip().upper()
        resolved = getattr(self._OrderType, normalized, None)
        if resolved is None:
            raise ValueError(f"Unsupported order type '{order_type}'")
        return resolved


class PolymarketMarketChannel:
    """Market WS consumer for Polymarket token order book updates."""

    def __init__(
        self,
        *,
        url: str,
        token_ids: Sequence[str],
        log_events: bool = False,
        logger: Logger | None = None,
    ) -> None:
        self._url = url
        self._token_ids = tuple(token_ids)
        self._token_id_set = set(self._token_ids)
        self._log_events = log_events
        self._log = logger or (lambda message: print(message))

    async def run_forever(
        self,
        on_event: Callable[[MarketBookEvent], None],
        *,
        stop: asyncio.Event,
    ) -> None:
        ws_connect = _resolve_websocket_connect()
        delay = 1.0
        while not stop.is_set():
            try:
                self._log(
                    f"market_ws_connecting url={self._url} token_count={len(self._token_ids)}"
                )
                async with ws_connect(
                    self._url,
                    ping_interval=30.0,
                    ping_timeout=30.0,
                    close_timeout=10.0,
                ) as websocket:
                    subscribe_payload = {
                        "type": "market",
                        "assets_ids": list(self._token_ids),
                        "initial_dump": True,
                    }
                    await websocket.send(
                        json.dumps(
                            subscribe_payload
                        )
                    )
                    self._log(
                        f"market_ws_connected subscribed_assets={len(subscribe_payload['assets_ids'])}"
                    )
                    ping_task = asyncio.create_task(_ping_loop(websocket, stop=stop))
                    try:
                        async for raw in websocket:
                            parsed = parse_market_ws_events(raw)
                            events = [event for event in parsed if event.token_id in self._token_id_set]
                            dropped_count = len(parsed) - len(events)
                            if self._log_events and dropped_count > 0:
                                self._log(f"market_ws_event_dropped count={dropped_count}")
                            if self._log_events and events:
                                for event in events:
                                    self._log(
                                        "market_ws_event "
                                        f"token={event.token_id} bid={event.best_bid} ask={event.best_ask} "
                                        f"as_of={event.as_of_utc}"
                                    )
                            for event in events:
                                on_event(event)
                    finally:
                        await _cancel_task(ping_task)
                delay = 1.0
            except Exception as exc:  # pragma: no cover - network path
                self._log(f"market_ws_disconnected error={type(exc).__name__} message={exc}")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)


class PolymarketUserChannel:
    """User WS consumer for fills/order lifecycle updates."""

    def __init__(
        self,
        *,
        url: str,
        condition_id: str,
        auth: UserWsAuth,
        log_events: bool = False,
        logger: Logger | None = None,
    ) -> None:
        self._url = url
        self._condition_id = condition_id
        self._auth = auth
        self._log_events = log_events
        self._log = logger or (lambda message: print(message))

    async def run_forever(
        self,
        on_fill: Callable[[UserFillEvent], None],
        *,
        stop: asyncio.Event,
    ) -> None:
        ws_connect = _resolve_websocket_connect()
        delay = 1.0
        while not stop.is_set():
            try:
                self._log(
                    f"user_ws_connecting url={self._url} condition_id={self._condition_id}"
                )
                async with ws_connect(
                    self._url,
                    ping_interval=30.0,
                    ping_timeout=30.0,
                    close_timeout=10.0,
                ) as websocket:
                    subscribe_payload = {
                        "auth": {
                            "apiKey": self._auth.api_key,
                            "secret": self._auth.secret,
                            "passphrase": self._auth.passphrase,
                        },
                        "type": "user",
                        "markets": [self._condition_id],
                        "initial_dump": True,
                    }
                    await websocket.send(
                        json.dumps(
                            subscribe_payload
                        )
                    )
                    self._log(
                        f"user_ws_connected subscribed_markets={len(subscribe_payload['markets'])}"
                    )
                    ping_task = asyncio.create_task(_ping_loop(websocket, stop=stop))
                    try:
                        async for raw in websocket:
                            fills = parse_user_fill_events(raw)
                            if self._log_events and fills:
                                for fill in fills:
                                    self._log(
                                        "user_ws_fill_event "
                                        f"token={fill.token_id} side={fill.side} size={fill.size:.4f} "
                                        f"order_id={fill.order_id}"
                                    )
                            for fill in fills:
                                on_fill(fill)
                    finally:
                        await _cancel_task(ping_task)
                delay = 1.0
            except Exception as exc:  # pragma: no cover - network path
                self._log(f"user_ws_disconnected error={type(exc).__name__} message={exc}")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)


class ReactiveModeEngine:
    """Event-driven rotation engine for manual-entry weather trading."""

    def __init__(
        self,
        config: ReactiveEngineConfig,
        *,
        execution_gateway: ReactiveExecutionGateway,
        forecast_provider: ForecastProvider = default_forecast_provider,
        logger: Logger | None = None,
    ) -> None:
        self.config = config
        self._execution = execution_gateway
        self._forecast_provider = forecast_provider
        self._log = logger or (lambda message: print(message))

        self._bucket_token_ids = {
            int(bucket): _normalize_token_id(token)
            for bucket, token in config.bucket_token_ids.items()
        }
        self._token_bucket_ids = {token: bucket for bucket, token in self._bucket_token_ids.items()}
        self._quotes: dict[str, TopOfBook] = {}
        self._queue: asyncio.Queue[WeatherHighEvent] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None

        self._bucket_probabilities: tuple[tuple[int, float], ...] = ()
        self._station_units: str = "celsius"
        self._current_high: float | None = None
        self._last_forecast_refresh: float = 0.0

        self._held_bucket = config.held_bucket
        self._held_size = config.held_size
        self._rotation_count = 0
        self._trigger_sources = _normalize_trigger_sources(config.trigger_sources)
        self._wethr_logics = _normalize_wethr_logics(config.logics)
        self._buy_mode = config.buy_mode.strip().lower()
        if self._buy_mode not in {"limit", "market"}:
            raise ValueError("buy_mode must be 'limit' or 'market'")
        self._rebalance_mode = config.rebalance_mode.strip().lower()
        if self._rebalance_mode not in {"sell_first", "buy_first"}:
            raise ValueError("rebalance_mode must be 'sell_first' or 'buy_first'")

    @property
    def held_bucket(self) -> int | None:
        return self._held_bucket

    @property
    def held_size(self) -> float:
        return self._held_size

    @property
    def current_high(self) -> float | None:
        return self._current_high

    async def initialize(self) -> None:
        recommendation = self._forecast_provider(
            api_key=self.config.wethr_api_key,
            station_code=self.config.station_code,
            target_local_date=self.config.target_local_date,
            models=self.config.forecast_models,
        )
        self._station_units = recommendation.station_units
        self._current_high = recommendation.current_high
        self._bucket_probabilities = tuple(recommendation.bucket_probabilities)
        self._last_forecast_refresh = time.monotonic()
        self._log(
            "reactive_init "
            f"station={self.config.station_code} held_bucket={self._held_bucket} "
            f"held_size={self._held_size:.4f} current_high={self._current_high}"
        )

    async def run_forever(self) -> None:
        await self.initialize()
        self._loop = asyncio.get_running_loop()
        stop = asyncio.Event()

        weather_thread = self._start_wethr_listener_thread()
        auth = self._execution.websocket_auth()
        market_channel = PolymarketMarketChannel(
            url=self.config.market_ws_url,
            token_ids=tuple(self._bucket_token_ids.values()),
            log_events=self.config.log_market_events,
            logger=self._log,
        )
        user_channel = PolymarketUserChannel(
            url=self.config.user_ws_url,
            condition_id=self.config.condition_id,
            auth=auth,
            log_events=self.config.log_user_events,
            logger=self._log,
        )

        market_task = asyncio.create_task(
            market_channel.run_forever(self._on_market_event, stop=stop)
        )
        user_task = asyncio.create_task(user_channel.run_forever(self._on_user_fill, stop=stop))
        poll_task: asyncio.Task[Any] | None = None
        if self.config.high_poll_seconds > 0:
            poll_task = asyncio.create_task(self._poll_highs_forever(stop))
        try:
            while True:
                try:
                    event = await self._next_weather_event()
                except asyncio.TimeoutError:
                    await self._refresh_forecast()
                    continue
                await self._handle_weather_high(event)
                if self._forecast_due() and self._queue.empty():
                    await self._refresh_forecast()
        finally:  # pragma: no cover - shutdown path
            stop.set()
            market_task.cancel()
            user_task.cancel()
            if poll_task is not None:
                poll_task.cancel()
            if weather_thread.is_alive():
                self._log("wethr_listener_shutdown=deferred")

    async def _refresh_forecast(self) -> None:
        recommendation = self._forecast_provider(
            api_key=self.config.wethr_api_key,
            station_code=self.config.station_code,
            target_local_date=self.config.target_local_date,
            models=self.config.forecast_models,
        )
        self._bucket_probabilities = tuple(recommendation.bucket_probabilities)
        self._current_high = recommendation.current_high or self._current_high
        self._last_forecast_refresh = time.monotonic()
        self._log(
            "reactive_forecast_refresh "
            f"bucket={recommendation.recommended_bucket} current_high={self._current_high}"
        )

    async def _poll_highs_forever(self, stop: asyncio.Event) -> None:
        interval_seconds = max(self.config.high_poll_seconds, 1.0)
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
                return
            except asyncio.TimeoutError:
                pass

            try:
                snapshots = await asyncio.to_thread(self._poll_current_highs)
            except Exception as exc:
                self._log(
                    "wethr_poll_error "
                    f"station={self.config.station_code} error={type(exc).__name__} message={exc}"
                )
                continue

            for snapshot in snapshots:
                if snapshot.station_code != self.config.station_code:
                    continue
                value_native = _convert_units(
                    snapshot.value,
                    from_units=snapshot.units,
                    to_units=self._station_units,
                )
                if self._current_high is not None and value_native <= self._current_high:
                    continue
                self._log(
                    "wethr_poll_high "
                    f"station={snapshot.station_code} logic={snapshot.logic} "
                    f"high={value_native:.3f} units={self._station_units} "
                    f"time_utc={snapshot.time_of_high_utc or ''}"
                )
                self.submit_weather_high(
                    WeatherHighEvent(
                        station_code=snapshot.station_code,
                        value=snapshot.value,
                        units=snapshot.units,
                        source=f"observation:{snapshot.logic}",
                        event_id=None,
                        observed_at_utc=snapshot.time_of_high_utc,
                    )
                )

    def _poll_current_highs(self) -> list[Any]:
        snapshots: list[Any] = []
        for logic in self._wethr_logics:
            snapshots.extend(
                fetch_current_station_highs(
                    api_key=self.config.wethr_api_key,
                    stations=(self.config.station_code,),
                    logic=logic,
                )
            )
        return snapshots

    def _start_wethr_listener_thread(self) -> threading.Thread:
        service = WethrHighNotificationService(
            api_key=self.config.wethr_api_key,
            stations=(self.config.station_code,),
            logics=self._wethr_logics,
            station_units=station_units_by_code(),
        )

        def _callback(update: HighUpdate) -> None:
            event = WeatherHighEvent(
                station_code=update.station_code,
                value=update.value,
                units=update.units,
                source=f"{update.source_event}:{update.logic}",
                event_id=update.source_event_id,
                observed_at_utc=update.observation_time_utc,
            )
            self.submit_weather_high(event)

        def _on_push_event(event_name: str, payload: Mapping[str, Any], event_id: str | None) -> None:
            if not self.config.log_push_events:
                return
            station_code = _first_str(payload, "station_code", default=self.config.station_code) or ""
            payload_logic = _first_str(payload, "logic", default="").lower() or ""
            if payload_logic and payload_logic not in self._wethr_logics:
                return
            payload_timestamp = _first_str(payload, "timestamp", default="") or ""
            resolved_logic = payload_logic or ",".join(self._wethr_logics)
            value_summary = _push_value_summary(
                event_name=event_name,
                payload=payload,
                logic=payload_logic or self._wethr_logics[0],
            )
            self._log(
                "wethr_push_event "
                f"event={event_name} station={station_code} logic={resolved_logic} "
                f"event_id={event_id or ''} timestamp={payload_timestamp}"
                f"{f' {value_summary}' if value_summary else ''}"
            )

        thread = threading.Thread(
            target=lambda: service.run(
                _callback,
                emit_startup_highs=True,
                on_push_event=_on_push_event,
            ),
            daemon=True,
            name="wethr-high-listener",
        )
        thread.start()
        return thread

    def submit_weather_high(self, event: WeatherHighEvent) -> None:
        if self._loop:
            if _running_on_loop_thread(self._loop):
                self._queue.put_nowait(event)
            else:
                self._loop.call_soon_threadsafe(self._queue.put_nowait, event)

    def _on_market_event(self, event: MarketBookEvent) -> None:
        if self._loop:
            if _running_on_loop_thread(self._loop):
                self._apply_market_event(event)
            else:
                self._loop.call_soon_threadsafe(self._apply_market_event, event)

    def _on_user_fill(self, event: UserFillEvent) -> None:
        if self._loop:
            if _running_on_loop_thread(self._loop):
                self._apply_user_fill(event)
            else:
                self._loop.call_soon_threadsafe(self._apply_user_fill, event)

    async def _next_weather_event(self) -> WeatherHighEvent:
        timeout = self._forecast_wait_timeout()
        if timeout is None:
            return await self._queue.get()
        return await asyncio.wait_for(self._queue.get(), timeout=timeout)

    def _apply_market_event(self, event: MarketBookEvent) -> None:
        self._quotes[event.token_id] = TopOfBook(
            token_id=event.token_id,
            best_bid=event.best_bid,
            best_ask=event.best_ask,
            as_of_utc=event.as_of_utc,
        )

    def _apply_user_fill(self, fill: UserFillEvent) -> None:
        bucket = self._token_bucket_ids.get(fill.token_id)
        if bucket is None:
            return

        size = max(fill.size, 0.0)
        side = fill.side.strip().upper()
        if side == "BUY":
            if self._held_bucket == bucket:
                self._held_size += size
            else:
                self._held_bucket = bucket
                self._held_size = size
        elif side == "SELL" and self._held_bucket == bucket:
            self._held_size = max(self._held_size - size, 0.0)
            if self._held_size == 0.0:
                self._held_bucket = None

        self._log(
            "user_fill "
            f"bucket={bucket} side={side} size={size:.4f} held_bucket={self._held_bucket} "
            f"held_size={self._held_size:.4f}"
        )

    async def _handle_weather_high(self, event: WeatherHighEvent) -> None:
        if event.station_code != self.config.station_code:
            return
        source_raw = event.source.strip().lower()
        source = source_raw.split(":", 1)[0]
        if source not in self._trigger_sources:
            self._log(
                "weather_event_ignored "
                f"station={event.station_code} source={event.source}"
            )
            return
        value_native = _convert_units(
            event.value, from_units=event.units, to_units=self._station_units
        )
        self._current_high = max(self._current_high or value_native, value_native)
        bucket_step = _bucket_step(tuple(self._bucket_token_ids.keys()))
        floor_bucket = _floor_bucket(self._current_high, bucket_step=bucket_step)
        self._bucket_probabilities = apply_current_high_floor(
            self._bucket_probabilities,
            current_high=float(floor_bucket) if floor_bucket is not None else None,
        )
        self._log(
            "weather_high "
            f"station={event.station_code} high={value_native:.3f} units={self._station_units} "
            f"source={source_raw}"
        )
        await self._rebalance(reason=source_raw)

    async def _rebalance(self, *, reason: str) -> None:
        bucket_step = _bucket_step(tuple(self._bucket_token_ids.keys()))
        floor_bucket = _floor_bucket(self._current_high, bucket_step=bucket_step)

        if self._held_bucket is not None:
            if not _bucket_invalidated(
                bucket=self._held_bucket,
                current_high=self._current_high,
                bucket_step=bucket_step,
            ):
                self._log(
                    "rebalance_hold "
                    f"bucket={self._held_bucket} reason=held_still_valid "
                    f"current_high={self._current_high}"
                )
                return

        target_bucket = self._select_target_bucket(floor_bucket=floor_bucket)
        if target_bucket is None:
            self._log("rebalance_skip reason=no_target_bucket")
            return

        if self.config.buy_only:
            if self._held_bucket == target_bucket:
                self._log(f"rebalance_hold bucket={target_bucket} reason={reason}")
                return
            await self._enter_bucket(target_bucket=target_bucket, reason=reason)
            return

        if self._held_bucket is not None and self._rebalance_mode == "buy_first":
            previous_bucket = self._held_bucket
            previous_size = self._held_size
            if not await self._enter_bucket(
                target_bucket=target_bucket,
                reason=reason,
            ):
                return
            self._execution.cancel_market_orders(self.config.condition_id)
            if not await self._exit_position(
                bucket=previous_bucket,
                size=previous_size,
                clear_if_current=False,
            ):
                self._log(
                    "rebalance_unwind_warning "
                    f"bucket={previous_bucket} size={previous_size:.4f} reason=post_buy_unwind_failed"
                )
            return

        if self._held_bucket is not None:
            self._execution.cancel_market_orders(self.config.condition_id)
            if not await self._exit_current_position():
                self._log("rebalance_skip reason=exit_failed")
                return

        if self._held_bucket == target_bucket:
            self._log(f"rebalance_hold bucket={target_bucket} reason={reason}")
            return

        await self._enter_bucket(target_bucket=target_bucket, reason=reason)

    async def _exit_current_position(self) -> bool:
        if self._held_bucket is None or self._held_size <= 0:
            return True
        return await self._exit_position(
            bucket=self._held_bucket,
            size=self._held_size,
            clear_if_current=True,
        )

    async def _exit_position(
        self,
        *,
        bucket: int,
        size: float,
        clear_if_current: bool,
    ) -> bool:
        if size <= 0:
            return True

        token_id = self._bucket_token_ids.get(bucket)
        if not token_id:
            return False

        try:
            order_id = self._execution.place_market_sell(
                token_id=token_id,
                size=size,
                order_type=self.config.market_sell_order_type,
            )
        except Exception as exc:
            self._log(
                "rebalance_sell_error "
                f"bucket={bucket} token={token_id} size={size:.4f} "
                f"error={type(exc).__name__} message={exc}"
            )
            return False
        self._log(
            "rebalance_sell "
            f"order_id={order_id} bucket={bucket} token={token_id} "
            f"size={size:.4f}"
        )
        if clear_if_current and self._held_bucket == bucket:
            self._held_bucket = None
            self._held_size = 0.0
        return True

    async def _enter_bucket(self, *, target_bucket: int, reason: str) -> bool:
        probability = _probability_for_bucket(self._bucket_probabilities, target_bucket)
        token_id = self._bucket_token_ids.get(target_bucket)
        if not token_id:
            self._log(f"rebalance_skip reason=missing_token bucket={target_bucket}")
            return False

        top = self._quotes.get(token_id) or self._execution.get_top_of_book((token_id,)).get(
            token_id
        )
        if not top or top.best_ask is None:
            self._log(f"rebalance_skip reason=missing_ask bucket={target_bucket} token={token_id}")
            return False

        edge = probability - top.best_ask
        if edge < self.config.min_edge:
            self._log(
                "rebalance_skip "
                f"reason=edge_below_threshold bucket={target_bucket} edge={edge:.4f} "
                f"threshold={self.config.min_edge:.4f}"
            )
            return False

        buy_size = self._next_buy_size()
        if buy_size <= 0:
            self._log(
                "rebalance_skip "
                f"reason=invalid_buy_size bucket={target_bucket} buy_size={buy_size}"
            )
            return False

        if self._buy_mode == "market":
            if self.config.market_buy_amount_usd is not None:
                amount_usdc = float(self.config.market_buy_amount_usd)
            else:
                amount_usdc = top.best_ask * buy_size
            if amount_usdc <= 0:
                self._log(
                    "rebalance_skip "
                    f"reason=invalid_market_notional bucket={target_bucket} amount_usdc={amount_usdc}"
                )
                return False
            try:
                order_id = self._execution.place_market_buy(
                    token_id=token_id,
                    amount_usdc=amount_usdc,
                    order_type=self.config.market_buy_order_type,
                )
            except Exception as exc:
                self._log(
                    "rebalance_buy_error "
                    f"bucket={target_bucket} token={token_id} mode=market "
                    f"amount_usdc={amount_usdc:.4f} error={type(exc).__name__} message={exc}"
                )
                return False
            estimated_shares = amount_usdc / top.best_ask if top.best_ask > 0 else buy_size
            self._held_bucket = target_bucket
            self._held_size = estimated_shares
            self._rotation_count += 1
            self._log(
                "rebalance_buy "
                f"order_id={order_id} bucket={target_bucket} token={token_id} mode=market "
                f"shares_est={estimated_shares:.4f} amount_usdc={amount_usdc:.4f} ask={top.best_ask:.3f} "
                f"edge={edge:.4f} reason={reason}"
            )
            return True

        try:
            order_id = self._execution.place_limit_buy(
                token_id=token_id,
                price=_clamp_price(top.best_ask),
                size=buy_size,
                client_order_id=_new_client_order_id(self.config.condition_id, target_bucket),
            )
        except Exception as exc:
            self._log(
                "rebalance_buy_error "
                f"bucket={target_bucket} token={token_id} mode=limit "
                f"error={type(exc).__name__} message={exc}"
            )
            return False
        self._held_bucket = target_bucket
        self._held_size = buy_size
        self._rotation_count += 1
        self._log(
            "rebalance_buy "
            f"order_id={order_id} bucket={target_bucket} token={token_id} mode=limit "
            f"shares={buy_size:.4f} ask={top.best_ask:.3f} edge={edge:.4f} reason={reason}"
        )
        return True

    def _next_buy_size(self) -> float:
        sequence = tuple(value for value in (self.config.buy_size_sequence or ()) if value > 0)
        if sequence:
            index = min(self._rotation_count, len(sequence) - 1)
            return float(sequence[index])
        return float(self.config.order_size)

    def _select_target_bucket(self, *, floor_bucket: int | None) -> int | None:
        mapped_buckets = sorted(self._bucket_token_ids.keys())
        if not mapped_buckets:
            return None

        for bucket, _prob in self._bucket_probabilities:
            if bucket not in self._bucket_token_ids:
                continue
            if floor_bucket is None or bucket >= floor_bucket:
                return bucket

        for bucket in mapped_buckets:
            if floor_bucket is None or bucket >= floor_bucket:
                return bucket

        return None

    def _forecast_due(self) -> bool:
        if self.config.forecast_refresh_seconds <= 0:
            return False
        return (
            time.monotonic() - self._last_forecast_refresh
        ) >= self.config.forecast_refresh_seconds

    def _forecast_wait_timeout(self) -> float | None:
        if self.config.forecast_refresh_seconds <= 0:
            return None
        remaining = self.config.forecast_refresh_seconds - (
            time.monotonic() - self._last_forecast_refresh
        )
        return max(remaining, 0.0)


async def _ping_loop(websocket: Any, *, stop: asyncio.Event) -> None:
    while not stop.is_set():
        await asyncio.sleep(10.0)
        try:
            await websocket.send("PING")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - network path
            if type(exc).__name__ in {"ConnectionClosed", "ConnectionClosedOK", "ConnectionClosedError"}:
                return
            raise


async def _cancel_task(task: asyncio.Task[Any] | None) -> None:
    if task is None:
        return
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def parse_market_ws_events(raw: str) -> list[MarketBookEvent]:
    payload = _safe_json(raw)
    objects = _message_objects(payload)
    events: list[MarketBookEvent] = []
    for item in objects:
        events.extend(_parse_market_message_object(item))
    return events


def parse_user_fill_events(raw: str) -> list[UserFillEvent]:
    payload = _safe_json(raw)
    objects = _message_objects(payload)
    fills: list[UserFillEvent] = []
    for item in objects:
        token_id = _first_str(item, "asset_id", "assetId", "token_id", "tokenID")
        if not token_id:
            continue
        token_id = _normalize_token_id(token_id)

        side = _first_str(item, "side", "taker_side", default="")
        size = _first_float(item, "filled_size", "match_size", "size")
        if not side or size is None or size <= 0:
            continue

        fills.append(
            UserFillEvent(
                token_id=token_id,
                side=side,
                size=size,
                order_id=_first_str(item, "order_id", "id"),
                as_of_utc=_first_str(item, "timestamp"),
            )
        )
    return fills


def _resolve_websocket_connect() -> Any:
    try:
        from websockets.asyncio.client import connect
    except ImportError:  # pragma: no cover - fallback path
        from websockets import connect
    return connect


def _safe_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def _message_objects(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            return [obj for obj in payload["data"] if isinstance(obj, dict)]
        if isinstance(payload.get("data"), dict):
            return [payload["data"]]
        return [payload]
    if isinstance(payload, list):
        return [obj for obj in payload if isinstance(obj, dict)]
    return []


def _extract_side_price(payload: Mapping[str, Any], key: str, *, pick: str) -> float | None:
    side = payload.get(key)
    if not isinstance(side, list):
        return None
    prices = []
    for level in side:
        if isinstance(level, Mapping):
            price = _first_float(level, "price")
        elif isinstance(level, (list, tuple)) and level:
            price = _to_float(level[0])
        else:
            price = _to_float(level)
        if price is not None:
            prices.append(price)
    if not prices:
        return None
    return max(prices) if pick == "max" else min(prices)


def _parse_market_message_object(payload: Mapping[str, Any]) -> list[MarketBookEvent]:
    event_type = _first_str(payload, "event_type", "type", default="").lower()
    timestamp = _parse_market_timestamp(payload)

    if event_type == "price_change":
        changes = payload.get("price_changes")
        if not isinstance(changes, list):
            return []

        events: list[MarketBookEvent] = []
        for change in changes:
            if not isinstance(change, Mapping):
                continue
            event = _build_market_event(change, timestamp=timestamp)
            if event:
                events.append(event)
        return events

    event = _build_market_event(payload, timestamp=timestamp)
    return [event] if event else []


def _build_market_event(payload: Mapping[str, Any], *, timestamp: str) -> MarketBookEvent | None:
    token_id = _first_str(payload, "asset_id", "assetId", "token_id", "tokenID")
    if not token_id:
        return None
    token_id = _normalize_token_id(token_id)

    best_bid = _extract_side_price(payload, "bids", pick="max")
    if best_bid is None:
        best_bid = _extract_side_price(payload, "buys", pick="max")
    if best_bid is None:
        best_bid = _to_float(payload.get("best_bid")) or _to_float(payload.get("bestBid"))

    best_ask = _extract_side_price(payload, "asks", pick="min")
    if best_ask is None:
        best_ask = _extract_side_price(payload, "sells", pick="min")
    if best_ask is None:
        best_ask = _to_float(payload.get("best_ask")) or _to_float(payload.get("bestAsk"))

    trade_side = _first_str(payload, "side", default="").upper()
    trade_price = _first_float(payload, "price")
    if trade_price is not None:
        if trade_side == "BUY" and best_bid is None:
            best_bid = trade_price
        if trade_side == "SELL" and best_ask is None:
            best_ask = trade_price

    if best_bid is None and best_ask is None:
        return None

    return MarketBookEvent(
        token_id=token_id,
        best_bid=best_bid,
        best_ask=best_ask,
        as_of_utc=timestamp,
    )


def _parse_market_timestamp(payload: Mapping[str, Any]) -> str:
    raw_timestamp = _first_str(payload, "timestamp", "matchtime", "last_update")
    if raw_timestamp:
        numeric = _to_float(raw_timestamp)
        if numeric is not None:
            if numeric > 1_000_000_000_000:
                return datetime.fromtimestamp(numeric / 1000.0, tz=UTC).isoformat()
            if numeric > 1_000_000_000:
                return datetime.fromtimestamp(numeric, tz=UTC).isoformat()
        return raw_timestamp
    return datetime.now(UTC).isoformat()


def _best_price(levels: Any, *, pick: str) -> float | None:
    if levels is None:
        return None
    if not isinstance(levels, list):
        levels = [levels]
    prices = []
    for level in levels:
        if isinstance(level, Mapping):
            price = _first_float(level, "price")
        else:
            price = _to_float(getattr(level, "price", None))
        if price is not None:
            prices.append(price)
    if not prices:
        return None
    return max(prices) if pick == "max" else min(prices)


def _normalize_order_levels(levels: Any) -> list[dict[str, float]]:
    if levels is None:
        return []
    if not isinstance(levels, list):
        levels = [levels]
    normalized: list[dict[str, float]] = []
    for level in levels:
        if isinstance(level, Mapping):
            price = _first_float(level, "price")
            size = _first_float(level, "size")
        else:
            price = _to_float(getattr(level, "price", None))
            size = _to_float(getattr(level, "size", None))
        if price is None or size is None:
            continue
        normalized.append({"price": price, "size": size})
    return normalized


def _extract_order_id(payload: Any) -> str | None:
    if isinstance(payload, Mapping):
        for key in ("orderID", "order_id", "id"):
            value = payload.get(key)
            if value:
                return str(value)
    return None


def _parse_balance_allowance_available(payload: Any) -> float | None:
    if not isinstance(payload, Mapping):
        return None

    balance = _parse_balance_allowance_value(
        payload,
        decimal_keys=("balance_decimal", "available_balance_decimal"),
        raw_keys=("available_balance", "balance", "available"),
    )
    allowance = _parse_balance_allowance_value(
        payload,
        decimal_keys=("allowance_decimal", "available_allowance_decimal"),
        raw_keys=("available_allowance", "allowance"),
    )
    if balance is None and allowance is None:
        return None
    if allowance is None:
        return balance
    if balance is None:
        return allowance
    return min(balance, allowance)


def _parse_balance_allowance_value(
    payload: Mapping[str, Any],
    *,
    decimal_keys: Sequence[str],
    raw_keys: Sequence[str],
) -> float | None:
    for key in decimal_keys:
        value = payload.get(key)
        parsed = _to_float(value)
        if parsed is not None:
            return parsed

    for key in raw_keys:
        value = payload.get(key)
        parsed = _parse_scaled_balance_value(value)
        if parsed is not None:
            return parsed
    return None


def _parse_scaled_balance_value(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if "." in text:
            return _to_float(text)
        if text.isdigit():
            return int(text) / 1_000_000.0
        return _to_float(text)
    if isinstance(value, int):
        return value / 1_000_000.0
    if isinstance(value, float):
        return value
    return _to_float(value)


def _is_missing_order_book_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    error_msg = getattr(exc, "error_msg", None)
    rendered = str(error_msg if error_msg is not None else exc).lower()
    return status_code == 404 and "no orderbook exists" in rendered


def _normalize_token_id(token_id: str) -> str:
    value = token_id.strip()
    if value.lower().startswith("0x"):
        try:
            return str(int(value, 16))
        except ValueError:
            return value
    return value


def _first_str(payload: Mapping[str, Any], *keys: str, default: str | None = None) -> str | None:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def _first_float(payload: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = _to_float(payload.get(key))
        if value is not None:
            return value
    return None


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _floor_bucket(current_high: float | None, *, bucket_step: int = 1) -> int | None:
    if current_high is None:
        return None
    step = max(bucket_step, 1)
    return math.ceil(current_high) - (step - 1)


def _bucket_step(bucket_ids: Sequence[int]) -> int:
    ordered = sorted(set(int(value) for value in bucket_ids))
    if len(ordered) < 2:
        return 1
    deltas = [ordered[idx + 1] - ordered[idx] for idx in range(len(ordered) - 1)]
    positive = [delta for delta in deltas if delta > 0]
    if not positive:
        return 1
    return min(positive)


def _bucket_invalidated(*, bucket: int, current_high: float | None, bucket_step: int) -> bool:
    if current_high is None:
        return False
    step = max(bucket_step, 1)
    bucket_upper_bound = bucket + (step - 1)
    return current_high > bucket_upper_bound


def _probability_for_bucket(probabilities: Sequence[tuple[int, float]], bucket: int) -> float:
    for candidate_bucket, probability in probabilities:
        if candidate_bucket == bucket:
            return probability
    return 0.0


def _push_value_summary(*, event_name: str, payload: Mapping[str, Any], logic: str) -> str:
    event = event_name.strip().lower()
    parts: list[str] = []

    if event == "observation":
        obs_temp_f = _first_float(payload, "temperature_fahrenheit")
        obs_temp_c = _first_float(payload, "temperature_celsius")
        if obs_temp_f is not None:
            parts.append(f"obs_temp_f={obs_temp_f:.3f}")
        if obs_temp_c is not None:
            parts.append(f"obs_temp_c={obs_temp_c:.3f}")

        high_block = payload.get("wethr_high")
        if isinstance(high_block, Mapping):
            logic_block = high_block.get(logic)
            if isinstance(logic_block, Mapping):
                high_f = _first_float(logic_block, "value_f")
                high_c = _first_float(logic_block, "value_c")
                if high_f is not None:
                    parts.append(f"wethr_high_f={high_f:.3f}")
                if high_c is not None:
                    parts.append(f"wethr_high_c={high_c:.3f}")
                high_time = _first_str(logic_block, "time_utc")
                if high_time:
                    parts.append(f"high_time_utc={high_time}")

        obs_time = _first_str(payload, "observation_time_utc")
        if obs_time:
            parts.append(f"observation_time_utc={obs_time}")
        return " ".join(parts)

    if event in {"new_high", "new_low"}:
        value_f = _first_float(payload, "value_f")
        value_c = _first_float(payload, "value_c")
        prev_f = _first_float(payload, "prev_value_f")
        prev_c = _first_float(payload, "prev_value_c")
        if value_f is not None:
            parts.append(f"value_f={value_f:.3f}")
        if value_c is not None:
            parts.append(f"value_c={value_c:.3f}")
        if prev_f is not None:
            parts.append(f"prev_value_f={prev_f:.3f}")
        if prev_c is not None:
            parts.append(f"prev_value_c={prev_c:.3f}")
        obs_time = _first_str(payload, "observation_time_utc")
        if obs_time:
            parts.append(f"observation_time_utc={obs_time}")
        return " ".join(parts)

    if event in {"dsm", "cli"}:
        high_f = _first_float(payload, "high_f")
        high_c = _first_float(payload, "high_c")
        if high_f is not None:
            parts.append(f"high_f={high_f:.3f}")
        if high_c is not None:
            parts.append(f"high_c={high_c:.3f}")
        high_time = _first_str(payload, "high_time_utc")
        if high_time:
            parts.append(f"high_time_utc={high_time}")
        return " ".join(parts)

    return ""


def _normalize_wethr_logics(logics: Sequence[str]) -> tuple[str, ...]:
    allowed = {"wu", "nws"}
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in logics:
        logic = str(raw).strip().lower()
        if not logic or logic in seen:
            continue
        if logic not in allowed:
            raise ValueError(f"Unsupported logic '{logic}'. Allowed: {sorted(allowed)}")
        normalized.append(logic)
        seen.add(logic)
    if not normalized:
        raise ValueError("logics must include at least one logic")
    return tuple(normalized)


def _normalize_trigger_sources(sources: Sequence[str]) -> frozenset[str]:
    allowed = {"new_high", "observation", "dsm", "cli"}
    normalized = {str(source).strip().lower() for source in sources if str(source).strip()}
    if not normalized:
        raise ValueError("trigger_sources must include at least one source")
    unsupported = sorted(normalized - allowed)
    if unsupported:
        raise ValueError(
            f"Unsupported trigger source(s): {unsupported}. Allowed: {sorted(allowed)}"
        )
    return frozenset(normalized)


def _running_on_loop_thread(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


def _convert_units(value: float, *, from_units: str, to_units: str) -> float:
    src = from_units.strip().lower()
    dst = to_units.strip().lower()
    if src == dst:
        return value
    if src == "fahrenheit" and dst == "celsius":
        return (value - 32.0) * (5.0 / 9.0)
    if src == "celsius" and dst == "fahrenheit":
        return (value * (9.0 / 5.0)) + 32.0
    raise ValueError(f"Unsupported unit conversion {from_units} -> {to_units}")


def _clamp_price(price: float) -> float:
    return round(min(max(price, 0.001), 0.999), 3)


def _new_client_order_id(condition_id: str, bucket: int) -> str:
    suffix = uuid.uuid4().hex[:10]
    return f"reactive-{condition_id}-{bucket}-{suffix}"

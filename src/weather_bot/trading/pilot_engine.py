"""Pilot trading engine scaffold for one weather market."""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Callable, Mapping, Protocol, Sequence

from weather_bot.wethr.entry_bucket import (
    EntryBucketRecommendation,
    apply_current_high_floor,
    recommend_entry_bucket_from_api,
)


@dataclass(frozen=True, slots=True)
class PilotEngineConfig:
    """Configuration for single-market pilot trading."""

    market_id: str
    station_code: str
    wethr_api_key: str
    bucket_token_ids: Mapping[int, str]
    target_local_date: str | None = None
    forecast_models: tuple[str, ...] | None = None
    min_edge: float = 0.06
    order_size: float = 5.0
    poll_interval_seconds: float = 2.0
    forecast_refresh_seconds: float = 900.0
    dry_run: bool = True


@dataclass(frozen=True, slots=True)
class TopOfBook:
    """Top-of-book snapshot for one token."""

    token_id: str
    best_bid: float | None
    best_ask: float | None
    as_of_utc: str


@dataclass(frozen=True, slots=True)
class WeatherHighEvent:
    """Single weather-high update in station-native units."""

    station_code: str
    value: float
    units: str
    source: str
    event_id: str | None = None
    observed_at_utc: str | None = None


@dataclass(frozen=True, slots=True)
class OrderIntent:
    """Order intent selected by the decision engine."""

    bucket: int
    token_id: str
    side: str
    price: float
    size: float
    probability: float
    edge: float
    reason: str
    client_order_id: str


@dataclass(slots=True)
class ActiveOrder:
    """Tracking record for currently active order."""

    bucket: int
    token_id: str
    order_id: str
    client_order_id: str


class MarketDataGateway(Protocol):
    """Interface for market data providers."""

    async def snapshot_top_of_book(self, token_ids: Sequence[str]) -> Mapping[str, TopOfBook]:
        """Return top-of-book for each requested token id."""


class AccountGateway(Protocol):
    """Interface for order and position management."""

    async def place_limit_order(self, intent: OrderIntent) -> str:
        """Place an order and return a gateway order id."""

    async def cancel_order(self, order_id: str) -> None:
        """Cancel one order by gateway order id."""


ForecastProvider = Callable[..., EntryBucketRecommendation]
Logger = Callable[[str], None]


def default_forecast_provider(**kwargs: object) -> EntryBucketRecommendation:
    """Default forecast provider backed by Wethr API."""

    return recommend_entry_bucket_from_api(**kwargs)


@dataclass(slots=True)
class InMemoryMarketDataGateway:
    """Simple quote container used for dry-run and tests."""

    _quotes: dict[str, TopOfBook] = field(default_factory=dict)

    def set_quote(self, token_id: str, best_bid: float | None, best_ask: float | None) -> None:
        self._quotes[token_id] = TopOfBook(
            token_id=token_id,
            best_bid=best_bid,
            best_ask=best_ask,
            as_of_utc=datetime.now(UTC).isoformat(),
        )

    async def snapshot_top_of_book(self, token_ids: Sequence[str]) -> Mapping[str, TopOfBook]:
        return {token: quote for token, quote in self._quotes.items() if token in token_ids}


@dataclass(slots=True)
class InMemoryAccountGateway:
    """Dry-run account gateway that records place/cancel operations."""

    placed_orders: list[OrderIntent] = field(default_factory=list)
    canceled_order_ids: list[str] = field(default_factory=list)
    _order_counter: int = 0

    async def place_limit_order(self, intent: OrderIntent) -> str:
        self.placed_orders.append(intent)
        self._order_counter += 1
        return f"dry-order-{self._order_counter}"

    async def cancel_order(self, order_id: str) -> None:
        self.canceled_order_ids.append(order_id)


class PilotTradingEngine:
    """Pilot orchestration loop for one market/station pair."""

    def __init__(
        self,
        config: PilotEngineConfig,
        *,
        market_gateway: MarketDataGateway,
        account_gateway: AccountGateway,
        forecast_provider: ForecastProvider = default_forecast_provider,
        logger: Logger | None = None,
    ) -> None:
        self.config = config
        self._bucket_token_ids = {
            int(bucket): token for bucket, token in config.bucket_token_ids.items()
        }
        self._market_gateway = market_gateway
        self._account_gateway = account_gateway
        self._forecast_provider = forecast_provider
        self._log = logger or (lambda message: print(message))

        self._current_high: float | None = None
        self._station_units: str = "celsius"
        self._bucket_probabilities: tuple[tuple[int, float], ...] = ()
        self._model_bucket: int | None = None
        self._active_order: ActiveOrder | None = None
        self._weather_events: list[WeatherHighEvent] = []
        self._last_forecast_refresh: float = 0.0

    @property
    def current_high(self) -> float | None:
        return self._current_high

    @property
    def model_bucket(self) -> int | None:
        return self._model_bucket

    @property
    def bucket_probabilities(self) -> tuple[tuple[int, float], ...]:
        return self._bucket_probabilities

    @property
    def active_order(self) -> ActiveOrder | None:
        return self._active_order

    async def initialize(self) -> None:
        await self.refresh_forecast(reason="startup")

    async def refresh_forecast(self, *, reason: str) -> None:
        recommendation = self._forecast_provider(
            api_key=self.config.wethr_api_key,
            station_code=self.config.station_code,
            target_local_date=self.config.target_local_date,
            models=self.config.forecast_models,
        )
        self._station_units = recommendation.station_units
        self._current_high = recommendation.current_high
        self._model_bucket = recommendation.recommended_bucket
        self._bucket_probabilities = tuple(recommendation.bucket_probabilities)
        self._last_forecast_refresh = time.monotonic()
        self._log(
            "forecast_refresh "
            f"reason={reason} station={recommendation.station_code} "
            f"bucket={recommendation.recommended_bucket} "
            f"current_high={recommendation.current_high}"
        )

    def submit_weather_high(self, event: WeatherHighEvent) -> None:
        """Queue weather-high event for next cycle."""

        self._weather_events.append(event)

    async def run(self, *, max_cycles: int | None = None) -> None:
        if not self._bucket_probabilities:
            await self.initialize()

        cycles = 0
        while True:
            cycles += 1
            self._drain_weather_events()
            if self._forecast_due():
                await self.refresh_forecast(reason="periodic")

            top_books = await self._market_gateway.snapshot_top_of_book(
                tuple(self._bucket_token_ids.values())
            )
            await self._evaluate_and_execute(top_books, reason="cycle")

            if max_cycles is not None and cycles >= max_cycles:
                return
            await asyncio.sleep(self.config.poll_interval_seconds)

    def _drain_weather_events(self) -> None:
        if not self._weather_events:
            return

        for event in self._weather_events:
            if event.station_code != self.config.station_code:
                continue
            value_native = _convert_units(
                event.value, from_units=event.units, to_units=self._station_units
            )
            self._current_high = max(self._current_high or value_native, value_native)
            self._bucket_probabilities = apply_current_high_floor(
                self._bucket_probabilities,
                current_high=self._current_high,
            )
            self._model_bucket = (
                self._bucket_probabilities[0][0] if self._bucket_probabilities else None
            )
            self._log(
                "weather_high "
                f"station={event.station_code} value={value_native:.2f} "
                f"units={self._station_units} source={event.source} "
                f"new_bucket={self._model_bucket}"
            )
        self._weather_events.clear()

    def _forecast_due(self) -> bool:
        if self.config.forecast_refresh_seconds <= 0:
            return False
        return (
            time.monotonic() - self._last_forecast_refresh
        ) >= self.config.forecast_refresh_seconds

    async def _evaluate_and_execute(
        self,
        top_books: Mapping[str, TopOfBook],
        *,
        reason: str,
    ) -> None:
        intent = self._build_best_order_intent(top_books, reason=reason)
        if intent is None:
            if self._active_order:
                await self._cancel_active_order(reason="edge_below_threshold")
            return

        if self._active_order and self._active_order.bucket == intent.bucket:
            self._log(
                f"order_hold bucket={intent.bucket} token={intent.token_id} reason=already_active"
            )
            return

        if self._active_order and self._active_order.bucket != intent.bucket:
            await self._cancel_active_order(reason="bucket_rotation")

        if self.config.dry_run:
            order_id = f"dry-{intent.client_order_id}"
            self._log(
                "order_dry_run "
                f"bucket={intent.bucket} token={intent.token_id} price={intent.price:.3f} "
                f"size={intent.size:.3f} edge={intent.edge:.4f} reason={intent.reason}"
            )
        else:
            order_id = await self._account_gateway.place_limit_order(intent)
            self._log(
                "order_placed "
                f"order_id={order_id} bucket={intent.bucket} token={intent.token_id} "
                f"price={intent.price:.3f} size={intent.size:.3f} edge={intent.edge:.4f}"
            )

        self._active_order = ActiveOrder(
            bucket=intent.bucket,
            token_id=intent.token_id,
            order_id=order_id,
            client_order_id=intent.client_order_id,
        )

    async def _cancel_active_order(self, *, reason: str) -> None:
        if not self._active_order:
            return
        order_id = self._active_order.order_id
        if not self.config.dry_run:
            await self._account_gateway.cancel_order(order_id)
        self._log(
            f"order_cancel order_id={order_id} bucket={self._active_order.bucket} reason={reason}"
        )
        self._active_order = None

    def _build_best_order_intent(
        self,
        top_books: Mapping[str, TopOfBook],
        *,
        reason: str,
    ) -> OrderIntent | None:
        best: tuple[int, float, TopOfBook, float] | None = None
        for bucket, probability in self._bucket_probabilities:
            token_id = self._bucket_token_ids.get(bucket)
            if not token_id:
                continue
            top = top_books.get(token_id)
            if top is None or top.best_ask is None:
                continue

            edge = probability - top.best_ask
            if best is None or edge > best[1]:
                best = (bucket, edge, top, probability)

        if best is None:
            self._log("decision_skip reason=no_quotes_or_tokens")
            return None

        bucket, edge, top, probability = best
        if edge < self.config.min_edge:
            self._log(
                "decision_skip "
                f"reason=edge_below_threshold bucket={bucket} edge={edge:.4f} "
                f"threshold={self.config.min_edge:.4f}"
            )
            return None

        ask = top.best_ask
        if ask is None:
            return None
        limit_price = _clamp_price(ask)

        return OrderIntent(
            bucket=bucket,
            token_id=top.token_id,
            side="BUY",
            price=limit_price,
            size=self.config.order_size,
            probability=probability,
            edge=edge,
            reason=reason,
            client_order_id=_new_client_order_id(self.config.market_id, bucket),
        )


def _new_client_order_id(market_id: str, bucket: int) -> str:
    suffix = uuid.uuid4().hex[:10]
    return f"pilot-{market_id}-{bucket}-{suffix}"


def _clamp_price(price: float) -> float:
    return round(min(max(price, 0.001), 0.999), 3)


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


def bucket_floor_for_high(value: float) -> int:
    """Return the first valid integer bucket for a reported high."""

    return math.floor(value) + 1

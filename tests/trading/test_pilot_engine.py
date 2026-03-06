from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from weather_bot.trading.pilot_engine import (
    InMemoryAccountGateway,
    InMemoryMarketDataGateway,
    PilotEngineConfig,
    PilotTradingEngine,
    WeatherHighEvent,
)
from weather_bot.wethr.entry_bucket import EntryBucketRecommendation


def _recommendation(
    *,
    bucket_probs: tuple[tuple[int, float], ...],
    recommended_bucket: int,
    station_units: str = "celsius",
    current_high: float | None = None,
) -> EntryBucketRecommendation:
    return EntryBucketRecommendation(
        station_code="EGLC",
        station_units=station_units,
        station_timezone="Europe/London",
        target_local_date="2026-03-07",
        as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
        current_high=current_high,
        recommended_bucket=recommended_bucket,
        expected_high=float(recommended_bucket),
        model_highs=(),
        models_missing=(),
        bucket_probabilities=bucket_probs,
    )


def test_engine_places_order_when_edge_is_positive() -> None:
    market = InMemoryMarketDataGateway()
    account = InMemoryAccountGateway()
    market.set_quote("token-15", best_bid=0.41, best_ask=0.43)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return _recommendation(bucket_probs=((15, 0.62),), recommended_bucket=15)

    engine = PilotTradingEngine(
        PilotEngineConfig(
            market_id="pilot-eglc",
            station_code="EGLC",
            wethr_api_key="test-key",
            bucket_token_ids={15: "token-15"},
            min_edge=0.05,
            dry_run=False,
        ),
        market_gateway=market,
        account_gateway=account,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.run(max_cycles=1))

    assert len(account.placed_orders) == 1
    placed = account.placed_orders[0]
    assert placed.bucket == 15
    assert placed.edge > 0.18


def test_engine_rotates_order_after_new_high() -> None:
    market = InMemoryMarketDataGateway()
    account = InMemoryAccountGateway()
    market.set_quote("token-15", best_bid=0.43, best_ask=0.45)
    market.set_quote("token-16", best_bid=0.38, best_ask=0.41)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return _recommendation(
            bucket_probs=((15, 0.55), (16, 0.45)),
            recommended_bucket=15,
            current_high=14.9,
        )

    engine = PilotTradingEngine(
        PilotEngineConfig(
            market_id="pilot-eglc",
            station_code="EGLC",
            wethr_api_key="test-key",
            bucket_token_ids={15: "token-15", 16: "token-16"},
            min_edge=0.05,
            dry_run=False,
        ),
        market_gateway=market,
        account_gateway=account,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.run(max_cycles=1))
    assert [item.bucket for item in account.placed_orders] == [15]

    engine.submit_weather_high(
        WeatherHighEvent(
            station_code="EGLC",
            value=15.2,
            units="celsius",
            source="test",
        )
    )
    asyncio.run(engine.run(max_cycles=1))

    assert [item.bucket for item in account.placed_orders] == [15, 16]
    assert account.canceled_order_ids == ["dry-order-1"]

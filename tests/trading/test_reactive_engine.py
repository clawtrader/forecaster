from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from weather_bot.trading.reactive_engine import (
    InMemoryReactiveExecutionGateway,
    ReactiveEngineConfig,
    ReactiveModeEngine,
    _parse_balance_allowance_available,
    parse_market_ws_events,
    parse_user_fill_events,
)
from weather_bot.wethr.entry_bucket import EntryBucketRecommendation
from weather_bot.trading.pilot_engine import WeatherHighEvent


def _recommendation(
    *,
    bucket_probs: tuple[tuple[int, float], ...],
    current_high: float | None,
) -> EntryBucketRecommendation:
    return EntryBucketRecommendation(
        station_code="EGLC",
        station_units="celsius",
        station_timezone="Europe/London",
        target_local_date="2026-03-07",
        as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
        current_high=current_high,
        recommended_bucket=bucket_probs[0][0],
        expected_high=float(bucket_probs[0][0]),
        model_highs=(),
        models_missing=(),
        bucket_probabilities=bucket_probs,
    )


def test_reactive_rotates_position_on_new_high() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-15", bid=0.48, ask=0.52)
    gateway.set_book("token-16", bid=0.39, ask=0.41)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return _recommendation(bucket_probs=((15, 0.55), (16, 0.45)), current_high=14.9)

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-1",
            station_code="EGLC",
            wethr_api_key="test-key",
            bucket_token_ids={15: "token-15", 16: "token-16"},
            held_bucket=15,
            held_size=3.0,
            order_size=4.0,
            buy_only=False,
            min_edge=0.01,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="EGLC",
                value=15.2,
                units="celsius",
                source="new_high",
            )
        )
    )

    assert gateway.canceled_markets == ["cond-1"]
    assert gateway.placed_sells == [("token-15", 3.0)]
    assert gateway.placed_buys
    assert gateway.placed_buys[0][0] == "token-16"
    assert engine.held_bucket == 16
    assert engine.held_size == 4.0


def test_reactive_market_buy_uses_configured_sequence_sizes() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-20", bid=0.50, ask=0.54)
    gateway.set_book("token-21", bid=0.42, ask=0.50)
    gateway.set_book("token-22", bid=0.31, ask=0.60)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return _recommendation(
            bucket_probs=((20, 0.6), (21, 0.3), (22, 0.1)),
            current_high=20.0,
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-seq",
            station_code="NZWN",
            wethr_api_key="test-key",
            bucket_token_ids={20: "token-20", 21: "token-21", 22: "token-22"},
            held_bucket=20,
            held_size=5.0,
            order_size=5.0,
            buy_size_sequence=(10.0, 15.0),
            buy_mode="market",
            market_buy_order_type="FAK",
            market_sell_order_type="FOK",
            buy_only=False,
            min_edge=0.01,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="NZWN",
                value=21.0,
                units="celsius",
                source="new_high",
            )
        )
    )
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="NZWN",
                value=22.0,
                units="celsius",
                source="new_high",
            )
        )
    )

    assert gateway.placed_sells == [("token-20", 5.0), ("token-21", 10.0)]
    assert gateway.placed_market_buys[0] == ("token-21", 5.0, "FAK")
    assert gateway.placed_market_buys[1] == ("token-22", 9.0, "FAK")
    assert engine.held_bucket == 22
    assert engine.held_size == 15.0


def test_reactive_buy_first_buys_even_when_unwind_sell_fails() -> None:
    class SellFailGateway(InMemoryReactiveExecutionGateway):
        def place_market_sell(  # type: ignore[override]
            self,
            *,
            token_id: str,
            size: float,
            order_type: str = "FOK",
        ) -> str:
            raise Exception("no match")

    gateway = SellFailGateway()
    gateway.set_book("token-21", bid=0.10, ask=0.12)
    gateway.set_book("token-22", bid=0.55, ask=0.57)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return _recommendation(bucket_probs=((22, 0.8), (21, 0.2)), current_high=21.0)

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-buy-first",
            station_code="NZWN",
            wethr_api_key="test-key",
            bucket_token_ids={21: "token-21", 22: "token-22"},
            held_bucket=21,
            held_size=5.7,
            order_size=5.7,
            buy_mode="market",
            rebalance_mode="buy_first",
            market_buy_amount_usd=3.42,
            market_buy_order_type="FAK",
            market_sell_order_type="FAK",
            buy_only=False,
            min_edge=0.01,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="NZWN",
                value=22.0,
                units="celsius",
                source="new_high",
            )
        )
    )

    assert gateway.placed_market_buys == [("token-22", 3.42, "FAK")]
    assert engine.held_bucket == 22
    assert round(engine.held_size, 4) == 6.0


def test_reactive_skips_buy_when_edge_is_too_small() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-17", bid=0.95, ask=0.99)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return _recommendation(bucket_probs=((17, 0.47),), current_high=16.2)

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-2",
            station_code="EGLC",
            wethr_api_key="test-key",
            bucket_token_ids={17: "token-17"},
            held_bucket=None,
            held_size=0.0,
            order_size=5.0,
            min_edge=0.03,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="EGLC",
                value=16.3,
                units="celsius",
                source="new_high",
            )
        )
    )

    assert gateway.placed_buys == []


def test_parse_balance_allowance_prefers_decimal_fields() -> None:
    payload = {
        "balance": "5236637",
        "allowance": "5236637",
        "balance_decimal": "5.236637",
        "allowance_decimal": "5.236637",
    }

    assert _parse_balance_allowance_available(payload) == 5.236637


def test_parse_balance_allowance_scales_raw_integer_fields() -> None:
    payload = {
        "balance": "5127222",
        "allowance": "5127222",
    }

    assert _parse_balance_allowance_available(payload) == 5.127222


def test_reactive_holds_us_bucket_until_invalidated() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-40", bid=0.58, ask=0.62)
    gateway.set_book("token-42", bid=0.36, ask=0.40)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return EntryBucketRecommendation(
            station_code="KLGA",
            station_units="fahrenheit",
            station_timezone="America/New_York",
            target_local_date="2026-03-06",
            as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
            current_high=40.0,
            recommended_bucket=42,
            expected_high=42.0,
            model_highs=(),
            models_missing=(),
            bucket_probabilities=((42, 0.61), (40, 0.39)),
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-us",
            station_code="KLGA",
            wethr_api_key="test-key",
            bucket_token_ids={40: "token-40", 42: "token-42"},
            held_bucket=40,
            held_size=1.5,
            order_size=1.5,
            buy_only=False,
            min_edge=0.01,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KLGA",
                value=41.0,
                units="fahrenheit",
                source="new_high",
            )
        )
    )

    assert gateway.placed_sells == []
    assert gateway.placed_buys == []
    assert engine.held_bucket == 40
    assert engine.held_size == 1.5

    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KLGA",
                value=42.0,
                units="fahrenheit",
                source="new_high",
            )
        )
    )

    assert gateway.placed_sells == [("token-40", 1.5)]
    assert gateway.placed_buys
    assert gateway.placed_buys[0][0] == "token-42"
    assert engine.held_bucket == 42
    assert engine.held_size == 1.5


def test_reactive_buy_only_default_skips_unwind_sell() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-40", bid=0.58, ask=0.62)
    gateway.set_book("token-42", bid=0.36, ask=0.40)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return EntryBucketRecommendation(
            station_code="KLGA",
            station_units="fahrenheit",
            station_timezone="America/New_York",
            target_local_date="2026-03-06",
            as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
            current_high=40.0,
            recommended_bucket=42,
            expected_high=42.0,
            model_highs=(),
            models_missing=(),
            bucket_probabilities=((42, 0.61), (40, 0.39)),
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-us-buy-only",
            station_code="KLGA",
            wethr_api_key="test-key",
            bucket_token_ids={40: "token-40", 42: "token-42"},
            held_bucket=40,
            held_size=1.5,
            order_size=1.5,
            min_edge=0.01,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KLGA",
                value=42.0,
                units="fahrenheit",
                source="new_high",
            )
        )
    )

    assert gateway.canceled_markets == []
    assert gateway.placed_sells == []
    assert gateway.placed_buys
    assert gateway.placed_buys[0][0] == "token-42"
    assert engine.held_bucket == 42
    assert engine.held_size == 1.5


def test_reactive_ignores_observation_events_for_rebalance() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-40", bid=0.58, ask=0.62)
    gateway.set_book("token-42", bid=0.36, ask=0.40)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return EntryBucketRecommendation(
            station_code="KLGA",
            station_units="fahrenheit",
            station_timezone="America/New_York",
            target_local_date="2026-03-06",
            as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
            current_high=40.0,
            recommended_bucket=42,
            expected_high=42.0,
            model_highs=(),
            models_missing=(),
            bucket_probabilities=((42, 0.61), (40, 0.39)),
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-us",
            station_code="KLGA",
            wethr_api_key="test-key",
            bucket_token_ids={40: "token-40", 42: "token-42"},
            held_bucket=40,
            held_size=1.5,
            order_size=1.5,
            min_edge=0.01,
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KLGA",
                value=42.0,
                units="fahrenheit",
                source="observation",
            )
        )
    )

    assert gateway.canceled_markets == []
    assert gateway.placed_sells == []
    assert gateway.placed_buys == []
    assert engine.held_bucket == 40
    assert engine.held_size == 1.5


def test_reactive_can_trigger_on_observation_when_enabled() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-40", bid=0.58, ask=0.62)
    gateway.set_book("token-42", bid=0.36, ask=0.40)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return EntryBucketRecommendation(
            station_code="KLGA",
            station_units="fahrenheit",
            station_timezone="America/New_York",
            target_local_date="2026-03-06",
            as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
            current_high=40.0,
            recommended_bucket=42,
            expected_high=42.0,
            model_highs=(),
            models_missing=(),
            bucket_probabilities=((42, 0.61), (40, 0.39)),
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-us",
            station_code="KLGA",
            wethr_api_key="test-key",
            bucket_token_ids={40: "token-40", 42: "token-42"},
            held_bucket=40,
            held_size=1.5,
            order_size=1.5,
            buy_only=False,
            min_edge=0.01,
            trigger_sources=("new_high", "observation"),
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KLGA",
                value=42.0,
                units="fahrenheit",
                source="observation",
            )
        )
    )

    assert gateway.canceled_markets == ["cond-us"]
    assert gateway.placed_sells == [("token-40", 1.5)]
    assert gateway.placed_buys
    assert gateway.placed_buys[0][0] == "token-42"
    assert engine.held_bucket == 42
    assert engine.held_size == 1.5


def test_reactive_accepts_logic_qualified_sources() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-40", bid=0.58, ask=0.62)
    gateway.set_book("token-42", bid=0.36, ask=0.40)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return EntryBucketRecommendation(
            station_code="KLGA",
            station_units="fahrenheit",
            station_timezone="America/New_York",
            target_local_date="2026-03-06",
            as_of_utc=datetime(2026, 3, 6, 12, 0, tzinfo=UTC).isoformat(),
            current_high=40.0,
            recommended_bucket=42,
            expected_high=42.0,
            model_highs=(),
            models_missing=(),
            bucket_probabilities=((42, 0.61), (40, 0.39)),
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-us-multi-logic",
            station_code="KLGA",
            wethr_api_key="test-key",
            bucket_token_ids={40: "token-40", 42: "token-42"},
            held_bucket=40,
            held_size=1.5,
            order_size=1.5,
            min_edge=0.01,
            trigger_sources=("new_high", "observation"),
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KLGA",
                value=42.0,
                units="fahrenheit",
                source="new_high:nws",
            )
        )
    )

    assert gateway.placed_buys
    assert gateway.placed_buys[0][0] == "token-42"


def test_reactive_uses_next_mapped_bucket_when_forecast_bucket_is_unmapped() -> None:
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("token-52", bid=0.50, ask=0.55)
    gateway.set_book("token-54", bid=0.19, ask=0.20)

    def fake_forecast_provider(**_kwargs: object) -> EntryBucketRecommendation:
        return EntryBucketRecommendation(
            station_code="KSEA",
            station_units="fahrenheit",
            station_timezone="America/Los_Angeles",
            target_local_date="2026-03-07",
            as_of_utc=datetime(2026, 3, 7, 12, 0, tzinfo=UTC).isoformat(),
            current_high=52.0,
            recommended_bucket=53,
            expected_high=53.5,
            model_highs=(),
            models_missing=(),
            # 53 is intentionally unmapped in bucket_token_ids for this test.
            bucket_probabilities=((53, 0.99), (54, 0.95), (52, 0.01)),
        )

    engine = ReactiveModeEngine(
        ReactiveEngineConfig(
            condition_id="cond-ksea",
            station_code="KSEA",
            wethr_api_key="test-key",
            bucket_token_ids={52: "token-52", 54: "token-54"},
            held_bucket=52,
            held_size=2.0,
            order_size=2.0,
            buy_only=False,
            min_edge=0.01,
            trigger_sources=("new_high", "observation"),
        ),
        execution_gateway=gateway,
        forecast_provider=fake_forecast_provider,
        logger=lambda _msg: None,
    )

    asyncio.run(engine.initialize())
    asyncio.run(
        engine._handle_weather_high(  # noqa: SLF001
            WeatherHighEvent(
                station_code="KSEA",
                value=54.0,
                units="fahrenheit",
                source="observation",
            )
        )
    )

    assert gateway.canceled_markets == ["cond-ksea"]
    assert gateway.placed_sells == [("token-52", 2.0)]
    assert gateway.placed_buys
    assert gateway.placed_buys[0][0] == "token-54"
    assert engine.held_bucket == 54
    assert engine.held_size == 2.0


def test_parse_market_ws_events_reads_best_levels() -> None:
    events = parse_market_ws_events(
        '[{"asset_id":"token-16","bids":[{"price":"0.41"}],"asks":[{"price":"0.43"}]}]'
    )
    assert len(events) == 1
    assert events[0].token_id == "token-16"
    assert events[0].best_bid == 0.41
    assert events[0].best_ask == 0.43


def test_parse_market_ws_events_reads_price_change_payload() -> None:
    events = parse_market_ws_events(
        '{"event_type":"price_change","price_changes":[{"asset_id":"token-17","price":"0.58","side":"BUY"}]}'
    )

    assert len(events) == 1
    assert events[0].token_id == "token-17"
    assert events[0].best_bid == 0.58
    assert events[0].best_ask is None


def test_parse_user_fill_events_reads_fill_rows() -> None:
    fills = parse_user_fill_events(
        '[{"asset_id":"token-16","side":"BUY","filled_size":"3.5","order_id":"ord-1"}]'
    )
    assert len(fills) == 1
    assert fills[0].token_id == "token-16"
    assert fills[0].side == "BUY"
    assert fills[0].size == 3.5


def test_parse_user_fill_events_normalizes_hex_token_id() -> None:
    fills = parse_user_fill_events(
        '[{"asset_id":"0x10","side":"BUY","filled_size":"1.0","order_id":"ord-2"}]'
    )
    assert len(fills) == 1
    assert fills[0].token_id == "16"

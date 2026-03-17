from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from weather_bot.trading.polymarket_fast_loop import (
    CoinGeckoConfirmation,
    FastLoopState,
    FastMarket,
    MomentumSnapshot,
    OpenPosition,
    PolymarketFastMarketDiscoverer,
    PolymarketFastLoopConfig,
    PolymarketFastLoopEngine,
)
from weather_bot.trading.reactive_engine import InMemoryReactiveExecutionGateway, UserFillEvent


@dataclass
class StaticDiscoverer:
    markets: tuple[FastMarket, ...]

    def discover(self, *, asset: str, window: str) -> tuple[FastMarket, ...]:
        del asset, window
        return self.markets


@dataclass
class StaticSignalProvider:
    snapshot_value: MomentumSnapshot | None

    def snapshot(
        self,
        *,
        asset: str,
        lookback_minutes: int,
        market_open_time_utc: datetime | None = None,
    ) -> MomentumSnapshot | None:
        del asset, lookback_minutes, market_open_time_utc
        return self.snapshot_value


@dataclass
class InMemoryStateStore:
    state: FastLoopState

    def load(self, *, now_utc: datetime) -> FastLoopState:
        del now_utc
        return self.state

    def save(self, state: FastLoopState) -> None:
        self.state = state


@dataclass
class StaticCoinGeckoProvider:
    confirmation_value: CoinGeckoConfirmation | None

    def confirmation(self, *, asset: str, now_utc: datetime) -> CoinGeckoConfirmation | None:
        del asset, now_utc
        return self.confirmation_value


@dataclass
class DummyFillTracker:
    fills: list[UserFillEvent] = field(default_factory=list)
    ensured_conditions: list[str] = field(default_factory=list)

    def ensure_condition(self, condition_id: str) -> None:
        self.ensured_conditions.append(condition_id)

    def drain(self) -> tuple[UserFillEvent, ...]:
        drained = tuple(self.fills)
        self.fills.clear()
        return drained

    def close(self) -> None:
        return None


@dataclass
class FailingExecutionGateway(InMemoryReactiveExecutionGateway):
    message: str = "Request exception!"

    def place_market_buy(
        self,
        *,
        token_id: str,
        amount_usdc: float,
        order_type: str = "FAK",
    ) -> str:
        del token_id, amount_usdc, order_type

        class PolyApiException(Exception):
            status_code = None
            error_msg = self.message

            def __str__(self) -> str:
                return f"PolyApiException[status_code=None, error_message={self.error_msg}]"

        raise PolyApiException()


@dataclass
class CancelFailGateway(InMemoryReactiveExecutionGateway):
    def cancel_market_orders(self, condition_id: str) -> None:  # type: ignore[override]
        del condition_id

        class PolyApiException(Exception):
            status_code = None
            error_msg = "Request exception!"

            def __str__(self) -> str:
                return f"PolyApiException[status_code=None, error_message={self.error_msg}]"

        raise PolyApiException()


@dataclass
class FillingExecutionGateway(InMemoryReactiveExecutionGateway):
    filled_shares_on_buy: dict[str, float] = field(default_factory=dict)

    def place_market_buy(
        self,
        *,
        token_id: str,
        amount_usdc: float,
        order_type: str = "FAK",
    ) -> str:
        order_id = super().place_market_buy(
            token_id=token_id,
            amount_usdc=amount_usdc,
            order_type=order_type,
        )
        filled_shares = self.filled_shares_on_buy.get(token_id)
        if filled_shares is not None:
            self.token_sellable_shares[token_id] = self.token_sellable_shares.get(token_id, 0.0) + filled_shares
        return order_id


def _market(*, condition_id: str, end_time_utc: datetime, fee_bps: int = 0) -> FastMarket:
    return FastMarket(
        condition_id=condition_id,
        question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
        market_slug=f"bitcoin-up-or-down-{condition_id}",
        yes_token_id=f"{condition_id}-yes",
        no_token_id=f"{condition_id}-no",
        end_time_utc=end_time_utc,
        taker_base_fee_bps=fee_bps,
    )


def _signal(*, momentum_pct: float, direction: str = "up", volume_ratio: float = 1.2) -> MomentumSnapshot:
    return MomentumSnapshot(
        asset="BTC",
        price_now=100_500.0,
        price_then=100_000.0,
        momentum_pct=momentum_pct,
        direction=direction,
        volume_ratio=volume_ratio,
        open_reference_price=100_100.0,
    )


def test_fast_loop_dry_run_returns_decision_for_earliest_market() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.44, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(
            markets=(
                _market(condition_id="m2", end_time_utc=now + timedelta(seconds=240)),
                _market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),
            )
        ),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat())),
        dry_run=True,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is False
    assert result.reason == "dry_run"
    assert result.market is not None
    assert result.market.condition_id == "m1"
    assert result.decision is not None
    assert result.decision.side == "yes"
    assert result.decision.token_id == "m1-yes"


def test_fast_loop_live_market_buy_records_trade_state() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.44, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)
    state_store = InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat()))

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            buy_mode="market",
            market_buy_order_type="FAK",
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is True
    assert result.reason == "executed"
    assert gateway.placed_market_buys == [("m1-yes", 5.0, "FAK")]
    assert state_store.state.spent_usd == 5.0
    assert state_store.state.trades == 1
    assert state_store.state.traded_condition_ids["m1"] == now.isoformat()
    assert result.exit_order_id is None
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.awaiting_fill is True
    assert state_store.state.open_position.shares == 0.0
    assert state_store.state.open_position.entry_order_id == "dry-market-buy-1"


def test_fast_loop_live_market_buy_places_take_profit_limit_sell() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = FillingExecutionGateway(filled_shares_on_buy={"m1-yes": 10.8696})
    gateway.set_book("m1-yes", bid=0.44, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)
    state_store = InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat()))

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            buy_mode="market",
            market_buy_order_type="FAK",
            take_profit_limit_sell=True,
            take_profit_price_delta=0.03,
            take_profit_post_only=True,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is True
    assert result.reason == "executed"
    assert result.exit_order_id == "dry-limit-sell-1"
    assert gateway.placed_market_buys == [("m1-yes", 5.0, "FAK")]
    assert len(gateway.placed_limit_sells) == 1
    token_id, price, size, client_order_id, post_only = gateway.placed_limit_sells[0]
    assert token_id == "m1-yes"
    assert price == 0.49
    assert size == 10.8696
    assert client_order_id.startswith("fastloop-m1-yes-tp-")
    assert post_only is True
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.awaiting_fill is False
    assert state_store.state.open_position.shares == 10.8696


def test_fast_loop_waits_for_confirmed_inventory_before_posting_exit() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.44, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)
    state_store = InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat()))

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            buy_mode="market",
            market_buy_order_type="FAK",
            take_profit_limit_sell=True,
            take_profit_price_delta=0.03,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(
            markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)
        ),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    first = engine.run_cycle(now_utc=now)

    assert first.reason == "executed"
    assert first.exit_order_id is None
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.awaiting_fill is True
    assert gateway.placed_limit_sells == []

    gateway.token_sellable_shares["m1-yes"] = 10.8696
    second = engine.run_cycle(now_utc=now + timedelta(seconds=2))

    assert second.reason == "exit_repriced"
    assert second.exit_order_id == "dry-limit-sell-1"
    assert len(gateway.placed_limit_sells) == 1
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.awaiting_fill is False
    assert state_store.state.open_position.shares == 10.8696


def test_fast_loop_dry_run_logs_take_profit_stats_and_pnl() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.45, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)
    logs: list[str] = []

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            take_profit_limit_sell=True,
            take_profit_price_delta=0.02,
            take_profit_aggressive=True,
            take_profit_price_step=0.01,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat())),
        dry_run=True,
        logger=logs.append,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is False
    assert result.reason == "dry_run"
    assert result.decision is not None
    assert result.decision.exit_simulation is not None
    assert result.decision.exit_simulation.mode == "join_best_ask"
    assert result.decision.exit_simulation.projected_pnl_usd > 0
    assert result.decision.exit_simulation.mark_to_bid_pnl_usd < 0
    assert any("fast_loop_take_profit_stats" in message for message in logs)
    assert gateway.placed_limit_sells == []


def test_fast_loop_live_market_buy_reports_take_profit_plan() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = FillingExecutionGateway(filled_shares_on_buy={"m1-yes": 10.8696})
    gateway.set_book("m1-yes", bid=0.45, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            buy_mode="market",
            market_buy_order_type="FAK",
            take_profit_limit_sell=True,
            take_profit_price_delta=0.02,
            take_profit_aggressive=True,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat())),
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is True
    assert result.exit_order_id == "dry-limit-sell-1"
    assert result.decision is not None
    assert result.decision.exit_simulation is not None
    assert len(gateway.placed_limit_sells) == 1
    _, price, _, _, _ = gateway.placed_limit_sells[0]
    assert price == 0.48


def test_fast_loop_reprices_existing_exit_order_while_holding() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.50, ask=0.51, bid_depth_usd=50.0, ask_depth_usd=55.0)
    gateway.token_sellable_shares["m1-yes"] = 10.0
    gateway.open_order_ids.add("old-exit")
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.46,
                amount_usd=4.6,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
                exit_order_id="old-exit",
                exit_price=0.49,
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            take_profit_limit_sell=True,
            take_profit_aggressive=True,
            take_profit_price_delta=0.03,
            take_profit_price_step=0.01,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8, direction="up")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "exit_repriced"
    assert gateway.canceled_markets == ["m1"]
    assert len(gateway.placed_limit_sells) == 1
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.exit_price == 0.50


def test_fast_loop_reprices_when_saved_exit_order_is_missing() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.50, ask=0.51, bid_depth_usd=50.0, ask_depth_usd=55.0)
    gateway.token_sellable_shares["m1-yes"] = 10.0
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.46,
                amount_usd=4.6,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
                exit_order_id="missing-exit",
                exit_price=0.49,
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            take_profit_limit_sell=True,
            take_profit_aggressive=True,
            take_profit_price_delta=0.03,
            take_profit_price_step=0.01,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8, direction="up")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "exit_repriced"
    assert len(gateway.placed_limit_sells) == 1
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.exit_order_id == "dry-limit-sell-1"


def test_fast_loop_force_exits_position_on_reversal() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.42, ask=0.43, bid_depth_usd=50.0, ask_depth_usd=55.0)
    gateway.token_sellable_shares["m1-yes"] = 10.0
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.46,
                amount_usd=4.6,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
                exit_order_id="old-exit",
                exit_price=0.49,
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            take_profit_limit_sell=True,
            exit_reversal_momentum_pct=0.05,
            market_sell_order_type="FAK",
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="down")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "position_forced_exit"
    assert gateway.canceled_markets == ["m1"]
    assert gateway.placed_sells == [("m1-yes", 10.0)]
    assert state_store.state.open_position is None
    assert state_store.state.realized_pnl_usd < 0
    assert state_store.state.losses == 1


def test_fast_loop_force_exit_still_sells_when_cancel_times_out() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = CancelFailGateway()
    gateway.set_book("m1-yes", bid=0.42, ask=0.43, bid_depth_usd=50.0, ask_depth_usd=55.0)
    gateway.token_sellable_shares["m1-yes"] = 10.0
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.46,
                amount_usd=4.6,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
                exit_order_id="old-exit",
                exit_price=0.49,
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            take_profit_limit_sell=True,
            exit_reversal_momentum_pct=0.05,
            market_sell_order_type="FAK",
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="down")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "position_forced_exit"
    assert gateway.placed_sells == [("m1-yes", 10.0)]
    assert state_store.state.open_position is None


def test_fast_loop_clears_expired_position_when_order_book_is_missing() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.46,
                amount_usd=4.6,
                end_time_utc=(now - timedelta(seconds=1)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(asset="BTC", window="5m"),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="up")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "stale_position_cleared"
    assert state_store.state.open_position is None


def test_fast_loop_clears_position_with_invalid_entry_price_on_force_exit() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.42, ask=0.43, bid_depth_usd=50.0, ask_depth_usd=55.0)
    gateway.token_sellable_shares["m1-yes"] = 10.0
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.0,
                amount_usd=4.6,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            take_profit_limit_sell=True,
            exit_reversal_momentum_pct=0.05,
            market_sell_order_type="FAK",
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="down")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "stale_position_cleared"
    assert state_store.state.open_position is None


def test_fast_loop_clears_position_with_implausible_share_count() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.42, ask=0.43, bid_depth_usd=50.0, ask_depth_usd=55.0)
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=5_127_222.0,
                entry_price=0.42,
                amount_usd=2.5,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(asset="BTC", window="5m"),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="up")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "stale_position_cleared"
    assert state_store.state.open_position is None


def test_fast_loop_clears_dust_position_without_repricing_exit() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.86, ask=0.87, bid_depth_usd=50.0, ask_depth_usd=55.0)
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=0.0005,
                entry_price=0.518,
                amount_usd=3.0,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(asset="BTC", window="5m", take_profit_limit_sell=True),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="up")),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "dust_position_cleared"
    assert state_store.state.open_position is None
    assert gateway.placed_limit_sells == []
    assert state_store.state.realized_pnl_usd == 0.0


def test_fast_loop_applies_exit_fill_and_closes_position_on_dust() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.86, ask=0.87, bid_depth_usd=50.0, ask_depth_usd=55.0)
    fill_tracker = DummyFillTracker(
        fills=[
            UserFillEvent(
                token_id="m1-yes",
                side="SELL",
                size=9.9995,
                order_id="old-exit",
            )
        ]
    )
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.518,
                amount_usd=3.0,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
                exit_order_id="old-exit",
                exit_price=0.528,
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(asset="BTC", window="5m", take_profit_limit_sell=True),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.2, direction="up")),
        state_store=state_store,
        fill_tracker=fill_tracker,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "dust_position_cleared"
    assert state_store.state.open_position is None
    assert state_store.state.realized_pnl_usd > 0
    assert state_store.state.wins == 1


def test_fast_loop_applies_exit_fill_before_repricing_remaining_position() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.50, ask=0.51, bid_depth_usd=50.0, ask_depth_usd=55.0)
    gateway.token_sellable_shares["m1-yes"] = 6.0
    fill_tracker = DummyFillTracker(
        fills=[
            UserFillEvent(
                token_id="m1-yes",
                side="SELL",
                size=4.0,
                order_id="old-exit",
            )
        ]
    )
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            open_position=OpenPosition(
                condition_id="m1",
                market_slug="bitcoin-up-or-down-m1",
                token_id="m1-yes",
                side="yes",
                question="Bitcoin Up or Down - March 17, 7:00AM-7:05AM ET",
                shares=10.0,
                entry_price=0.46,
                amount_usd=4.6,
                end_time_utc=(now + timedelta(seconds=180)).isoformat(),
                entered_at_utc=(now - timedelta(seconds=10)).isoformat(),
                exit_order_id="old-exit",
                exit_price=0.49,
            ),
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            take_profit_limit_sell=True,
            take_profit_aggressive=True,
            take_profit_price_delta=0.03,
            take_profit_price_step=0.01,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=()),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8, direction="up")),
        state_store=state_store,
        fill_tracker=fill_tracker,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "exit_repriced"
    assert state_store.state.open_position is not None
    assert state_store.state.open_position.shares == 6.0
    assert len(gateway.placed_limit_sells) == 1
    _, _, size, _, _ = gateway.placed_limit_sells[0]
    assert size == 6.0


def test_fast_loop_logs_likely_cause_on_execution_error() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = FailingExecutionGateway()
    gateway.set_book("m1-yes", bid=0.44, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)
    logs: list[str] = []

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            buy_mode="market",
            market_buy_order_type="FAK",
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat())),
        dry_run=False,
        logger=logs.append,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.reason == "execution_error"
    assert any(
        "fast_loop_execution_error" in message and "likely_cause=network" in message
        for message in logs
    )


def test_fast_loop_skips_wide_spread() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.20, ask=0.80, bid_depth_usd=50.0, ask_depth_usd=55.0)

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(asset="BTC", window="5m", min_time_remaining=60),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=1.0)),
        state_store=InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat())),
        dry_run=True,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is False
    assert result.reason == "signal_rejected"
    assert result.decision is None


def test_fast_loop_skips_market_already_traded_today() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.44, ask=0.46)
    state_store = InMemoryStateStore(
        FastLoopState(
            date_utc=now.date().isoformat(),
            traded_condition_ids={"m1": now.isoformat()},
        )
    )

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(asset="BTC", window="5m", min_time_remaining=60),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8)),
        state_store=state_store,
        dry_run=False,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is False
    assert result.reason == "already_traded_market"
    assert gateway.placed_market_buys == []


def test_discoverer_uses_direct_slug_lookup_for_fast_markets(monkeypatch) -> None:
    seen_urls: list[str] = []
    expected = {
        "question": "Bitcoin Up or Down - March 17, 8:25AM-8:30AM ET",
        "slug": "btc-updown-5m-1773750300",
        "conditionId": "cond-1",
        "endDate": "2026-03-17T12:30:00Z",
        "active": True,
        "closed": False,
        "acceptingOrders": True,
        "tokens": [
            {"token_id": "yes-1", "outcome": "Yes"},
            {"token_id": "no-1", "outcome": "No"},
        ],
        "takerBaseFee": 10,
    }

    def fake_http_json(url: str, *, timeout_seconds: float):  # noqa: ANN202
        del timeout_seconds
        seen_urls.append(url)
        if "slug=btc-updown-5m-1773750300" in url:
            return [expected]
        if "slug=" in url:
            return []
        return []

    monkeypatch.setattr("weather_bot.trading.polymarket_fast_loop._http_json", fake_http_json)
    monkeypatch.setattr(
        "weather_bot.trading.polymarket_fast_loop._candidate_fast_market_slugs",
        lambda **_kwargs: ("btc-updown-5m-1773750300", "btc-updown-5m-1773750600"),
    )

    discoverer = PolymarketFastMarketDiscoverer(markets_url="https://gamma-api.polymarket.com/markets")
    markets = discoverer.discover(asset="BTC", window="5m")

    assert len(markets) == 1
    assert markets[0].condition_id == "cond-1"
    assert markets[0].yes_token_id == "yes-1"
    assert any("slug=btc-updown-5m-1773750300" in url for url in seen_urls)


def test_fast_loop_skips_when_coingecko_conflicts_with_binance() -> None:
    now = datetime(2026, 3, 17, 11, 55, tzinfo=UTC)
    gateway = InMemoryReactiveExecutionGateway()
    gateway.set_book("m1-yes", bid=0.44, ask=0.46, bid_depth_usd=50.0, ask_depth_usd=55.0)

    engine = PolymarketFastLoopEngine(
        PolymarketFastLoopConfig(
            asset="BTC",
            window="5m",
            max_position_usd=5.0,
            min_time_remaining=60,
            use_coingecko_confirmation=True,
            coingecko_min_momentum_pct=0.05,
        ),
        execution_gateway=gateway,
        market_discoverer=StaticDiscoverer(markets=(_market(condition_id="m1", end_time_utc=now + timedelta(seconds=180)),)),
        signal_provider=StaticSignalProvider(_signal(momentum_pct=0.8, direction="up")),
        coingecko_provider=StaticCoinGeckoProvider(
            CoinGeckoConfirmation(
                asset="BTC",
                current_price=100_000.0,
                previous_price=100_100.0,
                momentum_pct=-0.2,
                as_of_utc=now.isoformat(),
            )
        ),
        state_store=InMemoryStateStore(FastLoopState(date_utc=now.date().isoformat())),
        dry_run=True,
        logger=lambda _msg: None,
    )

    result = engine.run_cycle(now_utc=now)

    assert result.executed is False
    assert result.reason == "signal_rejected"
    assert result.decision is None

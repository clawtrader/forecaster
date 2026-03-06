"""Trading scaffolds for pilot automation."""

from weather_bot.trading.pilot_engine import (
    AccountGateway,
    InMemoryAccountGateway,
    InMemoryMarketDataGateway,
    MarketDataGateway,
    OrderIntent,
    PilotEngineConfig,
    PilotTradingEngine,
    TopOfBook,
    WeatherHighEvent,
)
from weather_bot.trading.reactive_engine import (
    InMemoryReactiveExecutionGateway,
    MarketBookEvent,
    PolymarketMarketChannel,
    PolymarketUserChannel,
    PyClobExecutionGateway,
    ReactiveEngineConfig,
    ReactiveModeEngine,
    UserFillEvent,
    UserWsAuth,
)

__all__ = [
    "AccountGateway",
    "InMemoryAccountGateway",
    "InMemoryMarketDataGateway",
    "MarketDataGateway",
    "OrderIntent",
    "PilotEngineConfig",
    "PilotTradingEngine",
    "TopOfBook",
    "WeatherHighEvent",
    "InMemoryReactiveExecutionGateway",
    "MarketBookEvent",
    "PolymarketMarketChannel",
    "PolymarketUserChannel",
    "PyClobExecutionGateway",
    "ReactiveEngineConfig",
    "ReactiveModeEngine",
    "UserFillEvent",
    "UserWsAuth",
]

# weather-bot

Python 3.11 project scaffold using a local virtual environment (`.venv`).

## Quickstart

```bash
make setup
make run
```

## Development

```bash
make format
make lint
make test
```

## Wethr High Notifications

Use `weather_bot.wethr` to consume Wethr push events and track station highs in real time.

```python
from weather_bot.wethr import (
    WethrHighNotificationService,
    station_codes,
    station_units_by_code,
)


def on_high_update(update):
    # Plug Polymarket reaction logic here.
    print(update)


service = WethrHighNotificationService(
    api_key="YOUR_WETHR_API_KEY",
    stations=station_codes(),
    logics=("wu",),
    station_units=station_units_by_code(),
)
service.run(on_high_update)
```

Reference station metadata is in `docs/polymarket_station_reference.yaml`.

## Notes

- The project uses a `src/` layout.
- Install path is editable (`pip install -e ".[dev]"`).
- Python requirement is pinned to `>=3.11,<3.12`.

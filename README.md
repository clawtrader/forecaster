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

## Forecast Entry Buckets

Compute first-entry bucket candidates from Wethr forecasts (all configured stations by default):

```bash
set -a && source .env && set +a
.venv/bin/python scripts/wethr_entry_bucket.py
```

The recommendation applies a WU current-high floor (buckets below current `wethr_high` are removed)
and uses station-native units (`fahrenheit` for US stations, `celsius` for international stations).

You can provide an explicit model list:

```bash
.venv/bin/python scripts/wethr_entry_bucket.py --stations EGLC,LFPG,EDDM --models GEFS,ECMWF-IFS,ICON
```

## Notes

- The project uses a `src/` layout.
- Install path is editable (`pip install -e ".[dev]"`).
- Python requirement is pinned to `>=3.11,<3.12`.

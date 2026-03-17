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

## Pilot Trading Engine (Scaffold)

Run a one-market dry-run loop with forecast initialization, top-of-book evaluation, and
weather-high event handling:

```bash
set -a && source .env && set +a
.venv/bin/python scripts/pilot_engine.py \
  --market-id pilot-eglc \
  --station EGLC \
  --bucket-token 16:token_yes_16 \
  --bucket-token 17:token_yes_17 \
  --quote 16:0.41:0.44 \
  --quote 17:0.33:0.36 \
  --cycles 1
```

## Reactive Mode Engine (Polymarket User+Market WS)

Reactive mode is designed for: manual first position, then automatic rotation when
Wethr `new_high` events arrive. It uses:
- Polymarket `user` WS channel for account fills/order notifications
- Polymarket `market` WS channel for book updates
- Wethr push stream for high updates
- Polymarket CLOB API (`py-clob-client`) for cancel/sell/buy actions

Required environment variables:
- `WETHR_API_KEY`
- `POLYMARKET_PRIVATE_KEY` or `POLY_PRIVATE_KEY` or `CLOB_PRIVATE_KEY`
- Optional API creds for explicit CLOB/user-channel auth:
  - `POLY_API_KEY` or `CLOB_API_KEY`
  - `POLY_API_SECRET` or `CLOB_API_SECRET`
  - `POLY_API_PASSPHRASE` or `CLOB_API_PASSPHRASE`
- Optional chain/signature/funder:
  - `POLY_CHAIN_ID` or `CLOB_CHAIN_ID` (default `137`)
  - `POLY_SIGNATURE_TYPE` or `CLOB_SIGNATURE_TYPE` (default `0`)
  - `POLY_FUNDER` or `CLOB_FUNDER`
- Optional endpoint overrides:
  - `POLY_CLOB_HOST` or `CLOB_HOST`
  - `POLY_MARKET_WS_URL` or `CLOB_MARKET_WS_URL`
  - `POLY_USER_WS_URL` or `CLOB_USER_WS_URL`

Run:

```bash
set -a && source .env && set +a
.venv/bin/python scripts/reactive_engine.py \
  --condition-id 0xYOUR_CONDITION_ID \
  --station EGLC \
  --bucket-token 15:token_yes_15 \
  --bucket-token 16:token_yes_16 \
  --held-bucket 15 \
  --held-size 5 \
  --order-size 5 \
  --min-edge 0.03 \
  --models GEFS,ECMWF-IFS,ICON,UKMO
```

Optional real-time visibility flags:
- `--log-market-events`: print parsed market WS bid/ask updates.
- `--log-user-events`: print parsed user WS fill updates.
- `--log-push-events`: print Wethr push events (including `observation` and `new_high`) to verify stream flow.

## Notes

- The project uses a `src/` layout.
- Install path is editable (`pip install -e ".[dev]"`).
- Python requirement is pinned to `>=3.11,<3.12`.
- OpenClaw automation guidance is in `docs/openclaw_weather_automation.md`.

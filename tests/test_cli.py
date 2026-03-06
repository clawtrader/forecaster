from weather_bot.cli import get_greeting


def test_get_greeting() -> None:
    assert get_greeting() == "weather-bot ready"

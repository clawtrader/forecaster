"""CLI entrypoint for the weather-bot project."""


def get_greeting() -> str:
    return "weather-bot ready"


def main() -> None:
    print(get_greeting())


if __name__ == "__main__":
    main()

---
name: polymarket-cli
description: "Use the local Polymarket CLI directly to resolve weather market metadata needed by trading bots: condition IDs, outcome token IDs, and `--bucket-token` mappings. Use this skill whenever a task needs token discovery or market lookup."
---

# Polymarket Cli

## Overview

This skill standardizes Polymarket market discovery through the installed `polymarket` CLI.
It is optimized for weather-market setup where you need:
- market selection
- condition ID
- outcome token IDs
- bucket mapping arguments for bot commands

## Workflow

1. Discover market candidate:
```bash
polymarket markets search "miami highest temperature" --limit 10 -o json
```
2. Resolve exact market:
```bash
polymarket markets get <slug-or-id> -o json
```
3. Resolve CLOB market data:
- If you already have condition ID:
```bash
polymarket clob market <condition_id> -o json
```
4. Build bot mappings from CLI JSON output:
- Read `groupItemTitle`, `conditionId`, `clobTokenIds`.
- For weather strips, use the YES token as bucket token.
- Map bucket by lower bound of the title (e.g., `82-83°F` -> bucket `82`).

## Preferred Tooling

Use only direct `polymarket` CLI commands:
- `polymarket markets search ... -o json`
- `polymarket markets get ... -o json`
- `polymarket clob market ... -o json`

Do not rely on bundled Python extraction scripts for normal workflow.

## Output Expectations

For US weather markets, map range labels by lower bound:
- `81-82` -> bucket `81`
- `82-83` -> bucket `82`

For international markets, same idea in Celsius ranges:
- `17-18` -> bucket `17`

If the outcome label is open-ended (e.g., `Below 70`), the script flags it in warnings.

## References

- `references/cli-commands.md`: concise Polymarket CLI command patterns.

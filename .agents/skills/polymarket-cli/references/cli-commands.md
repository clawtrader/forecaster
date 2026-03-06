# Polymarket CLI: Fast Command Patterns

## Market discovery

Search for weather markets:
```bash
polymarket markets search "miami highest temperature" --limit 10 -o json
```

Get one market by slug or id:
```bash
polymarket markets get <slug-or-id> -o json
```

## CLOB market metadata

Get CLOB market by condition id:
```bash
polymarket clob market <condition_id> -o json
```

Expected key info:
- `condition_id` / `conditionId`
- token rows (`token_id`, `asset_id`) and outcome labels

## Mapping notes (manual from JSON)

For weather strip markets:
- `groupItemTitle` holds the bucket label (`82-83°F`, `88°F or higher`, etc).
- `clobTokenIds` is a JSON array string with two tokens:
  - index 0 = YES token
  - index 1 = NO token
- Use YES token for directional bucket entries.
- For `--bucket-token`, map by lower bound:
  - `82-83°F` -> `--bucket-token 82:<YES_TOKEN>`

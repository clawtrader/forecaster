#!/usr/bin/env python3
"""Extract weather market condition ID and bucket-token mappings using polymarket CLI."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Iterable, Mapping


@dataclass(frozen=True, slots=True)
class TokenRow:
    """Outcome token row extracted from market data."""

    token_id: str
    label: str
    bucket: int | None
    open_ended: bool


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query", help="Search query passed to `polymarket markets search`.")
    group.add_argument(
        "--market-id-or-slug",
        help="Direct market ID or slug for `polymarket markets get`.",
    )
    parser.add_argument(
        "--pick-index",
        type=int,
        default=0,
        help="Index to choose from search results when using --query (default: 0).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Search limit when using --query (default: 10).",
    )
    parser.add_argument(
        "--print-bucket-token-args",
        action="store_true",
        help="Print one `--bucket-token <bucket>:<token_id>` line per parsed bucket.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if args.query:
        search_payload = run_polymarket_json(
            ["markets", "search", args.query, "--limit", str(args.limit), "-o", "json"]
        )
        markets = extract_market_candidates(search_payload)
        if not markets:
            raise SystemExit("No market candidates found from search results.")
        if args.pick_index < 0 or args.pick_index >= len(markets):
            raise SystemExit(
                f"--pick-index {args.pick_index} is out of range (found {len(markets)} candidates)."
            )
        market = markets[args.pick_index]
        market_selector = first_str(market, "id", "slug")
        if not market_selector:
            raise SystemExit("Selected market is missing both id and slug.")
    else:
        market_selector = args.market_id_or_slug
        if not market_selector:
            raise SystemExit("Missing --market-id-or-slug.")
        market = {}

    market_details = run_polymarket_json(["markets", "get", str(market_selector), "-o", "json"])
    if isinstance(market_details, Mapping):
        market = market_details

    condition_id = find_condition_id(market)
    clob_payload: Any = None
    if condition_id:
        clob_payload = run_polymarket_json(["clob", "market", condition_id, "-o", "json"])

    token_rows = extract_token_rows(market, clob_payload)
    warnings: list[str] = []
    if not token_rows:
        warnings.append("No token rows extracted. Check CLI output and market data shape.")

    bucket_tokens = []
    seen: set[tuple[int, str]] = set()
    for row in token_rows:
        if row.bucket is None:
            warnings.append(f"Skipped outcome without numeric lower bound: {row.label}")
            continue
        if row.open_ended:
            warnings.append(f"Open-ended outcome kept as lower-bound bucket {row.bucket}: {row.label}")
        key = (row.bucket, row.token_id)
        if key in seen:
            continue
        seen.add(key)
        bucket_tokens.append(
            {
                "bucket": row.bucket,
                "token_id": row.token_id,
                "label": row.label,
            }
        )

    bucket_tokens.sort(key=lambda item: int(item["bucket"]))
    bucket_args = [f"--bucket-token {item['bucket']}:{item['token_id']}" for item in bucket_tokens]

    result = {
        "selected_market": {
            "id": first_str(market, "id"),
            "slug": first_str(market, "slug"),
            "question": first_str(market, "question", "title"),
            "condition_id": condition_id,
        },
        "token_rows": [
            {
                "token_id": row.token_id,
                "label": row.label,
                "bucket": row.bucket,
                "open_ended": row.open_ended,
            }
            for row in token_rows
        ],
        "bucket_tokens": bucket_tokens,
        "bucket_token_args": bucket_args,
        "warnings": sorted(set(warnings)),
    }

    print(json.dumps(result, indent=2, sort_keys=True))
    if args.print_bucket_token_args and bucket_args:
        for item in bucket_args:
            print(item)


def run_polymarket_json(args: list[str]) -> Any:
    cmd = ["polymarket", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise SystemExit("`polymarket` CLI is not installed or not in PATH.") from exc

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    if proc.returncode != 0:
        detail = stderr or stdout or f"exit_code={proc.returncode}"
        raise SystemExit(f"Command failed: {' '.join(cmd)} | {detail}")

    payload = parse_json_or_error(stdout)
    if isinstance(payload, Mapping) and payload.get("error"):
        raise SystemExit(f"Polymarket CLI error for {' '.join(cmd)}: {payload['error']}")
    return payload


def parse_json_or_error(raw: str) -> Any:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"CLI output is not valid JSON: {raw[:200]}") from exc


def extract_market_candidates(payload: Any) -> list[Mapping[str, Any]]:
    candidates: list[Mapping[str, Any]] = []
    for item in walk_dicts(payload):
        if looks_like_market(item):
            candidates.append(item)

    deduped: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        key = first_str(item, "id", "slug", "question")
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def looks_like_market(item: Mapping[str, Any]) -> bool:
    if first_str(item, "question", "title") and first_str(item, "id", "slug"):
        return True
    if "condition_id" in item or "conditionId" in item:
        return True
    if isinstance(item.get("outcomes"), list) and len(item.get("outcomes", [])) >= 2:
        return True
    return False


def find_condition_id(payload: Any) -> str | None:
    keys = (
        "condition_id",
        "conditionId",
        "clob_condition_id",
        "clobConditionId",
    )
    for item in walk_dicts(payload):
        for key in keys:
            value = item.get(key)
            if isinstance(value, str) and value.startswith("0x"):
                return value
    return None


def extract_token_rows(market_payload: Any, clob_payload: Any) -> list[TokenRow]:
    from_pairs = extract_outcome_pairs(market_payload) + extract_outcome_pairs(clob_payload)
    rows: list[TokenRow] = []
    for token_id, label in from_pairs:
        bucket = parse_bucket_lower_bound(label)
        rows.append(
            TokenRow(
                token_id=token_id,
                label=label,
                bucket=bucket,
                open_ended=is_open_ended(label),
            )
        )

    deduped: list[TokenRow] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.token_id, row.label)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def extract_outcome_pairs(payload: Any) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in walk_dicts(payload):
        # Variant: explicit token rows, e.g. {"token_id":"...","outcome":"81-82"}
        token_id = first_str(item, "token_id", "tokenId", "asset_id", "assetId")
        label = first_str(item, "outcome", "label", "name", "title")
        if token_id and label:
            pairs.append((token_id, label))

        # Variant: paired arrays: outcomes + clob token ids
        outcomes = item.get("outcomes")
        token_ids = (
            item.get("clobTokenIds")
            or item.get("clob_token_ids")
            or item.get("token_ids")
            or item.get("tokenIds")
        )
        if isinstance(outcomes, list) and isinstance(token_ids, list):
            for outcome, tok in zip(outcomes, token_ids):
                if tok is None or outcome is None:
                    continue
                pairs.append((str(tok), str(outcome)))
    return pairs


def walk_dicts(payload: Any) -> Iterable[Mapping[str, Any]]:
    stack = [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, Mapping):
            yield item
            for value in item.values():
                stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)


def is_open_ended(label: str) -> bool:
    text = label.lower()
    return any(token in text for token in ("below", "above", "under", "over", "+", "or less", "or more"))


def parse_bucket_lower_bound(label: str) -> int | None:
    numbers = re.findall(r"-?\d+(?:\.\d+)?", label)
    if not numbers:
        return None
    try:
        return int(math.floor(float(numbers[0])))
    except ValueError:
        return None


def first_str(payload: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


if __name__ == "__main__":
    main()

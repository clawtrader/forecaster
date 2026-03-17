## Demo Plan

Use this file when deciding whether a CoinGecko CLI command is safe to use on the free plan.

### Current limits checked on 2026-03-17

Official CoinGecko docs indicate Demo/free includes:
- `30 calls/minute`
- `10,000 monthly credits`

For this repo, monthly credits are the practical bottleneck.

### Safe polling budgets

Assuming one `cg price` request counts as one API call:

| Batched call cadence | Approx calls / 30 days | Safe on Demo |
|---|---:|---|
| every 1 minute | 43,200 | No |
| every 2 minutes | 21,600 | No |
| every 3 minutes | 14,400 | No |
| every 5 minutes | 8,640 | Yes |
| every 10 minutes | 4,320 | Yes |
| every 15 minutes | 2,880 | Yes |

### What to use on Demo

Good:
- `cg price --ids bitcoin,ethereum,solana -o json`
- `cg search ...`
- `cg history ... --interval hourly`
- `cg history ... --interval daily`
- `cg commands -o json`
- `--dry-run` for command planning

Avoid:
- `cg watch`
- `cg top-gainers-losers`
- `cg history ... --interval 5m`
- frequent `cg markets --total ...` loops

### Why this matters for fast markets

Polymarket 5-minute markets need a higher-frequency execution signal than Demo/free CoinGecko can provide continuously.

Recommended split:
- Binance: primary high-frequency momentum source
- CoinGecko CLI: low-frequency confirmation source every 5 to 15 minutes, or on-demand before a trade

### Upstream references

- CoinGecko CLI docs: `https://docs.coingecko.com/docs/cli`
- CoinGecko pricing: `https://www.coingecko.com/api/pricing/`
- CoinGecko common errors / rate limit: `https://docs.coingecko.com/reference/common-errors-rate-limit`
- `third_party/coingecko-cli/README.md`
- `third_party/coingecko-cli/cmd/watch.go`
- `third_party/coingecko-cli/cmd/history.go`

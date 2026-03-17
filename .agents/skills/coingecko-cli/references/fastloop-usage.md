## Fast-Loop Usage

Use this file when integrating CoinGecko CLI output into the Polymarket fast-market workflow.

### Core asset IDs

- BTC: `bitcoin`
- ETH: `ethereum`
- SOL: `solana`

### Preferred request shape

Always batch the three assets into one request:

```bash
cg price --ids bitcoin,ethereum,solana -o json
```

This is better than three separate `cg price` calls because it reduces rate-limit usage by 3x.

### Example JSON workflow

```bash
cg price --ids bitcoin,ethereum,solana -o json > /tmp/cg_prices.json
cat /tmp/cg_prices.json
```

Use the returned USD prices to compute a slower confirmation momentum:
- current BTC price vs stored BTC price from 5 minutes ago
- current ETH price vs stored ETH price from 5 minutes ago
- current SOL price vs stored SOL price from 5 minutes ago

### Suggested Polymarket integration pattern

For the existing fast-loop bot:

1. Keep Binance as the primary execution signal.
2. Store the latest CoinGecko batched snapshot every 5 minutes.
3. Before a trade:
   - check current Binance momentum
   - compare against the last CoinGecko-confirmed direction
4. If both sources agree:
   - keep normal confidence
5. If Binance is strong but CoinGecko disagrees:
   - lower confidence, widen thresholds, or skip

### Example operator commands

Current prices:
```bash
cg price --ids bitcoin,ethereum,solana -o json
```

Resolve a symbol or name:
```bash
cg search btc
cg search solana
```

Inspect CLI capabilities:
```bash
cg commands -o json
```

Show the exact API request:
```bash
cg price --ids bitcoin,ethereum,solana --dry-run
```

Slower context:
```bash
cg history bitcoin --days 1 --interval hourly -o json
cg history ethereum --days 7 --interval hourly -o json
cg history solana --days 30 --interval daily -o json
```

### Things not to assume

- `cg watch` is not usable on Demo/free
- 5-minute historical intervals are not available on Demo/free
- CoinGecko Demo is not a substitute for a per-minute execution feed for 5-minute Polymarket markets

### Vendored source pointers

- CLI README: `third_party/coingecko-cli/README.md`
- auth flow: `third_party/coingecko-cli/cmd/auth.go`
- price command: `third_party/coingecko-cli/cmd/price.go`
- command catalog: `third_party/coingecko-cli/cmd/commands.go`
- watch restrictions: `third_party/coingecko-cli/cmd/watch.go`
- history restrictions: `third_party/coingecko-cli/cmd/history.go`

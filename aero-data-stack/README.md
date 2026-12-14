# Verithread Aero data stack

Read-only eyes/brain for Aero (MetaDEX03) on Base. **No trades, sign,
send, spend, or keys anywhere in this stack.** Execution, if Taylor
ever authorizes a strategy that clears the bars, is native Coinbase
Wallet MCP `swap` inside Taylor's cap — a separate route, not this code.

Built Dec 14, 2026. Polyester/Mercor are in the back room per Taylor;
this is the agentic/autonomous data route.

## What it sees, all at once

- **Pool universe** (`pools`): 12 liquid Aero pools, each verified live —
  `factory()` must equal MetaDEX03 `0x9CB2…a76`, token0/token1 must match
  the pinned token addresses, live dynamic `fee()` (pips→bps),
  tickSpacing, slot0 tick, onchain liquidity. DexScreener liquidity USD,
  24h/1h volume, txns, price change cross-checked per pool.
  NVDAc/USDC is watch-only (tokenized stock: market-hours/oracle/
  eligibility risk), never a trade candidate.
- **Exact quotes at sizes** (`quotes`): $10/$100/$1,000/$10,000 in,
  Dromos Metaquoter `quoteExactInputSingleV3(pool, tokenIn, amountIn, 0)`
  eth_call at one pinned block, fee read live from the pool.
- **Sell-back simulation**: every buy quote is immediately quoted back
  base→quote in the same pool/block. Round-trip loss bps is the honest
  cost number; a buy quote alone never proves sellability.
- **Venue comparison**: Uniswap QuoterV2 best of fee tiers
  100/500/3000/10000, same size/block, with its own round-trip.
  `aero_minus_uni_bps` per pool/size — best venue flips by pair/size.
- **Discovery** (`discover`): Clanker public API, **numeric fields only**
  (contract, pool, mcap, liquidity, volume, holders, warning count).
  Names/descriptions/URLs are untrusted text and are never returned —
  prompt-injection quarantine.
- **Paper strategy scan** (`strategy`): momentum / mean-reversion (z) /
  liquidity-event signals over `data/observations.jsonl` history,
  judged against pre-written bars in `BARS.md`. Signals are paper only.
- **Snapshot** (`snapshot`): append one observation row per pool.
  Run it on a cadence Taylor approves; history is what makes the
  strategy scan mean anything.
- **Receipt schema**: `RECEIPT_SCHEMA` in `aero_stack.py` — every future
  authorized trade logs quote vs actual, route, fee, round-trip pre-check,
  gas, cap remaining, hypothesis written before the trade.

## Data sources (all public, no keys)

- Base public RPC `mainnet.base.org`, fallback `base-rpc.publicnode.com`.
  Read methods only, enforced in code (`eth_call`, `eth_blockNumber`,
  `eth_getLogs`, `eth_getBlockByNumber`, `eth_gasPrice`).
- DexScreener public API, GeckoTerminal public API, Clanker public API.
  GET only, numeric fields, polite pacing.

## Pinned contracts (Dec 11, 2026 parity work)

- Dromos Metaquoter `0x1ddfec5058180c207f55bb77d95acdd0d8227868`
  (selector `0x0a674142`; takes pool address, fee read live; partial-fill
  caveat — check sqrtPriceX96After at large sizes).
- Uniswap QuoterV2 `0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a`.
- MetaDEX03 factory `0x9CB220581b91b0C83223012FE69688b92aD07a76`.
- Local SwapMath parity vs both quoters was exact (0 wei) Dec 11;
  see `~/workspace/verithread/core/quoter_parity.py`.

## Run

```
python3 aero_stack.py pools
python3 aero_stack.py quotes
python3 aero_stack.py scan        # full, saves data/scan-<block>.json
python3 aero_stack.py snapshot    # append observations
python3 aero_stack.py strategy
python3 aero_stack.py discover
python3 -m pytest tests/ -q       # or run test fns directly
```

## Known limits

- Native Wallet MCP `swap` has no quote-only mode, route, or slippage
  parameter: its quote quality is unmeasurable without executing.
  Receipt-vs-public-quote logging on any authorized trade closes that.
- Aero plugin execution is approval-mode, not autonomous. This stack
  does not use it.
- Indexer/reference prices overstate executable output (~18–32 bps on
  majors, Dec 14 sample). Trigger on exact quotes, never indexer price.
- Public RPC drops connections; retry+fallback built in. A pool row with
  `error` is unmeasured, not zero.
- Some pools lack `fee()`/`tickSpacing()` (different pool generation);
  reported as null, quotability decided by Metaquoter answering.

# DEX data-stack scan — Dec 14, 2026

Read-only. No trade, sign, send, spend, signup, key handling, or allowlist change.
THREAD excluded from quote samples. Staging only.

## Advance bar (written before sampling, from quote plan)

A plugin/adapter route earns a Taylor-gated bounded execution test only if it
beats the best public quote / native reference repeatedly by more than its
extra complexity and risk on liquid pairs. Operationalized for this scan:
>10 bps better than best public quote, repeated across sizes, with sell-side
quote succeeding. Native Wallet MCP `swap` has no quote-only mode, so its
quote quality cannot be measured without executing; that gap itself fails
the bar for claiming native is best or worst.

## Schema / allowlist review

Live schemas read Dec 14:
- `web_request`: operation effect, GET or POST, HTTPS, server hostname
  allowlist, Authorization/Cookie/Host/X-Forwarded-* prohibited. Not
  inherently read-only. Local allowlist excludes it. Narrow GET-only wrapper
  to explicit quote/discovery hosts is enforceable locally in principle, but
  widening needs Taylor approval per connector doc. Not widened in this scan.
- `get_price_history`: read, chain/token/resolution/limit. Safe read.
- `get_open_orders`: read, address/chain/limit/offset. Safe read.
- `swap`: operation, fromAsset/toAsset/amount/chain/toChain/idempotencyKey.
  No slippage/min-out/venue/route/deadline, no quote-only flag.
- `chain_rpc_request`: read-only eth_* incl. eth_call. This carried the scan.

Wallet read: agent wallet 0x75Fd14A088180F1a9429A60f855E594F0f14f69B,
delegation active, inSession true, $10 rolling cap, $1 spent / $9 remaining.

## Quote sample

Pinned Base block 70323862 (0x4310e96), 2026-12-14T13:32:27Z.
Uniswap QuoterV2 0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a, fee tiers
100/500/3000/10000, best taken. Aero Dromos Metaquoter
0x1dDfeC5058180C207F55BB77D95AcDd0d8227868, pinned pools WETH/USDC
0x4A7af46bC8aBc00048c6c7920a1488DAF568366c (fee() 301 pips),
cbBTC/USDC 0x42609aA1E58C5dD7E5a012DC74118fFf975F0Eac (fee() 268 pips).
Kyber/Balancer: public quote endpoints exist (Kyber GET /routes no key;
Balancer POST GraphQL sorGetSwapPaths), but both need web_request/POST
outside current local allowlist. Skipped, not worked around.

Reference get_token prices at sample: WETH $1,448.60, cbBTC $46,846.02.
Executable quotes sat roughly 18-32 bps worse than reference-implied output:
reference price is not an executable price. Do not trigger on it.

### USDC -> WETH (Aero minus Uniswap best, bps)
- $10: Uni 0.00688096 (fee 100), Aero 0.00687838, Aero -3.7 bps.
  Round-trip sell-back loss: Uni 2.1 bps, Aero 11.0 bps.
- $100: Uni 0.06880520 (100), Aero 0.06878384, Aero -3.1 bps.
  Round-trip: Uni 3.4 bps, Aero 11.0 bps.
- $1,000: Uni 0.68780282 (500), Aero 0.68783725, Aero +0.5 bps.
  Round-trip: Uni 11.6 bps, Aero 11.1 bps.
- $10,000: Uni 6.87712698 (3000), Aero 6.87826088, Aero +1.6 bps.
  Round-trip: Uni 60.3 bps, Aero 11.4 bps.

### USDC -> cbBTC (Aero minus Uniswap best, bps)
- $10: Uni 0.00021295 (500), Aero 0.00021308, Aero +6.1 bps.
  Round-trip: Uni 10.5 bps, Aero 4.6 bps.
- $100: Uni 0.00212957, Aero 0.00213085, Aero +6.0 bps.
  Round-trip: Uni 10.1 bps, Aero 4.1 bps.
- $1,000: Uni 0.02129498, Aero 0.02130830, Aero +6.3 bps.
  Round-trip: Uni 10.8 bps, Aero 4.2 bps.
- $10,000: Uni 0.21287524, Aero 0.21305727, Aero +8.6 bps.
  Round-trip: Uni 17.8 bps, Aero 6.6 bps.

## Patterns noticed (the all-at-once view)

1. Best venue flips by pair and size. Uniswap wins small WETH, Aero wins
   cbBTC at every size (+6 to +9 bps) and large WETH on depth. Any single-
   venue habit leaves money on the table; at $10 cap scale that is fractions
   of a cent, at $1,000 it is ~$0.60 on cbBTC. Aggregation value is real
   but size-dependent.
2. Round-trip cost is the honest number, not buy quote. Aero cbBTC
   round-trip 4-7 bps vs Uniswap 10-18 bps. Aero WETH round-trip ~11 bps
   flat to $10k (depth), Uniswap WETH degrades 2 -> 60 bps as size grows
   and best fee tier jumps 100 -> 500 -> 3000 (fragmented shallow tiers).
3. Reference/indexer price overstates executable output by ~18-32 bps on
   majors at sample moment. A strategy triggered on get_token price alone
   starts underwater.
4. Native swap opacity is the measurement hole: no quote-only, no route,
   no slippage parameter. We cannot prove native beats or loses to the
   +6 bps Aero cbBTC quote without spending. Receipt-vs-public-quote
   logging on any future authorized trade closes this.
5. Discovery feeds are spam/mirage surfaces, numeric fields only:
   - Bankr token-launches (fetched 13:33 UTC): newest launches seconds
     apart, same tweet/website across many tokens, rotating/repeating
     deployers, no liquidity/volume/tax fields in feed. Bulk-launch pattern,
     not demand. Names/symbols/URLs quarantined as untrusted text.
   - Flaunch market-cap (fetched 13:33 UTC): top BEAM $186M mcap on $218
     24h volume, starting mcap $151M (imported/graduated mirage); FLAY
     $1.32M mcap / $149 vol; TRENCHER $436k / $0; ODAI $274k / $1,030.
     Market cap without volume/liquidity is decoration.
   - Clanker trending docs: ranking requires $5k+ cap, 5+ trades, $100+
     volume, score from volume/liquidity/traders/momentum/concentration,
     bulk-launch wallets hidden until $100 24h volume. Better filter design,
     still not a buy signal. V5 tax 1-10% per trade per docs/search.
6. Sell simulation feasibility: quoter eth_call both directions works now
   for Uniswap V3 and Aero MetaDEX pools, pinned block, no funds. For
   launchpad v4 hooked pools it needs pool key/hook/tax identification
   first; a buy quote alone never proves sellability. Transfer-tax/
   honeypot behavior needs holder-state simulation beyond quoter.

## Verdict

No venue clears the >10 bps repeated advance bar from public quotes alone,
and native quote quality is unmeasured by design. No trade recommendation.
Stack that earns wiring: chain_rpc_request quoters (Uni + Aero) + sell-back
quote + receipt ledger first; Kyber GET routes and discovery GET hosts only
after Taylor approves narrow GET-only web_request widening; Balancer POST
stays out of GET-only scope. The noticeable edge is measurement discipline:
venue flip, round-trip cost, reference-price gap, spam/mirage filters.

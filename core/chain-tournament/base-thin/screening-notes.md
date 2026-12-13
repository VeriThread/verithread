# Base thin/new Aero + Uniswap V3 — 24h tournament screening

> **PAPER / READ-ONLY.** No secrets, signups, spending, signing, or deployment. Non-security pairs only; no tokenized stocks. Majors WETH/USDC, cbBTC/USDC, cbBTC/WETH, NVDAc excluded (already measured).

- Screening snapshot: **2026-12-13T04:39:50.746894+00:00** (block 69,732,082); pinned-pool liq/vol refreshed **2026-12-13T04:42:00.469101+00:00** (block 69,732,731).
- Sources: DexScreener public API (search + token-pairs + pairs, no key) for liq/vol; public Base RPC (host `base-rpc.publicnode.com` only) for on-chain pool/token reads; Sourcify public API (chain 8453) for verified token ABIs incl. proxy implementations.
- Venue rule: DexScreener `dexId=aero` treated only as a candidate — every pinned pool's `factory()` was read on-chain. Aero = MetaDEX factory `0x9CB220581b91b0C83223012FE69688b92aD07a76`; Uniswap V3 = `0x33128a8fC17869897dcE68Ed026d694621f6FDfD`. Legacy Aerodrome (`dexId=aerodrome`, slipstream/v2) excluded even where liquid — it is a different factory/quoter surface.

## Criteria

- Liquidity roughly $50k–$3M and 24h volume >$50k **per pool** for the strict tier; near tier pins a route where one pool misses, with the deviation named (thin second venue is the hypothesis, not a pass).
- Second venue required: Aero MetaDEX vs Uniswap V3, or two Aero tick spacings (EURC/USDC has both).
- Tokens verified-ish: on-chain symbol/decimals match, Sourcify-verified ABI, tax/pause/blacklist function scan (below).

## Denominator screened

- Seed symbols: 58 (AERO, VIRTUAL, DEGEN, BRETT, TOSHI, MORPHO, AAVE, LINK, wstETH, weETH, USDbC, EURC, cbETH, UNI, PYTH, WELL, SEAM, EXTRA, DAI, ZORA, CLANKER, SNX, CRV, LDO, INJ, PENDLE, ENA, AIXBT, MOG, KAITO, TIBBIR, BANKR, REI, MAMO, AVNT, tBTC, USDT, USDS, GHO, OP, ARB, PEPE, WBTC, COMP, SKY, GRT, FET, RENDER, cbSOL, SOL, HYPE, KEYCAT, DOGINME, GAME, LUNA, VVV, FLOCK, COOKIE); canonical token resolved for 51 (unresolved: DAI, ENA, MOG, BANKR, cbSOL, DOGINME, LUNA — no exact-symbol Base pair in search results).
- Unique Base pairs seen (search + token-pairs, deduped): **1,084**.
- Venue+token filter kept 137 pools (Aero-MetaDEX-candidate or Uniswap V3, both tokens in seed set + WETH/USDC); excluded by dex included uniswap-non-v3 418, legacy aerodrome 200, pancakeswap 72, plus 75 pools with a non-seed token.
- Routes with a second venue: **31**; pinned **9 routes / 19 pools** (5 strict, 4 near). Full candidate-route list with liq/vol is in `screening.json`.
- Limitations: DexScreener token-pairs returns at most ~30 pairs/token, so the denominator is pairs *seen*, not a Base pool census; seed-symbol universe only — new pools on unseeded tokens are out of scope. Liq/vol are third-party snapshots and move (e.g. MORPHO Aero liq read $62k at screen, $145k at refresh); re-pull before the scan. Low-mention seeds (ARB, PEPE, SKY…) resolved to lookalike tokens and produced no pinned routes; nothing was pinned on weak identity.

## Pinned routes

| Route | Tier | Venue | Pool | fee snapshot | tickSpacing | Liq | Vol 24h |
|---|---|---|---|---:|---:|---:|---:|
| USDC/VVV | strict | aero_metadex | `0xc5De7F0514E7531dea5d71A30597c4cf131f533A` | 18.99 bps | 50 | $515,595 | $1,112,351 |
| USDC/VVV | strict | uniswap_v3 | `0x67A11022B7B6ed66f81233F6C8Ed6e48F7826530` | 30.00 bps | 60 | $1,108,881 | $445,944 |
| EURC/USDC | strict | aero_metadex | `0x6eaEc4F69c92BD16a4B018Ceb6FE7A446A113598` | 0.70 bps | 1 | $206,399 | $981,617 |
| EURC/USDC | strict | aero_metadex | `0xdc65a7a69E1d647b12E87de6C1C7a84Db80C0703` | 0.70 bps | 50 | $621,331 | $147,131 |
| EURC/USDC | strict | uniswap_v3 | `0x7279c08A36333e12c3Fc81747963264c100D66fB` | 5.00 bps | 10 | $146,489 | $232,993 |
| AAVE/WETH | strict | aero_metadex | `0x52C53a3232C84cB17b05349d68c9fd75df549e03` | 15.08 bps | 200 | $876,386 | $686,688 |
| AAVE/WETH | strict | uniswap_v3 | `0x2e86514CFd61Fb19c5cf2b879d536D273d6E693d` | 30.00 bps | 60 | $171,562 | $97,077 |
| MORPHO/WETH | strict | uniswap_v3 | `0x2F42Df4aF5312B492E9d7F7b2110D9c7bf2D9e4F` | 30.00 bps | 60 | $525,204 | $213,074 |
| MORPHO/WETH | strict | aero_metadex | `0x3626a7c07CF4a7EdEF2eC5d5d4B25bc8ab2C03F2` | 27.00 bps | 200 | $144,924 | $103,224 |
| VIRTUAL/WETH | strict | aero_metadex | `0x792f465e0434fB1028EA3BfeB05240CB839C4e04` | 4.15 bps | 100 | $173,401 | $124,242 |
| VIRTUAL/WETH | strict | uniswap_v3 | `0x9c087Eb773291e50CF6c6a90ef0F4500e349B903` | 5.00 bps | 10 | $208,390 | $99,860 |
| WETH/cbETH | near_second_venue_thin | aero_metadex | `0x03bf20662F76312aEc31EF28d4a024E1ECa108Af` | 0.40 bps | 1 | $1,884,827 | $3,026,838 |
| WETH/cbETH | near_second_venue_thin | uniswap_v3 | `0xA9DaFa443a02FBc907Cb0093276B3E6F4ef02A46` | 1.00 bps | 1 | $29,596 | $28,664 |
| VVV/WETH | near_vol_just_under | uniswap_v3 | `0x1D2bdB7117a5A7D7fE4c1d95681a92e4Df13bB69` | 100.00 bps | 200 | $1,122,360 | $160,684 |
| VVV/WETH | near_vol_just_under | aero_metadex | `0x9f11C9E86Ef74dD8Bc6b3eEfA9Ff20a96B7f3ffE` | 70.91 bps | 200 | $592,444 | $45,329 |
| WETH/wstETH | near_liq_and_uni_vol | aero_metadex | `0x7f5964d8130D4F0c2ed9e7A4d6516bDdC218ce95` | 0.50 bps | 1 | $44,705 | $110,816 |
| WETH/wstETH | near_liq_and_uni_vol | uniswap_v3 | `0x20E068D76f9E90b90604500B84c7e19dCB923e7e` | 1.00 bps | 1 | $50,656 | $16,376 |
| LINK/WETH | near_uni_vol | aero_metadex | `0x0Ae5f0a9D1B7824d340c56070Dc3a329E4A75a75` | 22.43 bps | 100 | $159,342 | $56,352 |
| LINK/WETH | near_uni_vol | uniswap_v3 | `0x224a5D3f2155f2F85Af70B6D72AEa61a15273ff4` | 30.00 bps | 60 | $46,420 | $8,178 |

Fee snapshots are **not** scan inputs: Aero `fee()` is dynamic and the scan must use the actual fee at each trigger block (median-fee screens banned — the Robinhood PONS kill). Uniswap fees are fixed tiers. Indicative two-leg fee bands at snapshot: EURC/USDC 1.4 bps (Aero↔Aero) / 5.7 (Aero↔Uni), cbETH/WETH 1.4, wstETH/WETH 1.5, VIRTUAL/WETH ~9.2, VVV/USDC ~49, AAVE/WETH ~45, LINK/WETH ~52, MORPHO/WETH 57, VVV/WETH ~171 bps (1% Uni tier — widest band, pinned for its volume, expect it to need very large gaps).
Excluded VVV/WETH Aero anchor pool (liq ~$4.8M, above the $3M cap) is recorded in `screening.json` candidate routes, not pinned.

## Token checks (Sourcify verified ABI + on-chain symbol/decimals)

All 10 pinned tokens: on-chain symbol/decimals match expectation; Sourcify-verified (exact_match or match), proxy implementations followed where present.
- No transfer-tax / fee-on-transfer functions found in any pinned token ABI.
- USDC and EURC (Circle fiat tokens, proxies): implementation exposes `blacklist`/`pause`/`mint`/`owner` — issuer freeze/pause risk by design; acceptable as quote assets for paper measurement, must be priced as a custody/execution risk before any capital discussion.
- VVV, VIRTUAL, LINK, MORPHO (proxy): `mint` + `owner` present, no pause/blacklist/tax functions. AAVE, cbETH (proxy): `mint` only in scan set. wstETH (proxy), WETH: none of the scanned risk functions.
- ABI function-name scan only — it does not prove absence of tax/pause logic inside transfer paths; label remains verified-ish, not audited.

## Screened out / reserve (why headline names are not pinned)

- **AERO**: no AERO/WETH or AERO/USDC MetaDEX pool in the screened set (1 `aero` pool in top-30, not vs WETH/USDC; Uni V3 AERO/WETH liq $832k / vol $205k has only legacy-Aerodrome as counterpart).
- **DEGEN**: no MetaDEX pool in top-30; best Uni V3 vol only ~$9.7k. **BRETT**: Aero $11.8k liq / $7.1k vol, Uni $59.6k / $3.6k — both fail vol. **TOSHI**: Uni $663k / $78.6k but Aero second venue only $4.5k liq. **ZORA / CLANKER**: Aero second venues $3.3k / $7.9k liq, vol <$21k on best Uni pool.
- **weETH / USDbC**: second venues exist but liq/vol far under bars (weETH Aero $10.8k/$11.3k; USDC/USDbC both pools <$10k liq).
- Reserve if a pinned route dies before the scan: SOL/USDC (Aero $243k liq / $1.25M vol, Uni $69.9k / $8.2k — Uni vol fails; bridged SOL identity needs its own check), REI/WETH (Aero $741k / $179k, Uni $28.2k / $11.1k — higher token risk), AVNT/USDC (Aero $434k / $121k, Uni second venue $8.3k liq — token name resolved as 'Veranta', identity unverified), EURC/WETH (Aero $279k / $191k, Uni pool is dust $126).
- 31 candidate routes total are listed in `screening.json`; the rest fail liq/vol on at least one leg by a wide margin.

## Rules + advance/kill bars (written before the 24h scan)

- Actual fee at trigger block mandatory (Aero fee() is dynamic); median-fee screens banned (Robinhood PONS kill).
- Headline counts are episodes, not rows; EV = episodes x capture rate x median positive net, with CI.
- Capture counts are lower bounds; state pool denominator and excluded venues (legacy Aerodrome, PancakeSwap etc. not in pinned set).
- Advance/kill bars below written before the 24h scan runs.
- **Advance to 7-day replay:** >=3 exact episodes with net >=$2 surviving +2-block lag (sizes $500/$2,500/$10,000, full cost stack, actual fee at trigger), OR >=1 exact episode >=$10 at +2 blocks.
- **Park (shadow/record only, Taylor-approved):** 1-2 exact episodes >=$2 at +2 blocks and none >=$10: no 7d replay yet, shadow/record only if Taylor approves.
- **Kill:** zero exact episodes >=$2 at +2 blocks, or all would-fires vanish under actual-fee-at-trigger / are single stale-pool artifacts.
- passing 24h advances only to 7d replay; live execution/capital/deployment/Sepolia remain Taylor-gated regardless.
- Capture analysis must state this pinned denominator (9 routes / 19 pools) and excluded venues (legacy Aerodrome, PancakeSwap, Uni v2/v4, other DEXes) — capture counts are lower bounds.

## Files

- `screening.json` — machine-readable pinned set, on-chain verification, denominator, candidate routes, token checks.
- `screen.py` / `finalize.py` — reproducible screen + pin/verify steps (public endpoints only, no keys). `_screen_raw.json` — intermediate candidate dump.

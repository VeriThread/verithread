# Aero data stack — built + first scan, Dec 14, 2026

Read-only. No trades/sign/send/spend/keys. Staging only, nothing pushed.
Polyester/Mercor back room per Taylor; this is the agentic data route.

Stack: `~/workspace/verithread-aero-data-stack/` (`aero_stack.py`,
README, BARS.md, tests 8/8 pass, data/scan-70327927.json,
data/observations.jsonl seeded with first snapshot).

## What was built

- Pool universe: 12 liquid Aero pools, live-verified `factory()` ==
  MetaDEX03 0x9CB2…a76 and token0/token1 match pinned addresses,
  live dynamic fee, tickSpacing, slot0, onchain liquidity +
  DexScreener liquidity/volume/txns/change. NVDAc watch-only.
- Exact quotes $10/$100/$1k/$10k via Dromos Metaquoter eth_call at one
  pinned block; sell-back simulation every quote (round-trip bps);
  Uniswap QuoterV2 best-tier comparison same block/size.
- Clanker discovery numeric-only (text quarantined; API 400s limit>20;
  feed carries no liquidity/volume fields — price/starting mcap only).
- Paper strategy scan (momentum/mean-reversion/liquidity-event) vs
  pre-written bars (BARS.md): advance = exact net >10 bps after costs,
  ≥30 episodes, liq ≥$25k, vol ≥$5k, round-trip ≤50 bps.
- Receipt schema for any future authorized trade. Public RPC only
  (mainnet.base.org + publicnode fallback, read methods enforced),
  DexScreener/Gecko/Clanker public GET, no keys.

## First scan — block 70327927, 2026-12-14T13:46Z, WETH spot $1,452.56

All 12 pools MetaDEX03 + tokens match. Fees live: WETH/USDC 3.01 bps,
cbBTC/USDC 1.98, cbBTC/WETH#2 0.85, cbETH/WETH 0.40, EURC/USDC 0.76,
wstETH/WETH 0.50, VIRTUAL/WETH 4.06. Liquidity $50k–$6.4M, 24h volume
$113k–$145M (cbBTC/WETH#2 is the volume monster: $144.6M on $6.4M liq).

Patterns noticed, all-at-once:

1. **Aero round-trip beats Uniswap almost everywhere.** Aero RT loss:
   cbBTC/WETH#2 1.7–2.2 bps, cbETH/WETH 0.8, wstETH 1.0–2.2, EURC
   1.5–12.4, cbBTC/USDC 4.1–5.9, WETH/USDC ~6.0–6.4 flat to $10k.
   Uniswap RT: 10–18 bps cbBTC, WETH degrades 2.1→23.6 bps by $10k,
   cbETH $10k RT 2,619 bps (thin Uni tier — venue absence, not edge).
2. **Buy-quote diff smaller than RT diff.** Aero−Uni buy: WETH −0.9 bps
   at $10 → +6.5 at $10k; cbBTC/USDC +1.4→+4.3; EURC +2.8→+4.3/+8.7.
   Best venue still flips by pair/size; Aero depth wins as size grows.
3. **Duplicate pools split flow.** Two WETH/USDC, two cbBTC/USDC, two
   cbBTC/WETH, two EURC/USDC Aero pools with different fees (e.g.
   WETH/USDC 3.01 vs #2 5.15 bps). Routing must pick pool, not pair.
4. **NVDAc gap is watch-only bait.** Aero beats Uni +147 bps at $10k,
   RT 4.9 vs 377 bps — tokenized-stock pool, excluded by rule.
5. **Thin pools punish size.** VIRTUAL/WETH RT 8.6 bps at $10 →
   511 bps at $10k. Size discipline is the strategy at $10 cap scale.
6. **Discovery feed is launch spam.** Newest Clanker tokens minutes
   apart, starting mcap ~$2.7–$4,009, no liquidity/volume in feed.
   Not a buy signal; numeric quarantine working as designed.
7. **Strategy verdict: INSUFFICIENT DATA.** One snapshot (12 obs),
   0 triggers, need ≥30 episodes exact >10 bps. No trade recommendation.
   Snapshot cadence (Taylor-approved) builds the history.

## Next

- Snapshot on cadence Taylor approves (e.g. hourly) → strategy scan
  gets episodes; exact re-simulation at trigger+lag blocks.
- Receipt-vs-public-quote logging if/when a trade is authorized —
  native swap quote quality still unmeasurable without executing.
- Kyber GET quote comparison only if Taylor approves narrow GET-only
  web_request widening; not needed for Aero eyes.

## 1-second recheck — 5 samples, Dec 14, 2026

Read-only, no trades. Same 12 pools × $10/$100/$1k/$10k = 48 rows/sample.
Pinned blocks 70331140, 70331145, 70331150, 70331155, 70331160
(block timestamps +1s each; 5 Base blocks = 1.0s chain time). Querying the
full matrix over public RPC took 54.3–58.5s/sample wall-clock, so states
were pinned by block and read historically — chain-time separation is
exact, tool latency is not 1s. Raw: `data/recheck-1s-70331140.json`
(includes cross-venue buy/sell nets). 0 errors, 240/240 rows.

Verdict: **nothing flipped negative that was positive; cross-venue
back-and-forth was negative in every sample.** Aero-buy→Uni-sell best
−0.850 bps (wstETH/WETH $10), Uni-buy→Aero-sell best −1.234 bps
(cbETH/WETH $10); 0/48 positive either direction in all 5 samples,
before gas. 1s changes were noise-scale: worst cross-venue worsening
ex-NVDAc was Uni-buy→Aero-sell WETH/USDC#2 $10k −16.560→−18.761 bps
(step 1→2, Uni RT loss +2.17 bps); Aero RT worsened at most +0.02 bps
in any step (VIRTUAL $10k). No buy-winner flips, no RT-winner flips.
Dynamic fees actually fell (WETH/USDC 5.51→5.09 bps, cbBTC/USDC
3.73→3.38), improving Aero RT by up to 1.13 bps over 4s. NVDAc
(watch-only) Aero-vs-Uni gap narrowed 1.39–1.41 bps in last step.
WETH spot $1,454.585→$1,454.523 (−0.42 bps over 4s).

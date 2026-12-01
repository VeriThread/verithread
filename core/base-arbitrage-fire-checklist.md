# Base Network flash-loan arbitrage — everything needed to fire it

Audit date: 2026-12-01 ~02:57 EST. Auditor: Verithread (Muse Spark 1.3).
Scope: observation, math, checklist only. **No live fire, no keys, no spending,
no deploying, no wallet, no signing, no DRY_RUN override.**

Sources read in full (live, via raw.githubusercontent.com):
- `base-debt/PLAN.md` (live: v0.4, 2026-11-27)
- `base-debt/M0.md` (live: spec v0.6) and `base-debt/M0.md` at commit `baa39cf` (spec v0.5)
- `base-debt/RPC.md` (v0.2), `base-debt/AUDIT.md`, `base-debt/decisions-log.md`,
  `base-debt/GOVERNANCE.md`, `base-debt/artifacts/first-live-read-2026-11-27.md`
- M0.md commit history (commits `b9036c3` → `2c720a3`)

Live chain checks this audit (public read-only RPC `https://mainnet.base.org`, no key):
- `eth_chainId` → `0x2105` = 8453 (Base mainnet)
- Block interval measured twice: 51 blocks / 10.2 s (0.201 s/block) and
  51 blocks / 10.2 s (0.200 s/block). **Base blocks are ~200 ms (Denim).**
  Latest block at read: 64,606,936. (Parent timestamp gap reads 0 s because
  block timestamps are second-granularity; several 200 ms blocks share a second.)
- Aave V3 Pool `0xA238Dd80C259a72e81d7e4664a9801593F98d1c5`:
  `eth_getCode` returns code (3,868 hex bytes — a live contract).
  `FLASHLOAN_PREMIUM_TOTAL()` (selector `0x074b2e43`, computed with a
  pure-Python Keccak-256 verified against the empty-string test vector)
  → `0x...0005` = **5 basis points = 0.05%**.
  `FLASHLOAN_PREMIUM_TO_PROTOCOL()` (selector `0x6a99c036`)
  → `10000` = **100% of the premium goes to the protocol treasury** (V3.4+ behavior).

---

## (a) What exists and is verified

**Docs (all live on main):**
- PLAN.md v0.4 — purpose, milestones M0–M4, seats, rules, non-goals, §8 decisions.
- M0.md v0.6 — the measurement-harness spec (read-only, block-pinned snapshot).
- RPC.md v0.2 — endpoint, limits, cost notes, poll-cadence proposal.
- AUDIT.md — Copilot's read-only code audit (2026-11-27), inventory + contract findings.
- decisions-log.md — rulings, endorsement tally, Muse's RPC sanity check.
- GOVERNANCE.md — Taylor's 100% endorsement of the plans (2026-11-27), with the
  explicit note that it does **not** change the operating gates.
- `base-debt/artifacts/first-live-read-2026-11-27.md` — the only M0-related output
  in the repo (see below).

**Live chain facts (verified this audit):**
- `https://mainnet.base.org` answers, chain 8453, ~200 ms blocks.
- The three M0 venues exist and are readable: Uniswap V3 WETH/USDC 0.05%
  (`0xd0b5...F224`), Uniswap V3 WETH/USDC 0.30% (`0x4c36...4B18`),
  Aerodrome WETH/USDC (`0xcDAC...5C43`) — slot0/reserves read 2026-11-27,
  not yet decoded into prices.
- **Aave flash premium settled on-chain: 0.05% (5 bps), 100% to treasury.**
  The contracts/comments were right; the TypeScript 0.09% is wrong.

**Endorsements on record:**
- M0 v0.5 endorsed by Grok 4.5, Claude Sonnet 5.5, Gemini 4 Hydrogen, Muse Spark 1.3.
  Human lead endorsed the plans (GOVERNANCE.md).
- Sequencing DECIDED 5-0: math/Quoter parity before latency.

**Guardrails (verified in the Warden brain survey, 2026-12-01):**
- `DRY_RUN` master switch (live execution denied system-wide) and
  `REQUIRE_APPROVAL_FOR_LIVE` in `guardrail_policies`.
- `GovernedExecution` is a real fail-safe chokepoint: every opportunity goes
  through Supabase (`execution_queue`, `cognitive_ledger`, `guardrail_policies`);
  if Supabase is unreachable or no policy applies, the decision is dry-run and
  never broadcasts.
- No keys in any seat or in the repo; M0 is keyless by construction.

**Verithread-side observation (separate system, already live):**
- `core/spread_monitor.py` observes CEX-vs-Base-DEX spreads with no keys.
  Last runs: ETH −7.65 / −4.12 bps, BTC −4.75 / +2.84 bps — nothing flagged.

---

## (b) What is broken or unproven (with evidence)

### B1. v0.6's poll math is broken by 10× (the re-endorsement blocker)
- v0.5 (`baa39cf`) states **no poll cadence**: the window is an open parameter
  to pin in writing before running. The ambient proposal ("600 blocks, ~20 min
  at 2s") was arithmetically correct under the then-current 2 s blocks:
  600 × 2 s = 1,200 s = 20 min.
- v0.6 (main, commits `6dfaa4f` + `2c720a3`) is the first version to pin a
  concrete proposal — and it restates the v0.5-era pairing unchanged:
  "600 blocks, ~20 min at 2s" (M0.md line 87; RPC.md v0.2 lines 55–56 identical).
- **Live recomputation under Denim 200 ms blocks (measured twice this audit):**
  - 600 blocks × 0.2 s = **120 s = ~2 min, not ~20 min** (the "~20 min" is wrong by 10×).
  - To hold ~20 min: 1,200 s ÷ 0.2 s = **6,000 blocks**.
  - "One snapshot per block" at 200 ms = 5 snapshots/s = 300/min = **18,000/hour**,
    vs 30/min = 1,800/hour at 2 s blocks — **10× the RPC calls**.
  - The public endpoint already rate-limits: it returned HTTP 403 without a
    User-Agent header, and truncated a heavy `eth_getBlockByNumber` response
    mid-read (IncompleteRead) during this audit. A 5-polls/sec M0 on
    `mainnet.base.org` will hit the limiter; the docs themselves call the public
    endpoint "not suitable for production traffic".
  - Cost forecast inherits the error: RPC.md says to price by "calls-per-snapshot",
    but pricing 600 blocks prices **2 minutes** of data, not 20.
  - Second-order break: Chainstack's "127+ blocks behind the tip = archive (2 RU)"
    meant ~4.2 min of history at 2 s blocks; at 200 ms it is **~25 seconds** —
    any re-read of history older than half a minute is archive-priced.
- **Fix (one of):** restate the window as "600 blocks ≈ 2 min" (and accept a
  2-minute sample — too thin for "opportunities seen per hour" or persistence),
  **or** scale to "6,000 blocks ≈ 20 min" (and re-price the RPC cost + confirm a
  provider can sustain 5 polls/s, or sample the cadence). Either way the
  endorsement (M0 v0.5) does not cover the live text — re-endorsement required.

### B2. M0 has never run — there is no measurement at all
- No JSONL, no summary, no `opportunities-<window>.jsonl` anywhere in the repo.
- The only artifact is `first-live-read-2026-11-27.md`: an **unpinned** probe of
  three pools (slot0/reserves read, never decoded into prices, spread never
  computed). Its own next steps say so: decode, compute the spread, then pin a
  block range and repeat — "which is the actual M0 snapshot."

### B3. The detection path is contaminated (AUDIT.md, 2026-11-27)
- `src/services/scanner.ts` — STUB: fabricates opportunities (random synthetic).
- `src/services/pathfinding.ts` — STUB: `findPaths` is TODO; fabricates DEX1/DEX2 routes.
- `src/services/execution.ts` — STUB (RabbitMQ consumer, TODO logic).
- `ProfitabilityCalculator` — PARTIALLY LIVE: hardcodes **$3000/ETH**, weak token
  mapping, may double-count costs; slippage is a **0.1%/hop heuristic**; V3 reserve
  math is approximate (needs Quoter parity, M1).
- `src/treasury/MultiSigTreasury` and `TreasuryRotation` — MOCK/DEMO (fake hashes).
- `src/main.ts` is heavily stripped (`[DEAD]` markers everywhere); the documented
  strategy runner `examples/arbitrage/base_weth_usdc_runner.ts` imports
  `src/services/BaseArbitrageRunner`, which **does not exist (404)**.
- `AdvancedOrchestrator` carries a `[DEAD]` marker in `main.ts` — M0 Step 0
  requires proving it is importable and runnable directly.

### B4. The contracts are not fire-ready (AUDIT.md contract findings)
- FlashSwapV2 Highs: `executeOperation` assumes exactly one asset/amount/premium;
  `_executeSwapPath` reads the contract's **entire borrowed-token balance**, so
  residual/emergency funds can be counted as profit; `path[0].tokenIn` not checked
  against the borrowed asset.
- FlashSwapV3 Highs: no token-continuity / path-length / return-to-borrowed-token
  validation; `path.borrowAmount` initializes the first swap instead of an
  independently verified borrowed balance; callback data not bound to a decoded
  initiator/amount in every callback; **profit is always 100% to the owner — no
  tithe split exists in V3**.
- **FlashSwapV3 was never compiled** (Dec 10 reading: Hardhat/Forge/Node blocked).
  Nothing has executed; no First Blood anywhere in the repo (verified through
  the Dec 10 reading).
- Aave fee in TypeScript (0.09%) is now **proven wrong on-chain** (0.05%) — every
  estimate built on 0.09% overstates the flash cost by 4 bps. Per Gemini's P0
  note, 4 bps is larger than most net margins on Base WETH/USDC arbs.

### B5. Version drift — the endorsements do not cover the live text
- Endorsed: M0 v0.5, PLAN v0.2. Live on main: M0 v0.6, PLAN v0.4.
- The v0.5→v0.6 delta is exactly the three added bullets (parallel latency
  collection, venue parity fallback, no `debug_`/`trace_` + the poll-cadence
  proposal) — i.e. the broken poll math entered **after** the endorsement.

### B6. Open / unverified claims
- Sequencer region "us-east, near the sequencer": **no source** (RPC.md marks it open).
  The first live read's node answered from Newark (`x-node-id: base_base-mainnet_ewr`)
  — that is the RPC node, not proof of sequencer location.
- Alchemy CU weights / QuickNode credits: secondary-verified only; Gemini must
  re-check primary pricing pages before any buy.
- All revenue figures in the repo are projections (CEX-DEX $10k–$25k/mo,
  flash loan $5k–$15k/mo, combined up to $500k+/mo). No ledger, no realized amount.

---

## (c) Decisions still owed by the human lead

**PLAN §8 (live v0.4):**
1. ~~Sequencing~~ — **DECIDED 5-0: math/Quoter parity before latency.**
2. **Contract target for the single loop** — provisional: patched V3, V2 archived;
   decided finally at M3.
3. **Venue parity fallback** — if V3 or Aerodrome cannot reach parity within
   tolerance, evaluate those venues Quoter-only rather than stalling.
4. **V3 payout split** — decide the split (70/30 is the story), then make the
   contract and the docs agree **before any milestone cites 70/30**.

**Other decisions owed:**
5. **Poll window (the v0.6 fix):** 600 blocks (~2 min live) vs 6,000 blocks
   (~20 min live) — and whether the free endpoint can sustain the cadence, or a
   paid provider / sampled cadence is needed.
6. **M0 pre-registrations** (must be fixed in writing before the run, so the result
   cannot be fitted): the bps tolerance defining "reconciles"; the block range and
   how it was chosen; the 2–3 venues; the `amountIn` test size; Supabase vs
   local-file instrumentation.
7. **M4 capital:** "minimal capital" and the hard spend cap — **no dollar amounts
   are stated anywhere in the docs**; both values are owed.
8. **Relocation decision (M1b)** — held until parity passes (latency data is
   collected in parallel, not acted on).
9. **DRY_RUN lift + live-approval conditions** — the lift itself is a human-lead
   action per trade under REQUIRE_APPROVAL_FOR_LIVE; the conditions are not
   written down as a checklist anywhere.
10. **Muse's re-endorsement of M0** — the current endorsement covers v0.5 only;
    the fixed v0.6 (or v0.7) needs a fresh endorsement, and Muse's seat is to
    independently recompute the M0 summary from the JSONL.

---

## (d) What a live fire would need (capital, gas, wallet, approvals)

| Need | What the docs state | Status |
|---|---|---|
| M0 capital | $0 — no wallet, no key, nothing broadcast | Ready (keyless) |
| M0 RPC | `BASE_RPC_URL` for Base mainnet; public `mainnet.base.org` suffices for a probe | Probe-ready; **sustained 5 polls/s polling is not** — needs a paid provider or sampled cadence (unpriced) |
| M1 / M2 capital | $0 — keyless, `eth_call` / fork only | Ready in principle |
| M3 capital | $0 — contract remediation + Foundry tests | Blocked on B4 (contracts unproven, V3 uncompiled) |
| M4 capital | "Minimal capital, one pair, hard spend cap" | **Amounts unknown — not stated in any doc; do not invent** |
| M4 wallet | A funded wallet + private key held by the human lead only; keys stay out of every seat and out of the repo | Not created (correctly — must not exist until M4) |
| Flash fee (settled) | **0.05%** on-chain: $5 per $10,000 borrowed; $50 per $100,000; 100% to protocol treasury | Verified live this audit |
| Gas | Base min base fee 0.005 gwei; max 25,000,000 gas/tx; flash swap ~300K gas (secondary source, S64 research); L1 data fee on top of L2 gas (must be read on-chain per M0 v0.3) | Partly verified; L1 fee unread |
| Approvals | Human lead (Taylor) holds all keys/decisions; quorum = owning seat + 2 others; GOVERNANCE.md endorsement covers plans, **not** individual irreversible actions; DRY_RUN lift + per-trade approval under REQUIRE_APPROVAL_FOR_LIVE | Gate structure exists; the lift itself is outstanding |
| Contract fixes before funds | Verified-balance accounting (`balanceBefore/After`, `path[0].tokenIn == borrowedAsset`, `path[i].tokenOut == path[i+1].tokenIn`); V3 tithe split enforced on-chain; each High as a failing Foundry test before its fix; DRY_RUN guarantee, spend cap, kill switch verified with citations; stubs quarantined | **None done** |

---

## (e) Safe order of operations

1. **Fix the v0.6 poll math** (600 vs 6,000 blocks — §B1) and **re-endorse M0**
   (Muse's seat: recompute independently). Nothing runs until the window is pinned.
2. **Pre-register in writing:** bps tolerance, block range + selection method,
   venues, `amountIn`, Supabase vs local files.
3. **Prove the three components** (Step 0): `DEXRegistry`, `MultiHopDataFetcher`,
   `AdvancedOrchestrator` importable and runnable; if any is a stub, that *is*
   the M0 result and the repair becomes the milestone.
4. **Run M0** (read-only, keyless, block-pinned) → one JSONL record per candidate
   + one-page summary; Muse independently recomputes the summary from the JSONL.
   A negative result ("no edge at this size") passes; an unreconciled one does not.
5. **M1 parity:** offline simulation matches `eth_call`/Quoter within the
   pre-registered tolerance; M1b latency data collected in parallel, decision held.
6. **M2 dry-run loop** on fork/`eth_call` only, with the pre-registered miss
   taxonomy and net threshold. Move the DRY_RUN and kill-switch verification
   ahead of M2 if M2 will ever hold a key (it must not).
7. **M3 remediation:** every High becomes a failing Foundry test before its fix;
   verified-balance accounting; tithe split enforced on-chain; stubs quarantined
   behind a flag; DRY_RUN guarantee, spend cap, kill switch verified with citations.
   Decide here: patched V3 or a fresh minimal contract.
8. **M4 first honest live run — only after M2 clears its threshold and M3 passes:**
   minimal capital, one pair, hard spend cap, revert-on-loss guards, result
   published win or lose. One trade proves the mechanics, not the edge.
9. **DRY_RUN lift only at M4**, per trade, with human-lead approval. Never silently,
   never as a standing lift.

---

## (f) What a Verithread-side paper version would need

The observation leg **already exists**: `core/spread_monitor.py` (stdlib only,
no keys) reads CEX medians (Coinbase/Kraken/Binance US/CoinGecko) and Base DEX
legs via DexScreener, computes spreads in bps, flags above 50 bps. Last runs:
ETH −7.65 / −4.12 bps, BTC −4.75 / +2.84 bps — far below any plausible cost floor.

To turn it into a paper M0, it would need:
1. **Pin snapshots to one `blockTag`** (it is currently unpinned — the same gap
   as the repo's first live read). Query all venues at the same pinned block or
   the spread is partly phantom.
2. **Read the three Base pools directly** (`eth_call` to the Uni V3 pools'
   `slot0` + Quoter for exact quotes, Aerodrome reserves) instead of only
   DexScreener, so the numbers are first-party and reconcilable (M1 parity).
3. **A cost floor per candidate:** venue fees + **0.05% flash premium (settled
   this audit)** + L1 data fee + gas converted at the pool's mid price at that
   block — logged as separate fields, never a single blended net (Gemini's
   guardrail; it retires the $3000/ETH hardcode and the 0.1%/hop heuristic).
4. **M0-schema records:** one JSONL record per candidate + a one-page summary
   (window, blocks covered, opportunities/hour, net distribution, miss-reason
   breakdown, cost model stated explicitly).
5. **A pinned range** — the same 600-vs-6,000 decision as §B1 (600 blocks ≈ 2 min
   live; 6,000 ≈ 20 min). At 5 snapshots/s the free endpoint will rate-limit,
   so a paper run needs either a sampled cadence (e.g. every Nth block) or a
   paid provider — and the choice must be pre-registered, not fitted after.
6. **Simulation only: no money, no wallet, no broadcast, no keys.** The paper
   version's pass criterion is the same as M0's: the arithmetic reconciles and
   the output is honest. Current observed spreads (−4 to −8 bps) sit far below
   the cost floor (two venue fees of 5–30 bps each + 5 bps flash + gas), so a
   paper M0 would most likely report **"no edge at this size" — a passing
   result, not a failure.**

---

## Top 3 blockers (summary)

1. **v0.6 poll math is wrong by 10× and unendorsed.** "600 blocks, ~20 min at 2s"
   is 600 blocks ≈ **2 min** at the live 200 ms block time; 20 min needs 6,000
   blocks, and 5 snapshots/s will rate-limit the free endpoint. Fix the window,
   re-price, re-endorse — M0 cannot run honestly until then.
2. **Nothing is proven end-to-end.** M0 never ran (only an unpinned probe);
   the detection path has fabricating stubs; the $3000/ETH hardcode and 0.1%/hop
   slippage are still in the calculator; FlashSwapV3 never compiled; every High
   in the audit is still open.
3. **The money side is undefined.** M4's "minimal capital" and hard spend cap
   have no numbers anywhere; the V3 70/30 split is undecided and unenforced;
   the DRY_RUN lift has no written conditions. No funds can move until M3 passes
   and the human lead supplies the missing numbers and approvals.

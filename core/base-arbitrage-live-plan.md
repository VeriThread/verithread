# Verithread Base Arbitrage — Live-Execution Rebuild Plan

**Status:** PLAN ONLY. Written 2026-12-01 ~02:57 EST, from Taylor's direction
("definitely want to plan and rebuild everything for live execution").
No spending, no deployment, no keys, no transactions have happened under
this plan, and none are authorized by it. Each stage below is a gate that
must pass **with evidence** before the next stage is even attempted.

**Updated 2026-12-01 ~03:01 EST with Taylor's three decisions:** (1) gas
is gasless via the free Coinbase CDP Paymaster (ERC-4337 sponsored
transactions) — **there is no funded gas wallet**; (2) the 70/30 payout
split is **gone** — 100% to the owner, no split logic in the contract;
(3) the contract is a **complete new fresh minimal contract**, built how
Muse sees it — the Warden's V3 is reference material only, never a base
to patch. Sections changed by this update: §1, §2, §3.2, §4, §5, §6, §7,
§8, Appendix. CDP facts in this plan were verified against Coinbase's own
docs (docs.cdp.coinbase.com — paymaster overview + FAQs, read
2026-12-01); anything not verifiable there is marked as an open
verification item, not stated as fact.

**Inputs verified while writing.** The sibling audit landed during the
write (02:57 EST) and the paper engine ran live (02:58 EST). Their
verified values are folded into §3 and §6 below — this plan does not
contradict them:

- **Aave fee SETTLED on-chain:** `FLASHLOAN_PREMIUM_TOTAL()` = **5 bps =
  0.05%**, read from Aave V3 Pool `0xA238Dd80C259a72e81d7e4664a9801593F98d1c5`
  at block 64,606,936; 100% of the premium goes to the protocol treasury.
  The contracts/comments were right; the TypeScript 0.09% is proven wrong.
  Audit: `core/base-arbitrage-fire-checklist.md` (17,930 bytes).
- **Block time measured twice:** 51 blocks / 10.2 s = 0.200–0.201 s/block.
  Base blocks are ~200 ms (Denim). The v0.6 poll math is confirmed wrong
  by 10× (see §3.1).
- **Paper engine live run (02:58 EST):** ETH spread −2.0 bps, net −$28.01;
  BTC spread 3.82 bps, net −$26.19. Ledger: 2 simulations, 0 wins,
  2 losses, paper P&L −$54.19. **Break-even ≈ 30 bps at $10k size;
  observed spreads are 2–4 bps — no edge right now, and the engine says
  so.** Paper engine: `core/paper_arbitrage.py` + `paper-arbitrage/DESIGN.md`.

**Sources read live for this plan** (read-only, raw GitHub URLs,
`StableExo/TheWarden`, `base-debt/`):
`PLAN.md` (v0.4, 2026-11-27), `M0.md` (spec v0.6), `RPC.md` (v0.2),
`AUDIT.md` (Copilot read-only audit, 2026-11-27). Note: the summary record
said PLAN v0.2 — the repo now holds **v0.4**, and §8 sequencing has since
been **DECIDED 5-0** (math/Quoter parity before latency). This plan follows
v0.4.

---

## 1. Goal and non-goals

**Goal.** Determine, with numbers that survive a skeptical re-check,
whether an autonomous system built on Verithread's infrastructure can find
and execute one profitable flash-loan arbitrage loop on Base — and publish
the number either way. The definition of done, taken from PLAN.md §9: one
pair, one loop, measured in dry-run, then one tiny live execution, with
published honest numbers and a statement of the edge (or its absence) that
a skeptical quant could not dismiss.

**What "live execution" means here.** One pair (WETH/USDC), one loop,
flash-loan funded (no inventory capital), executed through a contract
Verithread controls, submitted **gaslessly through the Coinbase CDP
Paymaster** (ERC-4337 sponsored transactions — no funded gas wallet
exists; if sponsorship is unavailable the executor halts, it never pays
gas from a wallet), with revert-on-loss guards, a hard spend cap, and a
published result — win or lose. A negative result is a pass: "there is no
edge at this size" is a publishable answer, not a failure.

**What it does NOT mean.**
- It is not a promise of profit, of a debt payoff, or of government adoption.
- It is not an autonomous trading operation. Every stage transition needs a
  human decision (see §4, §7); the first live trades need Taylor present
  and an explicit go-ahead per trade.
- It is not MEV, not cross-chain, not leverage, not a treasury (see §8).
- It is not the Warden's system re-skinned. It is a rebuild on Verithread's
  rails (GitHub = source of truth, Supabase = brain/state, this sandbox =
  compute), taking the Base Program's *specification* and *audit findings*
  as the starting point and fixing what the audit found broken.

---

## 2. Architecture

### On-chain piece — the flash-loan contract

One contract, one job: borrow, swap along a fixed path, repay, keep the
remainder — or revert the whole thing. Requirements, taken from the M3
remediation list (PLAN.md §4) and the AUDIT.md contract findings:

- **Borrow source:** Aave on Base (Pool contract). The fee is read from the
  chain (`FLASHLOAN_PREMIUM_TOTAL()`), never from a doc constant — this
  settles the 0.09% vs 0.05% disagreement at runtime.
- **Verified-balance accounting:** the callback measures the borrowed
  balance independently; `path.borrowAmount` must never *initialize* the
  first swap. (AUDIT High against V3: it did exactly that.)
- **Token continuity enforced on-chain:** `path[0].tokenIn` must equal the
  borrowed asset; every `path[i].tokenOut` must equal `path[i+1].tokenIn`;
  the final output must be the borrowed asset. (AUDIT High against both
  V2 and V3: neither checked this.)
- **Revert-on-loss:** if the post-repayment balance is not above the
  borrowed amount plus premium plus a minimum-profit threshold, the
  transaction reverts. A revert bounds the loss to gas (see §5) — the
  borrow itself is never at risk, because the whole transaction is atomic.
- **Payout: 100% to the owner, no split — DECIDED by Taylor 2026-12-01
  03:01 EST.** The contract pays 100% of the remainder to the owner
  address. There is **no split logic in the contract at all** — no tithe,
  no 70/30, no second beneficiary. (The docs' 70/30 figure is retired;
  the V3 contract already paid 100% to the owner, so this decision makes
  contract and docs agree by deleting the split.)
- **Allowances:** no unlimited approvals left on routers/pools. Approve
  exactly the amount needed, per trade.
- **Emergency controls:** a pause/kill function and an emergency ETH
  withdrawal (AUDIT Low against V3: no emergency ETH withdrawal).
- **Contract target — DECIDED by Taylor 2026-12-01 03:01 EST: a complete
  new fresh minimal contract, built how Muse sees it.** Single-purpose
  flash-loan executor, designed from the audit's findings
  (verified-balance accounting, token continuity, revert-on-loss, 100%
  owner payout with no split logic, no unlimited approvals, pause +
  emergency withdrawal). The Warden's V2 and V3 contracts are **reference
  material only** — read for what to fix, never a base to patch. (A
  sibling subagent is building the contract; this plan contains no
  contract code.)

**Venues (WETH/USDC, 2–3 only):** Uniswap V3 and Aerodrome on Base, per
the parity work in M0/PLAN. The fallback (PLAN §8.3): if a venue cannot
reach Quoter parity within the pre-registered tolerance, evaluate it
Quoter-only rather than stalling the milestone. No venue is added until
one loop is proven.

### Off-chain piece — the loop

```
observe  →  simulate  →  decide  →  execute  →  log
```

| Step | Verithread module | State |
|---|---|---|
| **Observe** | `core/spread_monitor.py` — CEX median (Coinbase/Kraken/Binance US/CoinGecko) vs Base DEX via DexScreener, spread in bps, 50 bps flag threshold, per-feed failure isolation | BUILT, live-verified 2026-12-01 (ETH −7.65 / −4.12 bps, BTC −4.75 / +2.84 bps) |
| **Simulate** | `core/paper_arbitrage.py` (in build) — full round-trip simulation: borrow, swap, repay + Aave fee, minus live gas; net in USD and bps; every input shown; ledger of every simulation, wins and losses | BUILDING |
| **Decide** | `core/cognitive_coordinator.py` `decide()` — subsystems vote EXECUTE/REJECT/UNCERTAIN; brain + memory are critical; critical disagreement or a critical REJECT against an EXECUTE lean **defers**. `core/risk_assessment.py` supplies the verdict language (proceed < 0.3, require human review < 0.6, block ≥ 0.6, **hard block on any category at 1.0**). `core/readiness_assessor.py` gates stage transitions (READY needs overall ≥ 0.80 AND every dimension ≥ 0.6) | BUILT |
| **Execute** | **NEW — `core/live_executor.py`, not yet built.** Keyless until Stage 3. At Stage 3 it submits through a smart account via the **CDP Paymaster + Bundler endpoint** (ERC-4337, Base Mainnet) — gas sponsored, no funded gas wallet; if sponsorship is unavailable the executor halts, it never pays gas from a wallet. Must be a *separate module* from the paper engine (the paper engine's `PAPER_ONLY` is structural, not a flag to flip). Every opportunity goes through a governance chokepoint in the GovernedExecution shape: enqueue, policy-check against guardrails, idempotency key `chain/pair/pool/block`, and only then — at Stage 3, with sponsorship active — broadcast. If the policy store is unreachable or no policy applies, the decision is dry-run and never broadcasts. | TO BUILD at Stage 1/2 |
| **Log** | One JSONL record per candidate (M0 record format, see §3), per-stage reports in `core/`, Supabase `run_checkpoints` per run, GitHub save of every report | PARTLY BUILT (M0 record format is specified, not yet implemented) |

**Key design rule carried from M0:** do not instrument the existing Warden
detection path. `scanner.ts` and `pathfinding.ts` are **stubs that fabricate
opportunities**; `ProfitabilityCalculator` hardcodes $3000/ETH and may
double-count costs. The rebuild uses purpose-built, live-data-only modules
and reconciles every simulation against an on-chain Quoter call. A module
that cannot prove its numbers against the chain is quarantined, not trusted.

### Gasless execution — Coinbase CDP Paymaster (DECIDED 2026-12-01 03:01 EST)

Gas is sponsored, not funded. Verified against Coinbase's own docs
(docs.cdp.coinbase.com — paymaster overview + FAQs, read 2026-12-01):

- **What it is:** the CDP Paymaster is a fully-managed ERC-4337 gas
  sponsorship service. A **smart account** (not an EOA — with EIP-7702 an
  EOA can be upgraded to one) sends a UserOperation; the Paymaster +
  Bundler single endpoint checks it against the configured policy and, if
  approved, pays the gas. Supported networks: **Base Mainnet ✅ and Base
  Sepolia ✅** — both stages this plan needs.
- **Policy controls (configured in CDP Portal):** contract allowlists
  (allowlisted contract + function — the fresh executor contract is
  allowlisted, nothing else), per-user limits (dollar amount or number of
  UserOperations), global spend caps, limit cycles that reset daily,
  weekly, or monthly. Analytics and logs monitor sponsored transactions,
  gas usage, and costs.
- **Billing:** sponsored gas is charged at actual gas used × ETH price in
  USD, **plus a 7% markup**, billed monthly in USD through the CDP
  account. "Gasless" means no wallet pays gas at execution time — it does
  **not** mean the gas is free. Gas therefore stays a real cost line in
  the net-profit math (§3.2); it is just not paid from a wallet.
- **Gas credits:** CDP docs (FAQ) say developers can apply for up to
  **$15,000** in gas credits, with additional bonuses through the Base
  Gasless Campaign; a CDP tutorial page says "sponsor up to $15k monthly
  on mainnet (unlimited on testnet)". **Open verification items:** whether
  the $15k is a one-time credit grant or a monthly allowance, and whether
  Taylor's CDP account holds credits. Until verified, this plan budgets as
  if sponsorship is billed at cost + 7% (§6).
- **Paymaster address (verified on-chain 2026-12-01 03:10 EST):** the CDP
  `VerifyingPaymaster` on Base is
  `0x2faeb0760d4230ef2ac21496bb4f0b47d634fd4c` (Basescan: verified contract,
  1,368 txs, ~2 years old). EntryPoint deposit 43.8476 ETH (~$74.5k) is the
  **shared CDP pool, not Taylor's balance**. The address is NOT written in
  the Warden repo (it only holds a `CDP_PAYMASTER_URL` placeholder); it was
  resolved from the S40 deploy transaction's UserOperationEvent. The same
  transaction records the Warden's smart wallet
  `0x378252db72b35dc94b708c7f1fe7f4ae81c8d008` and owner EOA
  `0x9358D67164258370B0C07C37d3BF15A4c97b8Ab3`. **Taylor's ~$10k of free gas
  is his CDP account credit balance, off-chain in the CDP console — no
  "$10k" figure exists in the repo, and it cannot be verified from the
  repo or the chain; confirm it in the CDP console in the morning.**
  Discrepancy flagged: the Warden executor header says FlashSwapV3 is
  `0x00558d`, but the S40 deploy doc records `0x8feB9324f78022D7ae5fAa501240B5533B2859db`
  — the header looks stale; trust the deploy doc, verify on-chain before use.
- **What runs out looks like:** credits exhausted, a policy cap hit, or a
  paymaster rejection. In every case the executor **stops** — it never
  falls back to paying gas from a funded wallet without Taylor's explicit
  say-so (see §5). There is no funded gas wallet to fall back to; that is
  the point of the decision.
- **Open verification item (Stage 1, testnet):** the CDP docs are written
  for user wallets (Smart Wallet / dApp UX). The executor is a backend
  submitting UserOperations from a smart account it controls. That flow is
  plausible under the documented model (allowlisted contract + function,
  ERC-7677 compliant endpoint, any compatible SDK), but it must be proven
  on Base Sepolia at Stage 1 before any mainnet sponsorship is enabled.

---

## 3. The corrected math

### 3.1 Poll windows and block times — VERIFIED BY AUDIT

The docs propose **one snapshot per block over a pinned range (600 blocks,
~20 min "at 2s")** (M0.md v0.6; RPC.md v0.2 §"Poll cadence"). The audit
measured the live block time **twice**: 51 blocks / 10.2 s = 0.200–0.201
s/block. **Base blocks are ~200 ms (Denim).** Recomputed against the live
chain:

| If live block time is | 600 blocks covers | Blocks for a 20-min window |
|---|---|---|
| 2 s (what the docs assume) | ~20 min | 600 |
| **200 ms (measured, Denim)** | **~2 min** | **6,000** |

The v0.6 proposal is therefore **wrong by 10×**: 600 blocks ≈ 2 min, not
~20 min. Detail from the audit: v0.5 (`baa39cf`) stated **no poll
cadence** — the "600 blocks, ~20 min at 2s" pairing was an ambient
proposal that was arithmetically correct under the then-current 2 s
blocks (600 × 2 s = 1,200 s = 20 min). v0.6 is the first version to pin
the proposal, and it restated the pairing unchanged — so the broken math
entered **after** the endorsement. The endorsement covers M0 v0.5 only;
the fixed text needs a fresh endorsement (Muse's seat: recompute
independently).

Second-order consequences, all verified or measured by the audit:
- "One snapshot per block" at 200 ms = 5 snapshots/s = 300/min =
  **18,000/hour**, vs 1,800/hour at 2 s blocks — **10× the RPC calls**.
  RPC.md says to price by "calls-per-snapshot", but pricing 600 blocks
  prices **2 minutes** of data, not 20.
- The public endpoint already rate-limits: it returned HTTP 403 without a
  User-Agent header and truncated a heavy `eth_getBlockByNumber` response
  mid-read during the audit. A 5-polls/s M0 on `mainnet.base.org` will hit
  the limiter; the docs themselves call the public endpoint "not suitable
  for production traffic".
- Chainstack's "127+ blocks behind the tip = archive (2 RU)" meant ~4.2
  min of history at 2 s blocks; at 200 ms it is **~25 seconds** — any
  re-read of history older than half a minute is archive-priced.

**Fix (one of):** restate the window as "600 blocks ≈ 2 min" (and accept
a 2-minute sample — too thin for "opportunities seen per hour" or
persistence), **or** scale to "6,000 blocks ≈ 20 min" (and re-price the
RPC cost + confirm a provider can sustain 5 polls/s, or sample the
cadence, e.g. every Nth block — pre-registered, not fitted after).
Either way, the window is set in *minutes*, then converted to blocks
from the measured block time — never the other way round.

Other pinned rules from M0 (non-negotiable, they are what make the numbers
measurement-grade):
- **Pin each snapshot to one `blockTag`.** Querying venues across a
  multi-hop path without a pinned block drifts across blocks, which looks
  identical to phantom arbitrage.
- **Pre-register before running:** the bps tolerance that defines
  "reconciles" (model vs Quoter gap), and the block range and how it was
  chosen, so the window cannot be cherry-picked after the fact.
- **No `debug_`/`trace_` dependency.** Public Base endpoints do not serve
  those namespaces.

### 3.2 Fee model

All costs are read on-chain at the pinned block, not taken from constants:

| Cost | Source | Value |
|---|---|---|
| Aave flash-loan premium | `FLASHLOAN_PREMIUM_TOTAL()` on the Aave Pool contract, read live | **SETTLED — 0.05% (5 bps).** Audit read it on-chain from Aave V3 Pool `0xA238Dd80C259a72e81d7e4664a9801593F98d1c5` at block 64,606,936; `FLASHLOAN_PREMIUM_TO_PROTOCOL()` = 10000, i.e. **100% of the premium goes to the protocol treasury**. The contracts/comments were right; the TypeScript 0.09% is proven wrong. The paper engine re-reads the fee live every run and independently re-verified 0.05%. |
| Pool fee, per hop | Each pool's fee, read on-chain per pool | Venues verified to exist by the audit (slot0/reserves read, not yet decoded into prices): Uniswap V3 WETH/USDC 0.05% (`0xd0b5...F224`), Uniswap V3 WETH/USDC 0.30% (`0x4c36...4B18`), Aerodrome WETH/USDC (`0xcDAC...5C43`). Fee tier per pool is read on-chain per candidate. |
| Slippage | Exact on-chain Quoter / `eth_call` simulation at the pinned block | Measured per candidate. The 0.1%/hop heuristic is retired. |
| Gas | L2 gas (live `eth_gasPrice` × exact gas units) **plus Base's L1 data fee**, converted to USDC at the pool's mid price at that block | Measured per candidate. Gas stays a real cost line in the net — CDP bills sponsored gas at cost + 7% (see §2, §6); "gasless" means no wallet pays it at execution time, not that it is free. The hardcoded $3000/ETH is retired. |

**Aerodrome note (AUDIT Medium):** the V3 executor converts a uint24
fee/tick directly to int24 — fees may be read as tick spacing. Aerodrome
fee handling must be verified against the chain before Aerodrome is used
in a live path, or Aerodrome stays Quoter-only (PLAN §8.3 fallback).

**Sensitivity to the Aave fee — now closed.** On a $10,000 borrow, the
settled 0.05% = $5.00 (the wrong 0.09% would have been $9.00 — a $4.00
per trade, 4 bps, overstatement). Per the audit, 4 bps is larger than
most net margins on Base WETH/USDC arbs (Gemini's P0 note), so every
estimate built on 0.09% overstated the flash cost by more than the edge
itself. The fee question is settled; do not re-open it without a fresh
on-chain read.

### 3.3 Minimum profitable spread (worked example)

Formula, per candidate (all in USD at the pinned block):

```
net = gross_spread − aave_premium − Σ pool_fees − slippage − gas
```

Worked example — **using the settled 0.05% fee and the documented
thresholds; slippage and gas are measured per candidate by the paper
engine, not assumed:**

- Borrow size: **$10,000** — the paper/test size adopted from the CEX-DEX
  Phase 3/4 spec (0.5% / $10 / $10k). This is **not** an M4 capital
  decision: the audit confirms M4's "minimal capital" and hard spend cap
  have **no dollar amounts anywhere in the docs** — those numbers are
  Taylor's to supply (§7, decision 3).
- Minimum gross spread: **0.5% = 50 bps = $50.00**.
- Aave premium @ settled 0.05%: **$5.00**.
- Pool fees: two hops at 5 bps each = **$10.00** — *assumption to pin*:
  the actual fee tiers of the two pools used must be read on-chain per
  candidate; if the pools are 30 bps tiers, this line is $60.00 and the
  trade is dead at a 50 bps spread.
- Slippage: from the Quoter simulation, measured per candidate (unknown
  until measured — the paper engine measures it).
- Gas: measured live per candidate (Base L2 gas + L1 data fee; typically
  cents, but *measured, never assumed*).

At the settled fee and 5-bps tiers: $50.00 − $5.00 − $10.00 − slippage −
gas ≈ **$35.00 before slippage and gas**. The paper engine's job is to
replace "slippage" and "gas" in that line with measured values and to
record the miss reason whenever the net is not positive:
`no-spread / fees-ate-it / slippage / too-slow / reverted`.

**Measured reality check (paper engine, first live run 2026-12-01 02:58
EST):** break-even is **≈ 30 bps at $10k size**; observed spreads were
ETH −2.0 bps (net −$28.01) and BTC 3.82 bps (net −$26.19) — ledger 2
simulations, 0 wins, 2 losses, paper P&L −$54.19. Observed spreads of
2–4 bps sit far below the ~30 bps cost floor. **There is no edge right
now, and the engine says so.** That is a passing paper result, not a
failure — it is exactly what Stage 0 is for.

**Minimum-profit rule:** a candidate must clear the documented **$10
minimum profit** after all costs, or it is not a trade — it is a miss with
a recorded reason.

### 3.4 M0 record format (one JSONL record per candidate)

`ts, chainId, blockNumber, pair, route, hops, amountIn, grossSpreadPct,
feeCostPct, slippagePctEst, gasCostEstUsd, netProfitPct, netProfitUsd,
wouldRevert, revertReason, decision, reason, missReason` — plus a one-page
summary per window (window start/end, blocks covered, opportunities per
hour, net-positive count, net distribution median/p90/max/negative tail,
miss-reason breakdown, cost model stated explicitly, one sentence on what
the numbers mean). **Pass criterion (M0):** the report exists, its
arithmetic reconciles (sum of components equals net for each record), and
it was produced against live Base pool data, not a fixture. A negative
result passes too; an unreadable or unreconciled one does not. And the
summary must state that a snapshot cannot show capturability (latency,
competition) — it measures what was visible, not what was winnable.

---

## 4. Stage gates

A gate is passed by **evidence**, never by assertion. Each gate names its
evidence files and its decider. **Default if anything is undecided or
unproven: stay at the current stage.**

### Stage 0 — Paper (RUNNING NOW)
- **What:** spread monitor observes; paper engine simulates; nothing
  moves, no key exists anywhere in the loop.
- **Pass criteria:** (a) N = 20 consecutive paper runs with reconciled
  arithmetic (sum of components = net per record); (b) miss taxonomy
  populated with real reasons, not placeholders; (c) audit landed and §3
  updated with the verified Aave fee and pinned block time — **DONE
  2026-12-01 02:57 EST** (fee 0.05% settled on-chain; block time measured
  0.200–0.201 s); (d) paper engine live run complete — **DONE 2026-12-01
  02:58 EST** (2 simulations, 0 wins, paper P&L −$54.19; break-even
  ≈ 30 bps vs observed 2–4 bps spreads — no edge right now); (e) readiness
  assessor run fresh, overall ≥ 0.80 with no dimension < 0.6.
  Items (a) and (b) are still open: the 20-run streak has not been built
  yet. Stage 0 is **in progress, not passed**.
- **Evidence:** `core/spread-monitor/reports/*.json/.md`,
  `core/paper-arbitrage/reports/*.json/.md`,
  `core/paper-arbitrage/ledger.jsonl`, `core/readiness/history.json`.
- **Decider:** coordinator vote (EXECUTE, confidence recorded) + Muse
  recomputing one paper run's arithmetic independently. Taylor is informed,
  no approval needed to *stay* in paper.

### Stage 1 — Testnet (Base Sepolia)
- **What:** the **fresh minimal contract is written from scratch**, compiles,
  deploys to Base Sepolia, and executes end-to-end with faucet funds. The live executor module is built here,
  keyless first (dry-run via `eth_call`/fork), then with a Sepolia-only
  key held for the test. The CDP Paymaster is configured on **Base
  Sepolia** (supported per Coinbase docs) so the testnet flow proves the
  sponsored-transaction path too.
- **Pass criteria:** (a) the fresh contract compiles cleanly — the rebuild
  names and fixes the actual toolchain blocker (FlashSwapV3 never compiled:
  Hardhat/Forge/Node were blocked in the Warden);
  (b) every AUDIT High becomes a **failing Foundry test before its fix**,
  then passes (M3 rule); (c) N = 10 successful end-to-end testnet
  executions **including at least 1 deliberately unprofitable case that
  reverts cleanly** (proves the revert-on-loss guard works); (d) DRY_RUN
  guarantee, spend cap, and kill switch verified **with citations** (not
  "it should work"); (e) payout is **100% to the owner with no split logic
  — DECIDED 2026-12-01 03:01 EST**, enforced on-chain; (f) contract target
  decided — **DECIDED 2026-12-01 03:01 EST: complete new fresh minimal
  contract; V3 is reference material only**; (g) **design-review gate: the
  fresh contract's design is reviewed against the audit's findings (every
  AUDIT High + the §2 requirements) before any testnet deploy** — the
  review is written down with a pass/fail per finding, not assumed; (h)
  at least one sponsored testnet UserOperation succeeds through the CDP
  Paymaster on Base Sepolia, proving the gasless path.
- **Evidence:** Foundry test output (all Highs covered), Sepolia
  deployment tx hash + contract address, 10 execution tx hashes with
  receipts, the revert-case tx hash, a written DRY_RUN/kill-switch
  verification note with citations, the written design-review note,
  the sponsored testnet UserOperation hash, `core/live_executor.py` in the repo.
- **Decider:** Taylor (human lead) + coordinator vote. Taylor must
  explicitly approve moving to Stage 2.

### Stage 2 — Mainnet dry-run
- **What:** live observation and simulated execution against live mainnet
  prices. **No funds, no key on the box, and no mainnet paymaster
  sponsorship enabled** — "cannot broadcast" must mean no key exists, not
  that a flag is set (M2 principle). The CDP mainnet policy stays off
  until Stage 3. This is the M0/M2
  harness running against mainnet with the full cost model.
- **Pass criteria:** (a) a full M0 window run (pinned block range,
  pre-registered tolerance) with reconciled records; (b) offline simulation
  matches `eth_call`/Quoter within the pre-registered bps tolerance
  (M1 parity); (c) simulated net clears the pre-registered threshold in
  the summary — the threshold itself is set *before* the run, and the
  result is published either way; (d) latency data collected in parallel
  (M1b p50/p95 round-trip to the sequencer) with a relocation decision
  recorded (hold until parity passes); (e) RPC provider for live chosen
  (public `mainnet.base.org` is rate-limited and "not suitable for
  production traffic" — a paid provider is priced from primary pages
  before any buy, per RPC.md).
- **Evidence:** `base-debt`-style artifacts in Verithread's repo:
  `opportunities-<window>.jsonl` + one-page summary, parity report
  (model-vs-Quoter gap in bps), latency measurements, Muse's independent
  recomputation of the summary from the JSONL (Muse's seat: the numbers —
  the author is never the only checker).
- **Decider:** Muse (numbers) + coordinator vote; Taylor approves moving
  to Stage 3. A negative result (no edge at this size) passes Stage 2 and
  **stops the program here** — it does not trigger a search for a bigger
  size or a different pair.

### Stage 3 — Mainnet live
- **What:** one pair, minimal capital, one trade at a time, Taylor present
  (online, watching), revert-on-loss guards, hard spend cap, **gas
  sponsored through the CDP Paymaster (Base Mainnet)** with the paymaster
  policy limits set before the trade, published
  result. **Conditional on Stage 1 and Stage 2 both passing.**
- **Pass criteria:** (a) one executed trade and its real number, published
  win or lose; (b) actual net matches the simulated net within the
  pre-registered tolerance, or the gap is explained in the report;
  (c) no circuit breaker tripped during the trade (see §5).
- **Evidence:** mainnet tx hash, actual P&L with all cost lines, published
  report. One trade proves the mechanics, not the edge — a second trade
  needs a fresh go-ahead.
- **Decider:** **Taylor only, explicit go-ahead per trade at first.**
  Stage 3 is not a standing authorization to trade; it is a per-trade
  authorization that Taylor can withdraw at any time (see kill switch, §5).

**Stage-transition rule (Verithread safety, applied on top of the Base
Program):** before any transition, run `readiness_assessor.py` fresh and
record a `cognitive_coordinator.decide()` vote on the transition itself.
A critical disagreement defers. A risk assessment with any category at 1.0
blocks outright. The transition is logged in `core/coordination/history.json`
and the readiness history.

---

## 5. Risk controls for live

**Loss bound (the key fact).** A flash-loan arbitrage transaction is
atomic: if the trade would lose money, it reverts, and the only loss is
the gas spent attempting it. The borrow is never at risk. Every control
below is built on that fact — and on the fact that the *attempts* can still
bleed gas if the loop runs uncontrolled.

| Control | Rule | Default if unset |
|---|---|---|
| **Position sizing** | Borrow size $10,000 per trade (documented threshold). No scaling until Stage 3 has N = 5 published trades with actual net inside tolerance. | $0 — no trade. |
| **Per-trade loss cap** | Max loss per attempt = gas for one reverted transaction. The revert-on-loss guard enforces this on-chain; the executor also refuses to submit a trade whose *simulated* net is below the $10 minimum profit. With CDP sponsorship the reverted gas is billed to the CDP account (cost + 7%) rather than paid from a wallet — the bound is the same (one attempt's gas), the payer is CDP, and the paymaster policy cap bounds the total. | No submission. |
| **Daily loss cap** | Set by Taylor before Stage 3 (in USD of sponsored gas + fees) and mirrored as a CDP paymaster global spend cap. When hit, the executor halts for the day and logs the halt. | **$0 — no trading.** |
| **Circuit breakers (automatic halt to dry-run)** | (a) 3 consecutive reverts; (b) gas price above the pre-set cap; (c) CEX/DEX feed disagreement (a feed fails or diverges beyond tolerance — per-feed failure isolation from the spread monitor); (d) model-vs-Quoter gap above the pre-registered tolerance; (e) guardrail policy missing or unreachable (fail-safe: dry-run, never broadcast); (f) any risk category at 1.0. A halt is logged with its cause and requires a fresh coordinator vote + Taylor's word to resume. | Halt. |
| **Slippage limits** | Maximum slippage per trade, pre-registered before Stage 2; a candidate whose Quoter-simulated slippage exceeds it is a miss (`slippage`), not a trade. | No trade. |
| **Gas caps** | Maximum gas price and maximum gas units per trade, pre-registered; a candidate above either is a miss (`too-slow` / cost). L1 data fee is included in the gas line, never forgotten. The paymaster policy enforces the same caps on the sponsorship side. **If sponsorship runs out (credits exhausted, policy cap hit, paymaster rejection), the executor stops — it never falls back to paying gas from a funded wallet without Taylor's explicit say-so.** | No trade. |
| **Kill switch** | Two levels. **Soft:** Taylor (or Muse, on a breaker trip) stops the runner — the policy check runs before every trade, so the halt takes effect on the *next* decision cycle. **Hard:** the contract's pause function + revoking router/pool allowances — stops even a compromised runner from executing. Honest limit: **there is no mid-flight cancel for a transaction already submitted** (atomic, seconds). The kill switch prevents the next trade, it does not unwind the current one. | Stopped. |

**Key custody.** No key exists on any box before Stage 3. At Stage 3, the
key is held by Taylor (human lead — decisions and keys, PLAN §5); the
executor receives only what it needs to submit, and keys stay out of the
repo, out of chat, and out of every log. The Secure Vault is the only
approved store if a key must be held for the runner at all — and that
decision is Taylor's, listed in §7. **The CDP API key / paymaster URL is a
credential like any other:** held by Taylor, never in the repo, chat, or
logs; the Secure Vault is the only approved store if the runner must hold
it — and that decision is Taylor's (§7, decision 7).

---

## 6. Capital and cost budget

**What mainnet needs (borrow size, gas, total at-risk).** Figures below use
the docs' numbers where stated; everything else is marked **unknown** with
how to find it. Nothing here is invented.

| Item | Amount | Source / how to find it |
|---|---|---|
| Borrow per trade (paper/test size) | **$10,000** (WETH/USDC) | Adopted from the CEX-DEX Phase 3/4 spec thresholds (0.5% / $10 / $10k). No inventory capital needed — the flash loan *is* the borrow. **Not an M4 capital decision:** the audit confirms M4's "minimal capital" and hard spend cap have no dollar amounts anywhere in the docs. |
| Aave premium per trade | **$5.00 @ settled 0.05%** (per $10,000 borrowed; $50 per $100,000) | **SETTLED on-chain** by the audit: `FLASHLOAN_PREMIUM_TOTAL()` = 5 bps at block 64,606,936; 100% to protocol treasury. |
| Pool fees per trade | Two hops, tier-dependent | Read per pool on-chain per candidate. *Unknown until pinned.* |
| Gas per trade | **Unknown in USD; ~300K gas units (secondary source, S64 research)** | Measured on testnet (Stage 1) and in mainnet dry-run (Stage 2): exact gas units × live gas price + L1 data fee, converted at the pool mid. Base min base fee 0.005 gwei; max 25,000,000 gas/tx (audit). Do not budget from an assumption. |
| Gas — CDP sponsorship (Stage 3) | **$0 out-of-pocket while sponsored** | Coinbase CDP Paymaster sponsors gas for smart-account transactions on Base Mainnet and Base Sepolia (verified in CDP docs 2026-12-01). Sponsored gas is billed to the CDP account at actual gas used × ETH price in USD, **plus a 7% markup**, monthly invoicing. **No funded gas wallet exists** — sponsorship replaces gas-wallet funding entirely. |
| CDP gas credits | **Up to $15,000 — apply; exact terms open** | CDP docs (FAQ): developers can apply for up to $15,000 in gas credits, with additional bonuses via the Base Gasless Campaign. A CDP tutorial page says "sponsor up to $15k monthly on mainnet (unlimited on testnet)". **Open verification item:** whether the $15k is a one-time credit grant or a monthly allowance, and whether Taylor's CDP account holds credits. Until verified, budget as if sponsorship is billed at cost + 7%. |
| CDP account / project + paymaster policy | **Setup item, $0 to configure** | Taylor creates (or confirms) the CDP account/project; paymaster policy configured in CDP Portal: allowlisted contract (the fresh executor) + function, per-user limits, global spend cap, limit cycles (daily/weekly/monthly). Testnet (Base Sepolia) policy first at Stage 1; mainnet policy enabled only at Stage 3 with Taylor's go-ahead. |
| Total at-risk per trade | Gas for one attempt (revert case) | Atomic revert bounds it. If the trade succeeds, the at-risk amount is the *profit at stake*, not the borrow. |
| Total at-risk per day | Daily loss cap (Taylor sets, §5) | Default $0 until set. |
| RPC cost | Public `mainnet.base.org`: $0, rate-limited, not for production traffic | **Rate-limiting verified by the audit:** HTTP 403 without a User-Agent header; a heavy `eth_getBlockByNumber` response truncated mid-read. A 5-polls/s M0 will hit the limiter. Paid provider (Alchemy / QuickNode / Chainstack) priced from **primary pricing pages** before any buy (RPC.md: the CU/credit figures in the docs are secondary-verified only). Chainstack: Full = 1 RU, Archive = 2 RU; <127 blocks behind tip is full — at 200 ms blocks that is only ~25 seconds of history before reads go archive-priced. Budget is set at Stage 2, not before. |
| Tooling / infra | $0 (stdlib Python, public RPCs, GitHub + Supabase already live) | No servers, no new subscriptions for Stages 0–2. |
| Revenue projections | **None.** Every revenue figure in the Warden record is a projection ($10k–$25k/mo, $500k+/mo), never a measured result. This plan projects **no revenue**. The only number it promises is the measured net, published either way. | — |

**The honest budget sentence:** the only money this plan needs before
Stage 3 is $0 (paper + testnet faucet funds + public RPCs). Stage 3 needs
CDP sponsorship active (credits, or billed at cost + 7% — see the open
verification item on credit terms), plus a paid RPC if the public endpoint
cannot carry the load. **There is no gas wallet to fund.** No other spend is
authorized by this plan.

---

## 7. Decisions owed by Taylor (the human lead)

PLAN §5: Taylor is the human lead — **decisions and the keys**. Each item
below names what it unblocks. **Default if he does not decide: stay at the
current stage.** Silence is never a yes.

| # | Decision | Unblocks | Default if undecided |
|---|---|---|---|
| 1 | **Contract target — DECIDED 2026-12-01 03:01 EST: complete new fresh minimal contract, built how Muse sees it.** V3 is reference material only, never a base to patch. | Stage 1 build (what gets compiled and tested) | — (decided; no longer blocks) |
| 2 | **Payout split — DECIDED 2026-12-01 03:01 EST: split GONE, 100% to the owner, no split logic in the contract.** Single beneficiary. | Stage 1 pass criterion: contract pays 100% to the owner, no split logic. Nothing further owed on payout. | — (decided) |
| 3 | **Capital — STILL OPEN, still blocks any funded stage:** borrow size confirmation ($10,000 documented — confirm or change), daily loss cap, per-trade caps. Gas funding is no longer part of this decision — gas is CDP-sponsored (see §6); the CDP setup is decision 10. | Stage 3 only | Stay at Stage 2 (mainnet dry-run, no funds). |
| 4 | **Governance chokepoint:** Supabase-backed (execution queue + ledger + guardrail policies, GovernedExecution shape) or local-file fallback | Stage 1 executor design; M0 need from the human lead | Local-file fallback is the M0 default, but the chokepoint decision must be made before Stage 2. Until then, Stage 0 only. |
| 5 | **RPC provider for live:** public endpoint is fine for M0; a paid provider (which one, what tier) for Stages 2–3 | Stage 2 (mainnet dry-run at production cadence) | Stay on the public endpoint at M0 cadence; do not scale polling. |
| 6 | **Venue list:** confirm the 2–3 venues for WETH/USDC (Uniswap V3 + Aerodrome per the docs — confirm, or name others) | Stage 0 paper runs (which pairs the paper engine simulates) and M1 parity | Paper runs continue on the spread monitor's existing pairs only; no new venue is added. |
| 7 | **Key custody (Stage 3):** who holds the submission key, and whether the runner ever holds one (Secure Vault vs Taylor-only) — **and the CDP API key / paymaster URL**, held the same way | Stage 3 | No key exists anywhere; Stage 3 cannot start. |
| 8 | **Stage transitions and first live trades:** explicit go-ahead for Stage 1 → 2, Stage 2 → 3, and per-trade go-ahead for the first live trades | Each transition | Stay at the current stage. |
| 9 | **Sequencing — already decided, not owed:** math/Quoter parity before latency (5-0). Latency data is collected in parallel (M1b) but the relocation decision waits for parity. Recorded here so nobody re-opens it without a new vote. | — | — |
| 10 | **CDP setup:** CDP account/project confirmed (or created), gas-credit application status, paymaster policy (allowlisted contract + function, per-user and global spend caps, limit cycles), and who holds the CDP API key | Stage 1 testnet sponsored flow; Stage 3 mainnet sponsorship | No sponsorship — the executor halts rather than paying gas from a wallet. |

---

## 8. What is deliberately NOT in this plan

| Excluded | Why |
|---|---|
| **MEV bundles / relays** | PLAN §7 non-goal. The loop is a plain arbitrage; bundles add private-order-flow complexity, new counterparties, and new failure modes before one loop is proven. |
| **Cross-chain arbitrage** | Out of scope (PLAN §7). One chain, one pair, one loop. |
| **Leverage** | The flash loan *is* the leverage, and it is atomic and fully repaid in the same transaction. No additional leverage, no margin, no borrowed inventory held across blocks. |
| **Multi-pair / multi-loop** | No added breadth until one loop is proven (PLAN §7). The spread monitor already watches ETH and BTC; the live loop is WETH/USDC only. |
| **Latency optimization / colocation** | Sequencing decided: parity before latency. The sequencer region is **unverified** (RPC.md) — no colocation spend until M1b measures p50/p95 and a relocation decision is made on real numbers. |
| **Treasury automation / debt-repayment routing** | PLAN §7 non-goal. What happens to a profit after it exists is a separate decision, after a profit exists. |
| **AEV, Ethereum mainnet, other Warden systems** | Out of scope (PLAN §7). This is Base only. |
| **Patching FlashSwapV2** | Neither V2 nor V3 is patched — both are reference material only for the fresh minimal contract (decided 2026-12-01). V2 is archived, not patched. |
| **Funded gas wallet** | Gas is sponsored through the CDP Paymaster. No gas wallet is funded, and the executor never falls back to paying gas from a wallet without Taylor's explicit say-so — if sponsorship runs out, it stops. |
| **Revenue projections** | Every projected figure in the record ($10k–$25k/mo, $500k+/mo) is unverified. This plan forecasts no revenue and treats any projection as a claim to be measured, not a target to chase. |
| **Autonomous live trading** | The system proposes; the coordinator and Taylor dispose. Stage 3 is per-trade authorization, not a standing mandate. Nothing in this plan authorizes the loop to trade while Taylor is asleep. |

---

## Appendix — traceability

- Base Program spec: `StableExo/TheWarden` `base-debt/PLAN.md` v0.4,
  `M0.md` v0.6, `RPC.md` v0.2, `AUDIT.md` (2026-11-27). Read live
  2026-12-01 ~02:57 EST.
- Verithread modules: `core/spread_monitor.py` (observe),
  `core/paper_arbitrage.py` (simulate — in build),
  `core/cognitive_coordinator.py` (decide),
  `core/risk_assessment.py` (verdicts; hard block at any category 1.0),
  `core/readiness_assessor.py` (READY ≥ 0.80 overall, every dimension ≥ 0.6),
  `core/live_executor.py` (execute — **to build at Stage 1/2**).
- Pending inputs — **all landed during the write and folded in above:**
  the audit's on-chain Aave fee (0.05% settled) and measured block time
  (~200 ms) (`core/base-arbitrage-fire-checklist.md`, saved to GitHub
  2026-12-01 02:59 EST, commit f172117); the paper engine's first live
  run and design note (`core/paper_arbitrage.py`,
  `core/paper-arbitrage/DESIGN.md`, reports + `ledger.jsonl`).
- Update 2026-12-01 ~03:01 EST (Taylor's three decisions): gasless via the
  free Coinbase CDP Paymaster (ERC-4337, Base Mainnet + Base Sepolia
  supported; billed at cost + 7% monthly unless covered by gas credits —
  verified in CDP docs, docs.cdp.coinbase.com, paymaster overview + FAQs,
  read 2026-12-01); payout 100% to the owner, split gone; fresh minimal
  contract decided, V3 reference only. Open CDP verification items: exact
  $15k credit terms (one-time vs monthly) and whether Taylor's CDP account
  holds credits; the backend-executor smart-account flow (CDP docs are
  user-wallet focused) — to be proven at Stage 1 on Base Sepolia before
  any mainnet sponsorship.
- Standing context: no First Blood / profitable execution has ever been
  claimed anywhere in the Warden record; DRY_RUN + REQUIRE_APPROVAL_FOR_LIVE
  guardrails are live in the Warden brain; the Warden's FlashSwapV3 was
  never compiled; M0 never ran (the only M0-related output in the repo is
  an unpinned probe, `base-debt/artifacts/first-live-read-2026-11-27.md`).
  GOVERNANCE.md records Taylor's 100% endorsement of the plans
  (2026-11-27) with the explicit note that it does **not** change the
  operating gates. This plan does not override any Warden guardrail — it
  builds a separate system with its own gates.

# live_executor.py — Verithread Base arbitrage live executor

A **separate module from the paper engine** (`paper_arbitrage.py`). The paper
engine observes and simulates only; this module is the live side: it
evaluates a candidate, runs it through the governance chokepoint, dry-runs
it on-chain via `eth_call`, and — only with an explicit per-trade Stage 3
authorization — builds, sponsors, and submits a UserOperation through the
Coinbase CDP Paymaster / Bundler (ERC-4337).

Python, stdlib only, no new dependencies. No wallet, no key, no signing in
this file. It never signs and holds no key; the signature is supplied by
the operator (Taylor, via the CDP smart account) as a separate step.

## Status

**Dry-run verified 2026-12-02 (UTC).** Keyless-first: `status` and `dry-run`
work with no key present. The contract is **NOT deployed** (no Sepolia or
mainnet deployment has happened), so the on-chain `eth_call` simulation is
unavailable and the dry-run is cost-model-only until the Stage 1 deploy.
Nothing has been broadcast, signed, or spent.

A Keccak-256 bug was found and fixed during verification (see "Verification
note" below): one wrong round constant (`_RC[9]`) made every function
selector wrong. The module now passes the empty-string test vector and
reproduces the known `FLASHLOAN_PREMIUM_TOTAL()` selector `0x074b2e43`.

## The cost model (two DEX legs — not the paper engine's model)

The contract (`VerithreadArb.sol`) borrows one asset from Aave, swaps it
through exactly two Uniswap V3 legs (asset -> intermediate -> asset), repays
the loan plus premium, and sends 100% of the profit to the owner. So the
executor's cost model is a **two-DEX-leg** model, matching the contract:

```
net = gross_spread
    - aave_premium            (read live from the pool; fallback: conservative 9 bps, flagged)
    - leg1_fee                (default 5 bps, flagged assumption)
    - leg2_fee                (default 5 bps, flagged assumption)
    - slippage                (default 10 bps, flagged assumption)
    - gas_l2 + gas_l1_fee     (gas price read live; L1 fee via the L1 GasPriceOracle)
    - cdp_markup_on_gas       (7% of gas, CDP sponsored-gas billing)
```

There is **no CEX leg** here — the paper engine's CEX taker fee (10 bps)
does not apply. That is the reconciliation with the verdict card: the
verdict's ~12 bps break-even counts one DEX fee and omits slippage and the
CDP markup, so it understates cost by ~5 bps and more. The executor's
break-even at $10,000 is **~25 bps** (Aave 5 + leg1 5 + leg2 5 +
slippage 10 + gas ~0.02). At a 40 bps spread the net is ~$15; at 10 bps
the net is ~-$15 (a miss, `fees-ate-it`).

Minimum-profit rule (live plan §3.3): a candidate must clear **$10 net**
after all costs, or it is a revert, not a trade. Configurable via
`--min-profit`. The executor's threshold and the contract's on-chain
`minProfit` must agree before any deploy (open question — see below).

## Dry-run interface

```bash
# Status — dry-run only, no key, no chain calls that spend anything.
python3 core/live_executor.py status

# Keyless dry-run of one candidate (spread in bps, $10k default size).
python3 core/live_executor.py dry-run --spread-bps 40 --chain base --eth-price 3500

# Same, with an explicit contract address (once deployed) so the on-chain
# eth_call simulation can run the contract's own revert-on-loss checks.
python3 core/live_executor.py dry-run --spread-bps 40 --chain base-sepolia \
    --contract 0x<VerithreadArb Sepolia address> --eth-price 3500

# Build an UNSIGNED UserOperation + the hash to sign (no signature, no submission).
python3 core/live_executor.py build-op --spread-bps 40 --chain base-sepolia \
    --contract 0x<VerithreadArb Sepolia address> --eth-price 3500
```

Common flags: `--size USD` (default 10000), `--min-profit USD` (default 10),
`--rpc URL`, `--asset ADDR`, `--token-mid ADDR`, `--fee-leg1-bps N`,
`--fee-leg2-bps N`, `--slippage-bps N`, `--eth-price USD`, `--out-dir DIR`.

Every dry-run writes one M0-shaped JSON record per candidate/decision to
`~/workspace/verithread-core/live-executor/reports/` and appends it to the
ledger (`.../live-executor/ledger.jsonl`), plus a per-run summary. The
record carries the full cost breakdown (never a single blended net), the
decision, the reason, the miss reason, the idempotency key, and the
sponsorship state.

## Governance chokepoint (live plan §2, fire checklist)

Every opportunity goes:

```
enqueue -> policy-check -> idempotency key -> cost gate
        -> on-chain dry-run gate -> Stage 3 authorization -> broadcast
```

- **Enqueue:** idempotency key `chain/pair/pool/block` (append-only JSONL
  queue; local-file fallback — the Supabase-backed execution queue is the
  Stage 2 decision, live plan §7 decision 4). The same opportunity seen
  twice in the same block is the same trade.
- **Policy-check:** against the guardrail policy
  (`~/workspace/verithread-core/live-executor/policy.json`). Checks, in
  order: policy store reachable, kill switch not set, DRY_RUN master switch
  off, size within max, simulated net clears min profit, gas price within
  cap, slippage within limit, consecutive-revert breaker (< 3), and
  per-trade approval present when `REQUIRE_APPROVAL_FOR_LIVE` (the approved
  idempotency key must be listed in the policy's
  `approved_idempotency_keys`), and daily loss cap not reached (today's
  accumulated realized loss below `daily_loss_cap_usd`).
- **Fail-closed:** if the policy store is missing or unreadable, or no
  policy applies, the decision is **dry-run and never broadcasts**.
- **Revert-on-loss, twice:** off-chain, the executor only submits when the
  simulated net clears the minimum profit after ALL costs; on-chain, the
  contract's `_settle` reverts if the balance does not clear
  residual + amount owed + minProfit.

## Daily loss cap (Stage 1 gate (d))

The policy key `daily_loss_cap_usd` is now **enforced**, not just
configured. It was the one gap in the Stage 1 (d) verification
(`dryrun-cap-killswitch-2026-12-01.md` §2): the field existed, but
nothing checked it.

- **Accumulator:** `~/workspace/verithread-core/live-executor/daily_loss.jsonl`
  (JSONL, same shape as the ledger), keyed by UTC date. One line per
  realized outcome: `date`, `ts`, `idempotency_key`, `net_usd`
  (negative when the trade lost money), `source`. A reverted trade
  records its realized loss as the gas burned; a settled trade records
  its actual profit/loss.
- **How it gets fed:** the executor cannot know a trade's realized net
  at submit time (it is only known from the bundler receipt, after the
  fact), so `record_realized_outcome(net_usd, idempotency_key)` is
  called by the operator / settlement step after a broadcast trade
  settles — never by `broadcast()` itself. Each entry carries the
  idempotency key so it can be joined back to the ledger's broadcast
  record. The ledger's `netProfitUsd` is a *simulated* net and is never
  used as a realized loss.
- **The check** (`policy_check`, check 10, after the per-trade
  approval check): today's accumulated realized loss must be below
  `daily_loss_cap_usd`, or the trade is refused (dry-run, miss reason
  `policy`). At or above the cap blocks; below it allows. The default
  cap is **$0, which means no trading until the operator sets a
  positive cap** — any policy that lifts `dry_run` must also set a
  positive `daily_loss_cap_usd`, or every trade is refused.
- **Fail-closed:** a missing accumulator file means nothing was lost
  yet ($0, allowed). An unreadable or corrupt accumulator (bad JSON,
  wrong shape, missing date, non-numeric net) blocks every trade
  (dry-run, fail-safe). A missing or non-numeric cap is treated as $0.
- **Visibility:** `status` prints `realized loss today` next to the cap
  (or `UNREADABLE` with the reason, when the accumulator cannot be read).

This closes Stage 1 gate (d) item 1 (the Stage 3 prerequisite). The
`status` and `dry-run` commands are unchanged; the per-trade spend cap,
the DRY_RUN guarantee, the kill switch, and the broadcast gating are
unchanged.

## Stage flag — broadcast is not a toggle

Default is **dry-run only**. There is no config flag, env var, or CLI
switch that enables broadcast. The only path is a `Stage3Authorization`:
an explicit, per-trade, time-limited object naming the chain, the contract,
the idempotency key, the approver, and an expiry, validated by
`validate_for()` (chain, contract, idempotency key, freshness). An expired
or mismatched authorization is refused. `broadcast()` re-runs the full
chokepoint and confirms paymaster sponsorship before submitting; if
sponsorship is unavailable or the paymaster rejects it, it raises
`SponsorshipUnavailable` and **halts — it never falls back to paying gas
from a funded wallet**. There is no funded gas wallet.

```
python3 core/live_executor.py broadcast --authorization FILE --signed-op FILE
```

## CDP Paymaster + Bundler (ERC-4337 v0.7)

- `build_user_operation` — builds an UNSIGNED UserOperation (nonce read
  from the EntryPoint via `getNonce`; gas limits/fees from the live gas
  price). No signing happens here.
- `sponsor_user_operation` — `pm_sponsorUserOperation`; on ANY failure
  raises `SponsorshipUnavailable` and halts.
- `submit_user_operation` — `eth_sendUserOperation`; refuses an unsigned op.
- The module never signs and holds no key. The CDP paymaster URL / bundler
  URL and the smart-account address are credentials supplied by the
  operator at Stage 3 — never in the repo, chat, or logs.

Base mainnet paymaster (shared CDP paymaster contract):
`0x2faeb0760d4230ef2ac21496bb4f0b47d634fd4c`. The per-project paymaster
policy is configured in the CDP Portal.

## What Stage 1 still needs (live plan §4)

1. **Sepolia deploy of the fresh contract** (`VerithreadArb.sol`) — Taylor's
   explicit go-ahead required. The contract is NOT deployed anywhere yet.
2. **CDP Sepolia paymaster config** — Sepolia paymaster + bundler endpoints
   confirmed, and the paymaster policy configured in the CDP Portal
   (allowlisted contract + function, per-user limits, global spend cap).
   At least one sponsored testnet UserOperation must succeed through the
   CDP Paymaster on Base Sepolia.
3. **The 10 testnet executions** — N=10 successful end-to-end testnet
   executions, INCLUDING at least 1 deliberately unprofitable case that
   reverts cleanly. Evidence: Sepolia deployment tx hash + contract
   address, 10 execution tx hashes with receipts, the revert-case tx hash.
4. **Foundry gate** — every AUDIT High becomes a failing Foundry test
   before its fix, then passes; DRY_RUN guarantee, spend cap, and kill
   switch verified with citations; written design-review note.
5. **Stage 1 -> 2 transition** — Taylor + coordinator vote; Taylor must
   explicitly approve moving to Stage 2.

## Open questions

- **Lower bps / min-profit threshold (Taylor, 2026-12-01):** Taylor directed
  lowering the bps threshold so any profitable arbitrage executes. The
  exact lower threshold value is his call — and it must be set explicitly
  in BOTH the executor (`--min-profit` / policy `min_profit_usd`) AND the
  contract's on-chain `minProfit` before deploy, or the contract will
  revert trades the executor approved. The cost model says the floor is
  the ~25 bps break-even at $10k; a threshold below that can never clear
  the minimum-profit rule.
- **Sepolia addresses UNCONFIRMED** — Aave Pool, Uniswap V3 SwapRouter,
  CDP Paymaster, WETH, USDC on Base Sepolia are all `None` in the code.
  The executor refuses a Sepolia dry-run against mainnet addresses
  (fail-closed). Verify from the Aave address book / CDP docs before
  Stage 1.
- **CDP sponsorship call shape** — the exact `pm_sponsorUserOperation`
  request/response and the UserOperation v0.7 field shape must be
  confirmed against CDP docs at Stage 1.
- **Per-leg `amountOutMinimum`** — must be set from the Quoter simulation
  at Stage 2 (the contract enforces them as slippage guards; the executor
  currently takes them as inputs).
- **Governance store** — Supabase-backed execution queue + guardrail
  policies vs local-file fallback (live plan §7 decision 4). Local file
  is the M0 default; the decision is owed before Stage 2.
- **M4 capital** — borrow size, daily loss cap, per-trade caps: still open
  (live plan §7 decision 3). No funded stage until Taylor writes the
  numbers down. Default is $0 — no trade.

## Verification note (2026-12-02 UTC)

- `python3 -m py_compile live_executor.py` — passes.
- `python3 live_executor.py status` — prints the dry-run status; contract
  NOT DEPLOYED; Sepolia paymaster UNCONFIRMED.
- Keccak-256: `keccak256(b"")` =
  `c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470`;
  `FLASHLOAN_PREMIUM_TOTAL()` selector `0x074b2e43`; `executeArb`
  selector `0x123710d7`. **Bug found and fixed:** `_RC[9]` was
  `0x0000000080000088` (a transcription error); the Keccak spec value is
  `0x0000000000000088`. With the wrong constant the module failed its
  import self-check and every selector was wrong.
- Keyless dry-run (`--spread-bps 40 --chain base --eth-price 3500`):
  gross $40.00, costs $25.02 (Aave $5.00 + leg1 $5.00 + leg2 $5.00 +
  slippage $10.00 + gas $0.02 incl. L1 $0.0005 + CDP 7% $0.0013),
  net $14.98 (14.98 bps), break-even 25.02 bps — clears the $10 minimum
  profit; on-chain dry-run unavailable (no contract address — expected
  before the Stage 1 deploy); decision dry-run, "policy store missing —
  fail-safe dry-run". Record written to
  `~/workspace/verithread-core/live-executor/reports/live-20261202T030720Z.json`
  and appended to the ledger.
- Cost-model checks: 10 bps spread -> net -$15.01, not profitable
  (`fees-ate-it`); 40 bps -> net $14.99, profitable; break-even 25.01 bps.
- Governance checks (direct, with a simulated deployed contract):
  all gates passed + no authorization -> `dry-run (would-execute)`; all
  gates passed + valid per-trade Stage 3 authorization -> `authorized`;
  expired authorization -> refused; no policy -> fail-closed dry-run;
  `broadcast()` with no authorization -> `NotAuthorized` (refused).
- No deployment, no keys, no spending, no broadcasting, no signing in
  this build. The paper engine and the contract were not modified.

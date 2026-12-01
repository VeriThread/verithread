# VerithreadArb — fresh minimal flash-loan arbitrage contract for Base

**STATUS: NOT DEPLOYED. No testnet or mainnet transaction has ever touched
this contract. Testnet deploy is a Stage 1 gate requiring Taylor's explicit
go-ahead.**

A complete new contract, designed from scratch by Verithread — NOT a patch
of FlashSwapV2, FlashSwapV3, or any Warden contract. One job: borrow one
asset from the Aave V3 Pool on Base, swap it through exactly two legs
(asset → intermediate → asset) on Uniswap V3, repay the loan plus premium,
and send 100% of any profit to a single owner. If the trade would not clear
the minimum-profit threshold after repaying, the whole transaction reverts.

## The three decisions (Taylor, 2026-12-01 03:01 EST — binding)

1. **Gas is GASLESS via the free Coinbase CDP.** Transactions are sponsored
   by the CDP paymaster (ERC-4337): the owner's CDP smart account calls
   this contract, the paymaster pays the gas. **No gas logic lives in this
   contract** — no gas wallet, no gas payment, no gas accounting. It is
   simply callable by a smart account.
   - Honest caveat (from the plan update, 2026-12-01 03:03 EST, verified
     against Coinbase docs): "gasless" is not free. CDP bills gas at actual
     gas × ETH price + a 7% markup, monthly, and there are up to $15k in gas
     credits to apply for (exact terms unverified — one-time vs monthly
     unclear). If sponsorship runs out, the executor **halts** — it never
     silently falls back to a funded wallet without Taylor.
   - The backend-executor smart-account flow (off-chain code triggering a
     CDP smart account) is plausible but **unproven** — it must be proven on
     Base Sepolia at Stage 1. Whether a CDP account exists yet is unknown.
2. **Payout is 100% to the owner, single beneficiary.** The 70/30 split is
   gone — simplified away. There is no split logic anywhere in the
   contract: one owner address, set at deploy, changeable only by the owner
   (two-step), and every profit goes there.
3. **Fresh minimal contract, built how Muse sees it.** This file.

## Design choices (why minimal)

- **Two legs, fixed shape.** One intermediate token, both legs on Uniswap V3
  `exactInputSingle`. No multi-hop pathfinding, no router abstraction, no
  venue fallback in-contract. The off-chain executor picks the route; the
  contract enforces it. Fewer moving parts, fewer ways to be wrong.
- **The fee is read live, every trade.** `FLASHLOAN_PREMIUM_TOTAL()` is
  read from the pool inside the callback and the premium Aave passes must
  match the re-derived value to the wei. The settled on-chain value is
  0.05% (5 bps, read 2026-12-01 at block 64,606,936). The old TypeScript
  value (0.09%) is wrong and appears nowhere in this contract.
- **Verified-balance accounting.** The borrowed balance is measured
  independently from the token contract, and residual funds held before the
  loan are excluded from profit. Profit = balanceAfter − residualBefore −
  amountOwed. Nothing is ever "assumed" about a balance.
- **Revert-on-loss + minimum profit.** Default min profit $10, default size
  cap $10,000 (both in the borrowed asset's smallest units — for USDC:
  10e6 and 10_000e6). A trade that does not clear the threshold reverts the
  whole transaction; the borrow never happened.
- **Pause is the soft kill switch.** It stops the next trade. It cannot
  unwind a transaction already submitted — nothing can, the trade is atomic.
- **No unlimited approvals.** The router is approved for exactly the amount
  of each leg; the pool is approved for exactly amount owed. Nothing is left
  open after a trade.
- **Emergency rescue.** `rescueToken` / `rescueETH` let the owner recover
  stuck funds (the AUDIT Low against V3). Both are owner-only and
  non-reentrant, so they cannot run mid-loan.
- **Deliberately left out:** MEV, cross-chain, leverage, multi-pair,
  treasury routing, revenue projections, and any split logic. See the live
  plan (`core/base-arbitrage-live-plan.md` §8) for the full exclusion list.

## Economics (must match `core/paper_arbitrage.py`)

| Item | Value |
|---|---|
| Aave flash premium | 0.05% (5 bps), read live per trade |
| Default borrow size | $10,000 (per-trade cap, owner-settable) |
| Default min profit | $10 net, after fee (owner-settable) |
| Break-even at $10k | ≈ 30 bps (paper engine, live run 2026-12-01) |
| Observed spreads | 2–4 bps — **no edge right now** |

## Audit-High coverage

Every AUDIT.md High that applies to a fresh contract was turned into a
test FIRST, then the contract was written to satisfy it. (The red→green
run is a Stage 1 gate — see below.)

| High | Fix in this contract | Test |
|---|---|---|
| V2-H1: `executeOperation` assumes one asset/amount/premium | `flashLoanSimple` only (single asset by API); callback checks asset, encoded amount, and re-derives the premium from the live fee | `test_AmountMismatchReverts`, `test_PremiumMismatchReverts` |
| V2-H2: whole borrowed balance read as profit | Residual measured before the loan and excluded from profit | `test_ResidualFundsNotCountedAsProfit`, `test_ProfitableTradePaysOwner100Percent` |
| V2-H3: `path[0].tokenIn` unchecked | `route.tokenIn` must equal the borrowed asset, in `executeArb` and the callback | `test_TokenContinuityEnforced` |
| V3-H1: no token continuity / path-length / return-to-borrowed checks | Exactly two legs; intermediate ≠ asset; leg 2 returns to the borrowed asset; per-leg `amountOutMinimum` | `test_TokenContinuityEnforced`, `test_SlippageGuardReverts` |
| V3-H2: `path.borrowAmount` initializes first swap | Leg 1 `amountIn` is the amount Aave passed to the callback; balance measured independently | `test_ProfitableTradePaysOwner100Percent` |
| V3-H3: callback data not bound to initiator/amount | `msg.sender == pool`, `initiator == address(this)`, encoded amount == passed amount | `test_CallbackOnlyFromPool`, `test_CallbackInitiatorMustBeSelf`, `test_AmountMismatchReverts` |
| V3-H4: profit 100% to owner, no split | **Resolved by design** — Taylor decided 100% owner; no split exists to enforce | `test_ProfitableTradePaysOwner100Percent` |
| V3 Low: no emergency ETH withdrawal | `rescueToken` / `rescueETH`, owner-only, non-reentrant | `test_OwnerCanRescueStuckFunds`, `test_NonOwnerCannotRescue` |
| (general) revert-on-loss | `InsufficientProfit` if net < min profit; whole tx reverts | `test_UnprofitableTradeReverts`, `test_ProfitBelowMinimumReverts` |
| (general) access + kill switch | `onlyOwner`, `pause`, size cap, two-step ownership | `test_NonOwnerCannotExecute`, `test_PausedContractReverts`, `test_SizeCapEnforced`, `test_OwnershipTransferTwoStep` |

## Files

```
base-arbitrage-contract/
├── foundry.toml
├── README.md                  (this file)
├── src/
│   └── VerithreadArb.sol      (the contract — no external imports)
└── test/
    ├── VerithreadArb.t.sol    (Foundry tests, forge-std)
    └── mocks.sol              (MockERC20 / MockPool / MockRouter — test-only)
```

## Build & test

```bash
# Install Foundry (Stage 1 setup — NOT done in the build sandbox):
curl -L https://foundry.paradigm.xyz | bash
foundryup
forge install foundry-rs/forge-std --no-commit

# Compile + run the tests:
forge build
forge test -vv
```

**Compile-check done without Foundry:** the contract and the mocks were
compile-checked in the build sandbox with `solc` 0.8.39 (via npx) — clean,
0 errors, 0 warnings, `VerithreadArb` bytecode 6,381 bytes (optimizer on,
200 runs):

```bash
npx -y solc --version   # 0.8.39+commit.ce47f2c8.Emscripten.clang
npx -y solc --bin --optimize --optimize-runs 200 src/VerithreadArb.sol test/mocks.sol
```

The test file was also syntax- and type-checked the same way, against a
minimal `forge-std/Test.sol` stub (matching real forge-std signatures for
`assertEq`/`assertGt`/`assertApproxEqAbs`/`vm.prank`/`vm.expectRevert`):
0 errors. The one warning in that run is the stub's own missing SPDX
identifier — none of the real files warn. **No test has executed yet:**
compiling a test is not running it. The first `forge test` run is a
Stage 1 gate.

## Deploy (Stage 1 — NOT authorized yet)

Deploy targets, for when Taylor gives the go-ahead:

- Chain: **Base Sepolia** (testnet) first. Faucet funds only.
- Aave V3 Pool on Base mainnet (for reference — Sepolia uses its own
  deployment): `0xA238Dd80C259a72e81d7e4664a9801593F98d1c5`
- Uniswap V3 SwapRouter on Base mainnet (for reference):
  `0x2626664c2603336E57B271c5C0b26F421741e481`
- Constructor args: `(pool, router, owner, maxTradeSize, minProfit)`.
  `owner` is the CDP smart-account address. For USDC: maxTradeSize
  `10_000e6`, minProfit `10e6`.
- Stage 1 pass criteria (from the live plan): contract compiles cleanly,
  every High above has a passing test, 10 successful end-to-end testnet
  executions **including 1 deliberately unprofitable case that reverts
  cleanly**, DRY_RUN / spend-cap / kill-switch verified with citations.

## What this is not

- Not deployed, not audited by a third party, not a promise of profit.
- Not a patch of any Warden contract — the Warden's base-debt docs were
  reference only (fee model, pool addresses, audit findings).
- The paper engine's verdict stands: break-even ≈ 30 bps, observed spreads
  2–4 bps — **there is no edge right now**, and a contract does not create
  one. This contract exists so that *if* an edge appears, there is a
  minimal, correct executor ready to be proven on testnet.

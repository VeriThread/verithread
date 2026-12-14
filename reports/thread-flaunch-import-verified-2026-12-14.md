# THREAD Flaunch import — eligibility & costs verified read-only — 2026-12-14

Staging only. No wallet connected, nothing signed, no spend, no import submitted.
Checked 2026-12-14 ~10:46–10:55 AM EST. Primary sources: Flaunch docs
(docs.flaunch.gg), Flaunch SDK README (github.com/flayerlabs/flaunch-sdk),
Coinbase Wallet MCP Flaunch plugin docs, Clanker v5 docs
(docs.clanker.world), live Base RPC reads (mainnet.base.org).

Token: Verithread / THREAD `0xc2A8c303C58CC43065Ea1F7843829c66B0CBccCc`,
Clanker v5, USDC pair, 1% buy / 1% sell tax, 1B supply, 18 decimals.
Admin/creator: `0x1aa04f01106aa53bc7a112c502a934a6d72062d4` (Taylor).
Reward recipient: agent wallet `0x75Fd14A088180F1a9429A60f855E594F0f14f69B`.

## Verdict

Import route is real and is the correct route *if* a second pool is ever
justified — it keeps one THREAD contract, mints no new coin. But eligibility
for a Clanker **v5** token is **not proven**: Flaunch's docs describe the
v3/v4-era check ("onchain `admin` of the `ClankerToken`"), and THREAD's v5
token contract does not expose `admin()`/`owner()` (both revert on-chain,
verified). Whether Flaunch's current verifier reads the v5 factory's
creator-rights record instead is unverified. Do not sign anything until the
import UI/SDK verifier passes for this exact token in a read-only check, and
pools-follow-demand still argues for waiting: external THREAD demand is ~zero,
and an imported pool starts empty.

## Eligibility — what is verified

- Flaunch docs, "Import a Token": owners of tokens from supported launchpads
  (Clanker, Doppler, Virtuals, Zora) can directly initialize a Flaunch
  Uniswap v4 pool with the existing token, no additional verification.
  Clanker rule as documented: "If you are the onchain `admin` of the
  `ClankerToken` then you can import your token without any additional
  verification." Creator receives the ERC-721 Memestream revenue NFT.
  No new ERC-20 is created or minted; an initial ETH price is set and an
  optional liquidity position can be created in the same transaction.
- On-chain THREAD checks (block ~70,364,166):
  - `name()` Verithread, `symbol()` THREAD, `decimals()` 18,
    `totalSupply()` 1,000,000,000 — matches launch record.
  - `admin()` and `owner()` on the token **revert**. Clanker v5 tokens have
    "no owner, minter, pauser or upgrade path" (Clanker v5 docs); creator
    rights live in the v5 factory, not the token.
  - V5 factory `0x572e88D3cD7f23E4241EB6ceDD96667271bF09A0`:
    `isLaunchToken(THREAD)` = true.
    `creatorRights(THREAD)` returns creator = original creator =
    `0x1aa04f01106aa53bc7a112c502a934a6d72062d4` (Taylor's admin wallet),
    reward recipient = agent wallet `0x75Fd…f69B`, plus poolId
    `0x75db5122…f9fb7`. So Taylor is provably the v5 creator/admin of record.
  - Balances: admin holds ~65,443 THREAD; agent wallet ~244,417 THREAD
    (the $1 test buy, actual received now verified on-chain).
    Admin wallet ETH balance ~0.000377 ETH — gas for an import would need
    topping up first if Taylor ever proceeds.
- SDK path exists: `importMemecoin({coinAddress, creatorFeeAllocationPercent,
  initialPriceUSD | initialMarketCapUSD})`, `isMemecoinImported(coinAddress)`,
  `tokenImporterVerifyMemecoin(coinAddress)` (per SDK skill docs), and
  `Verifier.CLANKER` option on the import+single-sided-liquidity batch call.
  Imported coins use `FlaunchVersion.ANY` (AnyPositionManager hook).
- MCP path: Flaunch MCP (mcp.flaunch.gg, 14 tools) covers launch, discovery,
  trading guidance, media — **no import tool listed**. Coinbase's Flaunch
  plugin docs likewise cover launch calldata + swap only. Import is
  frontend-UI or SDK only today.

### Eligibility gap (the one open question)

Flaunch's documented Clanker check predates Clanker v5 (v5 launches began
2026-10-31; import docs describe the `ClankerToken.admin` model from
v3.1/v4). THREAD fails a literal `token.admin()` read because v5 removed it.
Two possibilities, neither verified:
1. Flaunch updated its verifier to read the v5 factory `creatorRights` —
   then Taylor passes cleanly.
2. Verifier still calls `admin()` on the token — then import reverts/fails
   verification, and the fallback is Flaunch's whitelist/vetting route
   (owner + contract review via their Discord), or waiting for Flaunch to
   add v5 support.
Read-only resolution: run SDK `tokenImporterVerifyMemecoin(THREAD)` /
`isMemecoinImported(THREAD)` (needs @flaunch/sdk install) or open the import
UI and see if it recognizes the token/admin before any signing. Not done in
this check — no SDK installed, no UI connected.

## Costs

- **Import fee:** no import-specific fee found in Flaunch docs or SDK README.
  The documented "flaunching fee" (0.1% of chosen starting market cap via
  app/SDK; SDK README: "Flaunches below $10k market caps don't incur any
  protocol fees") is stated for fresh launches. Whether it applies to
  imports, and at what initial market cap, is **unverified** — THREAD's
  market cap is ~$4k, so even if the fresh-launch rule applied, fee would
  be $0 under the $10k threshold. Verify in UI before signing.
- **Gas:** Base gas only, paid by admin wallet (currently ~0.000377 ETH,
  likely needs a small top-up). Import + liquidity can batch into one
  transaction (SDK `getImportAndAddLiquidityCalls` /
  `getImportAndSingleSidedCoinAddLiquidityCalls`).
- **Liquidity seed (the real cost):** imported pool starts with **no
  liquidity**. Options:
  - Single-sided THREAD liquidity (current price → infinity): no ETH
    required; position sells THREAD and accumulates ETH as price rises.
    Taylor/admin only holds ~65k THREAD (~$0.26 at $0.000004) and agent
    wallet ~244k (~$0.98) — seed would be dust unless THREAD is bought or
    supply is sourced. Note whole supply sits in the Clanker pool; there is
    no creator allocation to seed from.
  - Double-sided / full-range: needs ETH (or paired token) + THREAD.
    Flaunch docs recommend full-range, or concentrated with ≥25% ETH side,
    "sufficient liquidity to be picked up by routers."
  - No protocol minimum liquidity found in docs — practical minimum is
    router/indexer visibility, which at THREAD's demand is the binding
    constraint, not a contract rule.
- **Pool pair:** Flaunch pools pair against ETH/flETH by default (initial
  price set in ETH terms; revenue paid in ETH). This would be a THREAD/ETH
  pool alongside the existing THREAD/USDC Clanker pool — price discovery
  fragments across two quote assets.

## Fee / tax stacking

- Clanker v5 tax is charged by the **TaxLaunchHook on the Clanker pool**,
  not by the token contract: "The hook is the Uniswap v4 hook of every v5
  pool… on every swap, the hook takes the buy or sell tax" (Clanker v5
  docs). Token itself is a plain fixed-supply ERC-20.
- Therefore trades in a Flaunch pool should **not** pay Clanker's 1% tax —
  that hook only sits on the Clanker pool. They would pay Flaunch's **1%
  swap fee** instead. No double-tax stacking expected. Caveat: this is
  inferred from primary docs architecture, not from a live Flaunch-pool
  THREAD trade (none exists). Verify with a tiny trade + receipt if import
  ever happens.
- Flaunch 1% fee split: creator chooses 0–100% at import
  (`creatorFeeAllocationPercent`); default 80% creator / 20% community
  auto-buybacks (Progressive Bid Wall: new 0.1 ETH bid wall per 0.1 ETH of
  fees). Creator share paid in ETH to Memestream NFT holder; NFT is
  transferable. Split is set at import — treat as immutable, verify in UI.
  A governance protocol-fee switch of up to 10% of the swap fee exists
  (secondary source; verify current state).
- LP note: liquidity providers in the Flaunch pool do **not** earn the
  trading fees — fees go to creator/buyback split (SDK README). Seeding
  liquidity is a cost/subsidy, not a yield position, unless a
  TreasuryManager is set up to reward LPs.
- Existing Clanker pool economics unchanged by import: 1%/1% tax,
  0.5% Clanker / 0.5% creator, rewards 100% to agent wallet.

## Steps if Taylor ever proceeds (all Taylor-signed)

1. Read-only verifier check first (SDK `tokenImporterVerifyMemecoin` or
   import UI recognition) — confirms v5 eligibility before any signature.
2. Fund admin wallet with a few dollars of Base ETH for gas (signer is the
   admin `0x1Aa0…62d4`, not the reward recipient/agent wallet).
3. Decide parameters frozen before form: creator fee allocation % (80/20
   default vs 100/0), initial price/market cap matching Clanker pool
   (~$4,009 start, current ~$4.0k), liquidity mode and seed size/source of
   THREAD, Memestream NFT recipient (admin wallet vs agent wallet —
   note NFT holder gets ETH revenue; agent wallet is current Clanker
   reward recipient, consistency argues NFT to agent wallet, but import
   must be signed by admin; check if NFT can mint to a different address).
4. Screenshot every UI section; verify token address, split, initial price,
   fee shown, and that no new token is being created.
5. Sign import (optionally batched with liquidity seed), verify on-chain:
   pool initialized, Memestream NFT minted to intended holder, first tiny
   trade receipt shows 1% Flaunch fee and no Clanker tax.
6. Monitor read-only: volume, creator ETH revenue, price divergence vs
   Clanker pool. No wash/self-volume to simulate demand.

## Risks

- **Demand fragmentation:** zero external volume so far; second pool splits
  what little flow exists, worsens impact in both, arb bots align prices at
  our expense. Pools follow demand — import does not create it.
- **Seed source problem:** no creator supply allocation; seeding meaningful
  THREAD liquidity means buying THREAD (price support optics, burns the
  1% Clanker tax) or tiny dust seed that routers ignore.
- **Eligibility revert:** v5 admin model may fail Flaunch's verifier;
  failed import tx still costs gas. Whitelist route adds counterparty
  dependency and time.
- **Immutable split/price mistakes:** wrong creator allocation or initial
  price at import is hard/impossible to undo; mispriced initial pool invites
  instant arb against the Clanker pool.
- **Fee-switch / hook admin keys:** Flaunch hooks have owner/multisig admin
  capability (fee calculator, splits) per hook registry listings; protocol
  fee switch could take up to 10% of swap fees if enabled.
- **Reputation/legal:** second venue is fine; a second *token* (THREAD2)
  would not be. Import keeps one contract — that is its main virtue.
- **NFT custody:** Memestream NFT controls ETH revenue; losing/compromising
  holder wallet loses the stream. Decide holder deliberately.

## Recommendation

Park import until THREAD has external demand (sustained external volume in
the Clanker pool) or a distribution event that needs an ETH pair. When that
trigger hits, first action is the read-only verifier check for v5
eligibility, then frozen parameters + Taylor-signed import with single-sided
or modest double-sided seed. Do not create a duplicate Flaunch token.

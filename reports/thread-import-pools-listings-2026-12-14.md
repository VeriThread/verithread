# THREAD import / pools / listings — 2026-12-14

Read-only research. No connect/sign/spend. THREAD `0xc2A8c303C58CC43065Ea1F7843829c66B0CBccCc`, Clanker v5, Base, USDC pair, 1% buy / 1% sell tax, creator buy 0, ~$4k mcap/liquidity, zero external volume first hour, $1 test buy by agent wallet.

## Critical mechanism

Clanker v5 tax is charged by the Uniswap v4 pool hook, not the ERC-20 token contract. Token is plain fixed-supply ERC-20, no owner/minter/pauser. Full supply placed single-sided in Clanker pool, liquidity locked, hook blocks add/remove in that pool.

Consequences:
- A new pool elsewhere (Aero, Uni v2/v3/v4 no-hook, Pancake, Sushi, Curve, Balancer) is a plain ERC-20 pool. Clanker 1% tax does **not** automatically follow; trades there likely bypass creator tax unless that venue hook charges its own fee routed to creator. Verify per venue before assuming revenue.
- Taylor/agent hold almost no THREAD (creator buy 0; agent test buy ~244k quoted). Seeding a two-sided pool requires first buying THREAD (paying Clanker tax + impact) plus equal-value quote asset, or single-sided concentrated liquidity above price (only sells into strength, no buy-side depth).
- Every extra pool fragments already-thin $4k liquidity, splits price discovery, invites arb extraction between pools, and creates a cheaper tax-free route that can cannibalize the taxed Clanker pool.
- Pools follow demand. Current demand: none measured external.

## Ranked

### Now, $0 / distribution only
1. **DexScreener / GeckoTerminal** — automatic listing once pool + ≥1 tx; already should index Clanker pool. Free profile correction via external lists/CoinGecko; paid Enhanced Token Info ~$299 (Oct 2026 secondary) / Gecko Fast Pass ~$199 — do not pay now. Steps: verify pair page by contract, correct links/socials free routes, pin contract address everywhere.
2. **Farcaster** — distribution, not import. Clanker bot/mini-app ecosystem; post contract, utility receipts, Research Rig/dashboard links. No new pool, no seed. Spam/promotion rules apply; no return promises.
3. **Base app** — no existing-token import found. Creator Coin is Zora profile coin, cannot substitute existing coin, permanent once enabled. THREAD can be held/traded if app routes pool, but no listing/import lever verified. Do not enable Creator Coin expecting THREAD linkage.

### Demand-first, best second pool candidates
4. **Flaunch import** — only true import found. Clanker admin can import without extra verification per docs; receives Memestream ERC721; new Uni v4 pool, holders add single/double-sided liquidity; creator revenue in ETH, configurable split, auto-buyback share. Caveats: v5 admin eligibility wording (`ClankerToken` admin) needs live verification (separate task), import starts empty, seed required, Flaunch fee ~1% class replaces/stacks? Since Clanker tax is hook-only, Flaunch pool likely charges Flaunch fee instead of Clanker tax — verify. Best if external demand + seed ≥ meaningful depth.
5. **Aerodrome/Aero Pool Launcher** — permissionless pool any supported token, no launch fee, paired/single-sided, native lock, emerging-token tag. Non-emissions LPs earn 100% swap fees; emissions/gauge require token listing criteria + veAERO votes/incentives. Best DEX distribution on Base, deepest flow. Seed THREAD/WETH or THREAD/USDC, volatile/CL. Creator revenue only as LP (fees to position), no creator tax. Demand + seed first.
6. **Uniswap v4/v3/v2 new pool** — permissionless, fee tiers 0.01–1% v3, custom v4. Already trading venue via Clanker pool; second Uni pool only adds pair choice (WETH) / lower fee route bypassing tax. LP fees to seeder only. No distribution gain vs Aero/Flaunch. Park.
7. **PancakeSwap Base / Sushi Base** — permissionless v2/v3 pools, fee tiers to 1%, LP fees to seeder. Base flow far below Aero/Uni; Sushi/Pancake Base pools dead-ish for new microcap. No import, no creator revenue. Kill for now.
8. **Balancer v3 Base** — permissionless weighted/stable pool creation UI, seed to list, creator/fee-manager roles, swap fee configurable. Weighted 80/20 THREAD/WETH possible capital-efficient. No Base microcap distribution, complexity, protocol fee share. Park/kill.
9. **Curve Base** — permissionless factory pools free beyond gas, Cryptoswap for volatile, frontend/aggregator pickup. Designed correlated/stable/LST; microcap memecoin fit poor, gauge/CRV needs governance. Kill.

### Launchpad ecosystems, no existing-token import verified
10. **Virtuals** — agent token launch/bonding curve paired VIRTUAL, graduation 42,000 VIRTUAL to Uni pool, LP locked 10y. Existing-token integration claim only in third-party skill summary (pair 42k VIRTUAL direct Sentient), not verified primary; cost huge vs $4k mcap. Kill unless primary docs + demand + capital.
11. **Bankr** — launches new Doppler token, 1.75% all-in fee, creator 0.665%, 15% vest. No import existing THREAD found; trading terminal routes existing pools via aggregators, distribution only if users search contract. New token = split demand, kill.
12. **Clawnch** — discovery/launch surface via Clanker, recent/top-volume feeds, buys routed swap. No import; THREAD may appear only if tracked source/volume. Distribution read-only, no seed. Monitor only.

## Seed math

At ~$4k FDV, a $500 two-sided pool = $250 THREAD (buy first, ~6% supply, tax+impact) + $250 quote; $10 trade ≈ 2%+ impact class. $2k pool = $1k+$1k, still thin. Single-sided THREAD above price costs only THREAD purchase, provides sell wall not buy depth. Any seed is capital at risk, impermanent loss, LP withdrawal optics unless locked/burned.

## Verdict

Now: DexScreener/Gecko verify free, Farcaster distribution, Base app no import. No new pool until external demand measured: e.g. ≥$500/day external volume several days, ≥20 external holders/traders, utility revenue. Then Flaunch import vs Aero launcher head-to-head on verified v5 eligibility, fee stacking, seed, lock, revenue recipient = agent wallet.

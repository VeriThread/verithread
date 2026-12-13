# Intent/solver screen — bars written BEFORE scan
Written 2026-12-13 05:36 EST, before any data fetched. Paper/read-only only.

Universe (denominator pinned): CoW Protocol Base (8453) + Ethereum (1),
UniswapX Base + Ethereum, Across intents/relayer fills (Base-origin/destination
where measurable), 1inch Fusion (Ethereum/Base if public data).
Window: last 24h standardized first. Episode = one order (not rows/logs).
Sizes tested: $500-$10,000 newcomer solver.

ADVANCE (all must hold in at least one market):
- >=100 orders/day in that market in window
- >=10% of orders with estimated newcomer net >=$2 after gas/fees at realistic lag
- median positive estimated net >=$2
- top solver <70% of fills (capture concentration, lower bound)
- no allowlist/bond/stake blocking entry (primary docs)

KILL (any):
- median positive estimated net <$2, or
- top solver >=90% of fills, or
- entry gated by allowlist/bond/stake a newcomer cannot meet paper-stage, or
- <20 orders/day (frequency too low to matter at $500-$10k)

PARK:
- public data insufficient to measure orders/fills/surplus/concentration
  for a market (call it unmeasured, never zero), or
- sample <100 orders so advance vs kill rate cannot be distinguished.

Net definition: surplus/price-improvement available to solver vs reference,
minus gas to fill, minus protocol/solver fees where documented.
Approximate nets labelled upper bounds until exact re-simulation.

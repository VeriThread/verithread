# Pre-written bars — Aero strategy scan (Dec 14, 2026, before sampling)

Written before any strategy result. Do not move after seeing data
without naming the change.

## Advance (earn a Taylor-gated tiny live test)
- Exact net > **10 bps after all costs** (pool fees both legs, price
  impact, gas, realistic lag in blocks) — not approximate, not indexer.
- **≥30 episodes** counted as episodes, not rows; capture counts are
  lower bounds; median positive exact net reported.
- Pool liquidity ≥ $25,000 and 24h volume ≥ $5,000 at trigger.
- Sell-back quote succeeds at trigger size; round-trip loss ≤ 50 bps.
- Actual fee at trigger block used, never median/calm fee.

## Kill / park
- <30 episodes in window, or median exact net ≤ 0, or edge only at
  sizes above Taylor's cap, or only in watch-only/thin pools.
- Any signal that needs THREAD price support, wash volume, leverage,
  keys/OTP, or ToS violation: kill on sight, no test.

## Paper signals scanned
- Momentum: return over observation window per pool.
- Mean reversion: |z| ≥ 2.0 vs observation mean.
- Liquidity event: |liquidity change| ≥ 20% between first/last obs.

Signals are hypotheses. Advance requires exact re-simulation of each
trigger episode (quoter both legs at trigger block + lag blocks),
which needs snapshot history first. One snapshot = insufficient data,
and the scan says so.

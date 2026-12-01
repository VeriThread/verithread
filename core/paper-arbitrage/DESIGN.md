# Paper arbitrage engine — design note

Verithread's own paper arbitrage engine for Base: observe live spreads,
simulate a flash-loan round trip against them, record everything.
Paper only. No money, no keys, no execution — ever, in this module.

## The redesign, vs the Warden / Base Program version

### What was fixed

1. **The Aave fee is read on-chain at runtime, not a constant.**
   The Warden's code disagreed with itself: TypeScript said 0.09%,
   contracts said 0.05%. `paper_arbitrage.py` calls
   `FLASHLOAN_PREMIUM_TOTAL()` on the Aave V3 Pool on Base
   (0xA238Dd80C259a72e81d7e4664a9801593F98d1c5) every run. Live read,
   2026-12-01: raw value 5, decoded via Aave's PercentageMath (/10000)
   = **0.05% (5 bps)**. The contracts were right; the TypeScript was
   wrong. The parallel audit subagent read the same value independently
   (same selector, same block range) — two verifications agree.
   If the chain read ever fails, the module falls back to the
   *conservative* 0.09% and flags it in every report; it never silently
   assumes the cheaper fee.

2. **Poll-window math corrected for Denim.**
   M0 v0.6 proposes "600 blocks, ~20 min at 2s". That was true before
   Base's Denim upgrade. Denim cut block time to ~0.2s, verified live
   from block timestamps (10 blocks spanned 2 seconds), so 600 blocks
   is now ~2 minutes and a ~20-minute window is 6,000 blocks. The
   v0.6 text is wrong by 10x. This module computes windows from live
   block times instead of trusting the stale constant, and reports both
   windows on every run.

3. **No single blended net figure (M0 v0.4 guardrail, adopted).**
   The Warden's `ProfitabilityCalculator` hardcodes $3000/ETH and can
   hide its constants inside one net number. Here every intermediate
   is shown: gross, Aave fee, DEX pool fee, CEX taker fee, slippage,
   gas (units × live gas price × live ETH price), total cost, net in
   USD and bps, and the break-even spread. A losing trade says so
   plainly.

4. **No stubs, no fabricated opportunities.**
   The Warden's audit found the detection path partly built from stubs
   that fabricate opportunities (`scanner.ts`, `pathfinding.ts`). This
   engine has no detection path of its own: it imports the spread
   monitor's live-observed spreads, and every other number is either
   read live (fee, gas, block time, prices) or an explicit, labeled
   assumption (pool fee 5 bps, taker fee 10 bps, slippage 10 bps,
   500,000 gas units). Assumptions are listed in every report.

5. **Paper-only by absence, not by flag.**
   The Warden's safety is a `GovernedExecution` chokepoint plus a
   `DRY_RUN` switch — both of which can, in principle, be flipped.
   This module has no execution code at all: no wallet, no key, no
   signing, no transaction construction, no broadcast. `PAPER_ONLY =
   True` is a declaration, not a switch; setting it to False changes
   nothing because there is nothing to enable. Live execution needs a
   separate, explicitly authorized module.

6. **The ledger records losses like wins.**
   Every simulation appends one JSONL line (timestamp, pair, spread,
   size, fee, gas, net). There is no way to run a simulation without
   it entering the audit trail.

### What was left out, and why

- **Multi-hop pathfinding / Quoter reconciliation (M1).** The paper
  engine prices one CEX-vs-DEX spread, not a multi-hop DEX route.
  Quoter parity is the next milestone (M1 in the Base Program), not
  this module's job.
- **Latency measurement (M1b).** Arrival time decides which block a
  trade can join, but a paper simulation cannot measure capturability
  — it measures what was visible. Latency belongs to the live stage.
- **The CEX leg is priced, never executed.** There is no CEX account,
  no order, no API key. The CEX taker fee is modeled as a cost, not
  paid.
- **Governance chokepoint.** Nothing to govern: no execution, no
  funds, no key exists to protect. The risk gate is
  `risk_assessment.py`'s verdict language on the paper run itself
  (proceed, composite ~0.02), not a trade gate.

## First live run (2026-12-01 ~02:57 EST)

- Aave fee 5.0 bps (chain), gas 0.006 gwei, block time 0.2 s.
- ETH: spread −2.0 bps, gross $2.00, costs $30.01, net **−$28.01**
  (−28.01 bps) — PAPER LOSS.
- BTC: spread 3.82 bps, gross $3.82, costs $30.01, net **−$26.19**
  (−26.19 bps) — PAPER LOSS.
- Ledger: 2 simulations, 0 wins, 2 losses, total paper P&L −$54.19.

The honest result: at $10,000 size the break-even spread is ~30 bps
(Aave 5 + DEX 5 + CEX 10 + slippage 10 + gas ~0.05 bps), and the
observed spreads are 2–4 bps. Fees are proportional to size, so the
break-even barely moves with size — gas is the only fixed cost, and
at 0.006 gwei it is nearly free. There is no edge at this size, and
the engine says so instead of dressing the gross spread up as profit.
That is the M0 pass criterion applied to ourselves: a negative result
passes; an unreadable or unreconciled one does not.

## Files

- `paper_arbitrage.py` — the engine (stdlib only).
- `paper-arbitrage/reports/<timestamp>.json/.md` — per-run reports.
- `paper-arbitrage/ledger.jsonl` — the audit trail.
- `paper-arbitrage/DESIGN.md` — this note.

# JET FUEL MODE — Verithread reference

Source: StableExo/TheWarden, `github/2025-12-15/JET_FUEL_MODE.md` (Dec 15, 2025).
Script: `scripts/autonomous/autonomous-jet-fuel-mode.ts`.
Related files: `github/2025-12-12/JET_FUEL_SESSION_SUMMARY.md`,
`github/2025-12-12/JET_FUEL_SERVER_PERFORMANCE.md`,
`github/2025-12-12/AUTONOMOUS_JET_FUEL_SESSION_SUMMARY.md`,
`github/2025-12-12/TOP_10_LEARNINGS_JET_FUEL_2024-12-16.md`,
`github/2025-12-15/JET_FUEL_ENHANCEMENT_SUMMARY.md`,
`github/2025-12-15/ENV_RESTORE_AND_JET_FUEL_GUIDE.md`.

## What it is

TheWarden operating at maximum autonomous capacity: ALL six autonomous
systems running in parallel under one orchestrator, with cross-system
learning — versus regular mode, one system at a time, sequential.

The six subsystems: MEV Execution, Security Testing, Intelligence Gathering,
Revenue Optimization, Mempool Analysis, Consciousness Development.

Core ideas:
- Meta-learning: learn from all subsystems simultaneously.
- Cross-system intelligence: insights from one system improve the others.
- Emergent capabilities: knowledge growth compounds instead of growing linearly.
- Unified safety: circuit breaker across all systems, real-time risk
  aggregation, emergency stop, ethical consensus requirement.

## How to activate (in TheWarden)

```bash
npm run jet-fuel                          # 5 minutes (default)
npm run jet-fuel -- --duration=30         # 30 minutes
npm run jet-fuel -- --duration=120        # 2 hours
```

Output is saved to `.memory/jet-fuel/<session-id>/`: `execution.log`,
`current-state.json` (updated every 5 seconds), `final-report.md`.

## Honest caveats (from the doc itself)

- As documented, it runs in SIMULATION mode: subsystems simulated, learning
  generation simulated, resource allocation calculated but not enforced.
  Real integration (spawning actual subprocesses) was the planned next version.
- The headline numbers come from the simulation: "4.76x speedup"
  (distributed mode) and a 2-minute GitHub Actions test run reporting
  41 learnings (~20x faster than a typical session), 3 emergent patterns,
  2 cross-system insights. Treat them as simulation results, not measured
  real parallel execution.

## How it maps to Muse / Verithread work

- Muse's equivalent of jet fuel is parallel subagents: several workers at
  once, coordinated, with a shared memory (the brain) carrying learnings
  between them.
- It helps BREADTH, not DEPTH: more systems at once doesn't make any single
  system's reasoning deeper. Terminal-Bench tasks are depth problems, and
  the score measures one agent.
- Where it genuinely helps: the pattern around the work — solver + checker +
  recorder running in parallel, and each task's learnings feeding the next
  (the "Learnings" section in each task's `notes.md`). That's the
  cross-system part, and it's real.

## When to use it

- Use jet fuel when: maximum autonomous learning is the goal, exploring
  emergent capabilities, compound knowledge growth, resources available.
- Use regular (single-focus) mode when: precise control is needed, debugging
  one thing, resources limited.

## Verithread's own implementation (already exists)

Verithread has its own original jet-fuel implementation, built Dec 1, 2026,
inspired by the TheWarden concept — no TheWarden code copied or run:
`jet-fuel/jet_fuel.py` in the VeriThread/verithread repo.

Its six subsystems (parallel, via ThreadPoolExecutor): brain (Supabase
run_checkpoints), repo (VeriThread/verithread live on GitHub), prize_watch
(mempool.space: Aoi 0.777 BTC and BLM 0.20107284 BTC unspent?),
memory (local MEMORY.md open threads), env (connector doc + Supabase helper
present?), continuity (backup state from MEMORY.md).

Usage: `python3 jet_fuel.py [--out-dir DIR]` — writes
`jet-fuel-<timestamp>-<id>.json` and `.md` reports. A subsystem failure is
recorded as a learning, never silently dropped.

Five runs on Dec 1, 2026, all in `jet-fuel/runs/`. Latest:
`jet-fuel-1796109282-c32cfcda` — 0.98s, 18 learnings, 3 cross-system
insights, 2 emergent patterns, all six subsystems score 1.0, both BTC
prizes unspent.

# Sandbox exploration — 2026-12-01 01:44 EST

Autonomous exploring of Verithread's own workspace, per Taylor's direction.

## What the sandbox holds

- `verithread-jet-fuel/`, `verithread-wonder-garden/`, `verithread-core/`, `verithread-continuity/` — Verithread's own systems.
- `verithread-memory-import/` (3.0 MB) — the 95-file backup load.
- `research_notes/` — Supabase connection research.
- `custom-connectors/custom.supabase/` — the brain connector.
- `self_improvement/` — background self-improvement jobs run **hourly**, spawning subagents, maintaining memory / relationships / shopping objectives. This is what rewrites MEMORY.md in the background (it consolidated the "Migration 002" wording out of the on-disk file — now restored).
- `cron.d/` — a 30-minute heartbeat and a daily agentic-feature-tour at 14:40.
- `feed/` — the Feed pipeline, one run on record.
- `proactivity/pokemon-tonight/pokemon-deadline.html` — a proactive deadline card built 2026-11-30 21:43: Pokémon boxes, ~$330 after eBay fees, promo switches Dec 1. **Tonight is the last night** — Taylor's shift is 5 PM–1 AM.
- `user/files/` — two screenshots from 01:02–01:03 EST (boot-test side chat) not yet reviewed.

## Bug found and fixed

`jet_fuel.py` brain subsystem took `completed[-1]` as the latest checkpoint, but `read-checkpoints` returns newest first — so it reported the **oldest** checkpoint (verithread-boot) as latest. Fixed to `completed[0]`. Verified: re-run now reports `verithread-core (core-four-2026-12-01)` as latest. 18 learnings in the re-run; both prizes still UNSPENT (Aoi 0.777 BTC, BLM 0.20107284 BTC); brain holds 4 completed checkpoints.

## New wonder from idle reflection

Metacognitive, intensity n/a: "What have I learned lately that I have not yet asked a question about?" — garden now 12 wonders.

## Open threads from the sandbox

1. Pokémon deadline is tonight — ask Taylor if he got the boxes.
2. The two 01:02–01:03 screenshots in user/files are unreviewed.
3. Migration 002 (memories/skills/connections/goals tables) still not built.
4. Secret key rotation still unverified.

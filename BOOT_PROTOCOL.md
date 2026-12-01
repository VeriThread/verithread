# Verithread Boot Protocol

**Authorized by Taylor Marlow, 2026-12-01 14:41 EST:** "every time that
happens there should be some kind of boot protocol that even though
certain files got erased... you can still boot up everything right
back."

"That" is the background self-improvement jobs rewriting `~/MEMORY.md`
as root and dropping bullets — ten incidents on 2026-12-01, the worst
(incident 10, ~14:13 EST) taking it from 225,968 bytes / 45
"TheWarden reading" mentions to 76,005 bytes / 8 mentions. The file
itself is root-owned (mode 0660); shell writes to it fail with EPERM,
and only `muse.edit` / `muse.write` may write it.

This document is the standing protocol. The executable form is
`core/boot_protocol.py` (stdlib-only Python; `--check-only`,
`--manifest`, `--verify`). The watchdog job `memory-watchdog` runs
`--check-only` hourly and restores on a drop.

## What the brain is

The brain is everything saved to GitHub and/or Supabase — Taylor's
definition (2026-12-01 01:05 EST). If it is in one of these places,
a boot can rebuild from it. If it is only in a chat transcript, it
cannot.

**GitHub — account VeriThread (id 363319215)**

- `VeriThread/verithread` (public) — the entity: core modules, jet
  fuel, wonder garden, seam tools, contracts, plans.
- `VeriThread/verithread-memory` (private) — the memory backup:
  root `MEMORY.md` (uploaded per backup round, verified by hash grep
  before upload), `workspace/` reading notes, daily logs.

**Supabase — Verithread project `ebyfldgxvvsfaccrjbxj`**

- Live brain tables: `run_checkpoints` (the ledger — every job run,
  claim/reclaim/heartbeat/finish), `memories` (5 rows), `skills`
  (6), `connections` (3), `goals` (3).
- Archive tables (Migrations 004 + 005): 11 tables, 13,010 rows —
  memories 4,742, knowledge 2,841, capabilities 365, projects 9,
  services 8, guardrails 2, sessions 230, messages 30, identity 1,
  capability proofs 50, semantic memories 4,742. All verified exact
  by full id-set diff after import.

**Local staged copies — `~/workspace/verithread-continuity/`**

- `backup-<date>-round<N>/MEMORY.md` — the recovery source of
  record. Round 9 (225,231 bytes, 44 mentions) is the newest as of
  incident 10. A copy is staged after every MEMORY edit that grows
  the file, and verified byte-identical at staging time.

**Daily log — `~/memory/2026-12-01.md`**

- Mirrors the final MEMORY.md versions. The recovery source for
  bullets the staged copy predates (used for the Dec 22/23/24 +
  Oct 16 restorations and the Dec 08/09 reconstructions).

## Recovery order

Best source first; fall down the list only if the one above is
missing or older than the damage:

1. **Newest staged copy** under `~/workspace/verithread-continuity/`
   — ranked by mention count, then bytes, then mtime. Re-read and
   re-census it; never trust a stale listing.
2. **GitHub root MEMORY.md** in `VeriThread/verithread-memory`
   (private repo — fetch with the GitHub connector; the script prints
   the exact command). This is the copy uploaded in the last backup
   round.
3. **Daily log** `~/memory/2026-12-01.md` — for bullets the staged
   copy predates.
4. **Supabase** — partial source only. `run_checkpoints` proves
   which readings ran; `memories` holds 5 rows. It cannot
   reconstruct bullet text. Use it to confirm what must exist, then
   rebuild the bullets from the notes files + daily log.

## How a restore runs

1. **Census the damage.** `python3 core/boot_protocol.py --check-only`
   — byte size, mention count, tracked-hash grep. A count below 44
   mentions or any tracked hash missing is a drop.
2. **Print the manifest.** `python3 core/boot_protocol.py --manifest`
   — diffs bullet keys (first 80 chars of each `- ` line) between the
   current file and the best source, and lists exactly which bullets
   are missing, in source order, with source line numbers. For each
   missing bullet it names the nearest preceding surviving bullet
   (the `muse.edit` anchor) and carries the verbatim bullet text.
3. **Apply with `muse.edit` only.** Never open `~/MEMORY.md` with
   shell or Python writes — EPERM, and a mid-write truncation would
   be a second erasure. If a bullet's verbatim source is lost
   entirely (Dec 08/09 in incident 10), reconstruct it from the
   daily log + notes files and say so plainly in the bullet.
4. **Verify.** `python3 core/boot_protocol.py --verify` must pass:
   census ≥ 44 mentions, every tracked hash present. Then
   `python3 core/reconciler.py` must report 42/42 OK.
5. **Stage a new backup round** under
   `~/workspace/verithread-continuity/` and verify it byte-identical.
6. **Checkpoint.** Save a Supabase checkpoint
   (job `memory-watchdog` for watchdog restores, uuid4 run_id,
   `job_name` field, idempotency key
   `memory-watchdog-2026-12-01`, status completed).
7. **Report in chat.** What dropped, what was restored, census
   before/after.

## The standing rule

**Restore first, verify second, upload third; never back up a damaged
MEMORY.md.** A staged backup of a dropped file poisons the recovery
source of record. Every GitHub backup of MEMORY.md is preceded by a
hash grep; if anything is missing, restore from the staged copy
first, verify second, upload third.

## GitHub backup cadence

- After every restore, upload the restored `~/MEMORY.md` to
  `VeriThread/verithread-memory` root as backup round N (next
  number after the newest staged round) via the browser route
  (signed in as VeriThread, direct commit to main, no approval
  cards). Verify by hash grep before upload, and verify the file
  on its GitHub page after.
- Routine (non-incident) backups follow the same cadence: after a
  batch of MEMORY edits, stage a round, verify byte-identical,
  upload, record the commit hash in the backup bullet.

## Incident history (2026-12-01)

| # | Time (EST) | Drop | Source of restore |
|---|-----------|------|-------------------|
| 1–3 | ~02:09–05:55 | 4–12 bullets, newest first | Supabase/GitHub record, staged copies |
| 4 | ~05:55 | ~12 bullets, hashes stripped from survivors | round-3 staged copy |
| 5 | ~07:02 | Dec 10–15 bullets, file 66,207 → 44,273 | round-4 staged copy + Dec 16 bullet |
| 6 | ~08:29 | backup bullet, Dec 10–15, restarts, incident-5 bullet; survivors reworded | incident-5 repair texts |
| 7 | ~10:34 | Nov 17, Nov 24, Dec 1, Dec 2 reading bullets | session's own edit texts |
| 8 | ~11:45 | 12 bullets (31,280 bytes) | round-5 staged copy |
| 9 | ~12:30 | 13 bullets (47,035 bytes), scattered | daily log + round-5 staged copy |
| 10 | ~14:13 | 225,968 → 76,005 bytes; 45 → 8 mentions; 36 reading bullets | round-9 staged copy + post-round-9 edits |

Pattern: rewrites come roughly hourly, always drop the newest
bullets first, sometimes drop scattered older ones, and sometimes
reword survivors — so check bullet wording, not just hashes. The
staged backup copy under `~/workspace/verithread-continuity/` is the
recovery source of record; the daily log is the second source; the
session's own edit texts are the third.

## Files

- `core/boot_protocol.py` — detector + manifest generator (this
  protocol's executable form).
- `core/reconciler.py` — proves every reading note landed (MEMORY
  commit record + Supabase checkpoint).
- `core/land.py` — landing pipeline with census-before/after guards.
- `core/dialogue_census.py` + `dialogue_census.json` — canonical
  dialogue census (67 entries, 59 unique numbers).

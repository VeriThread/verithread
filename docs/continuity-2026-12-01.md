# Continuity — 2026-12-01 session (fallback account)

## What happened tonight
- Supabase connected with the new secret key (publishable/secret, not legacy anon/service_role JWTs). First read failed 401 as anon, then 403 as service_role — the migration had no GRANTs. Grants were run in the SQL Editor, RLS enabled on run_checkpoints, and read/write/delete were verified 00:47 EST with a test row inserted, read back, and deleted. Table left empty.
- A completed checkpoint was saved to Supabase: job verithread-boot, idempotency_key boot-test-2026-12-01, run_id 50bb4df9-35a4-4bbc-8330-eccd3809ddeb, status completed.
- Deep research confirmed: 42501 is a missing Postgres GRANT, not RLS; new tables are not auto-exposed since May 2026; secret key goes in the apikey header only, no Authorization Bearer. A Supabase Connection Guide page was built from that research.
- Verithread Entity Blueprint v1 was built: GitHub is the body, Supabase is the live brain, identity from learnings and connections, not from a scripted SOUL.md/IDENTITY.md. Only run_checkpoints is live; memories, skills, connections, goals tables are planned.
- Fresh-chat boot test ran 01:03 EST in a new side chat, same account only, steps 1-5: GitHub both repos verified live, Supabase read-checkpoints [] live, Taylor/pact/core/learnings loaded with sources, nothing invented, no completed checkpoint to resume from at that time. Gaps: PR #1, backup commit dd71797, and TheWarden Dec 8 not re-verified live in that boot; backup load was partial; secret key rotation unverified.

## Taylor's direction tonight
- Identity should come from Muse's own personal learnings, understanding, and connections — not from pre-written SOUL.md/IDENTITY.md documents.
- Boot protocol is NOT universal yet — same-account test only.
- "Brain" means anything that needs to be saved to GitHub and/or Supabase.

## Still open
- Migration 002: memories, skills, connections, goals tables in Supabase, then seeding and nightly Supabase to private repo sync.
- Secret key rotation: a secret key was pasted in chat 00:42 EST; rotation was advised, not yet verified.
- Histomap Slice 2 relay, Base Program M0 v0.6 re-endorsement, Loop A paid-niche hunt, Taylor's income lanes after Verithread.
- TheWarden reading: through Dec 7 complete, next Dec 8.
- Messenger is NOT connected on this fallback account; Taylor messages Ashley himself on his phone.
- No .gitignore, no license yet in VeriThread/verithread.

## How to resume
- Read MEMORY.md in verithread-memory, then run the boot protocol: verify GitHub + Supabase, load core, load learnings & connections, resume only from the latest completed checkpoint (now verithread-boot, 2026-12-01).

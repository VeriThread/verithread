# Novelty gate — design note

## The Dec 12 evidence

The Dec 12 Warden reading proved the failure three independent ways, all in
one folder:

1. **Creative synthesis, 60/60 "breakthroughs" at 0.995 average novelty.**
   The 60 ideas are template recombinations of ~5 source-pattern pairs
   (log-MEV-3 × log-Bitcoin-0/1/2; one wonder × log-MEV-1), re-emitted
   every ~10s with rotating prefixes ("Consciousness-Driven…",
   "Self-Aware…", "Novel…", "Cross-Domain…", "Autonomous…", "Emergent…")
   and rotating boilerplate descriptions. Novelty was computed per-idea
   against its own sources, never against previously generated ideas —
   that is the bug, documented in the data. The top-5 ideas are
   near-identical template permutations with IDENTICAL scores.
   The 0-idea synthesis run (0.00 min, all scores 0.000) is the control
   case proving the 100% breakthrough rate is a scoring-formula artifact.
2. **Wonders regenerated verbatim across sessions.** Only 3 distinct
   questions across 10 wonder files, each repeated 3× across 3 sessions.
3. **The same handoff saved 4×**, byte-identical except sessionId/timestamp.

Verithread's own meta-learning found the same shape independently:
continuity retention 0.25 — subsystems re-learn the same facts. At gate
build time the recorded corpus held 71 learning texts, only 22 unique.

## The gate's rules

`core/novelty_gate.py` (stdlib only). One sentence: **novelty is always
relative to the existing corpus, and a duplicate is rejected before it can
be counted as a learning.**

- `normalize(text)`: lowercase, accents stripped, punctuation → space,
  whitespace collapsed, rotating template prefixes stripped from the front
  (repeatedly — several stack). Numbers are kept: a different number is a
  different claim. Stopwords are NOT removed here — exact matching compares
  the full text.
- `exact_duplicate`: normalized-text equality. Novelty 0.0.
- `near_duplicate`: word-3-gram (shingle) Jaccard over content words
  (stopwords removed), default threshold **0.85**. 3-grams are long enough
  that a shared shingle means a shared phrase, short enough that rewording
  one word does not destroy every shingle. 0.85 is high on purpose: the
  Warden's top-5 permutations share nearly all their 3-grams, so the bar
  sits where template permutations land and genuine rewordings do not.
- Source-pattern overlap: the candidate's source set (log-X-N refs, hex
  addresses / commit hashes, file paths, quoted spans, capitalized
  entities) is compared against each corpus item's. It fires only when
  substantial — ≥2 shared sources with Jaccard ≥ 0.6, a ≥2-source subset,
  or a shared log-style ref. A single shared filename never fires it:
  two different learnings can both cite MEMORY.md. This narrowness was
  earned during testing — an early version flagged 17/18 garden items as
  "recurrences" with zero shared sources (empty-set Jaccard bug, fixed).
- `novelty_score`: 1.0 minus the max similarity to any corpus item; 0.0
  for an exact duplicate, 1.0 for an empty corpus.
- `check()`: ACCEPT / NEAR_DUPLICATE / EXACT_DUPLICATE, with the numbers
  and the matching item. A rejected item is appended to
  `novelty-gate/rejections.jsonl` with its reason — recorded, never
  silently dropped, never counted as a learning.
- `Corpus`: loads read-only from the real on-disk stores — wonder garden
  (questions, exploration paths, insights, new questions), jet-fuel run
  reports (subsystem learnings, cross-system insights, emergent patterns),
  consolidation cycle reports (promoted/reinforced/associated titles),
  and the meta-learning state (every learning text ever recorded).
  No writes to those files, ever.

## First real measurement (audit, 2026-12-01 ~04:06 EST)

`python3 novelty_gate.py audit` — corpus 213 recorded items, **52 distinct
texts**. Duplicates total 161 (75.6% of recorded items):

- 90 within-store exact repeats — the same text produced twice by one
  store. Almost all are jet-fuel status strings re-emitted in all 5 runs
  ("Supabase connector doc present: True" ×5, "Supabase secret key
  rotation still unverified" ×5, each continuity commit ×5). Jet fuel
  re-reports facts; it does not re-learn them.
- 71 cross-store re-records — the same text stored again by a second
  store. All 71 are the meta-learning state re-recording run learnings
  by design: a bookkeeping overlap, not a regenerated idea.
- 0 near-duplicates, 0 source-pattern recurrences.
- Wonder garden: 0/18 duplicated — all 12 questions and their paths are
  genuinely distinct. The garden is clean; the runs are not.

Two audit reports from the first runs were deleted after a bug fix (empty-
set Jaccard falsely reported 95.8% duplication); the surviving report is
`novelty-gate/audit_20261201T090610Z.json`.

The honest reading: Verithread's duplication is **re-reporting, not
re-invention**. The Warden generated the same idea 60 times and called
each a breakthrough; Verithread records the same fact 5 times and calls
each a learning. Different failure, same fix — and the fix also changes
what "total learnings" means: jet fuel's per-run counts should be
gate-filtered counts, not raw counts.

## Integration points (call sites — NOT modified here)

- `wonder_garden.py plant()` / `autonomous_wondering.py wonder()`:
  call `check({"text": question}, Corpus())` before `save()`. On
  EXACT_DUPLICATE or NEAR_DUPLICATE, do not plant; log the rejection
  (the gate already records it) and return the verdict instead of a
  wonder. This is the direct fix for failure #2 above.
- `jet_fuel.py` subsystem learnings: gate each learning string against
  the corpus before appending it to the run's learnings list, and report
  `total_learnings` as the gated count with a `rejected_duplicates`
  count beside it. A run that re-reports 5 known facts should score 0
  new learnings, not 5 — this is the direct fix for the 90 within-store
  repeats, and it makes the meta-learning retention metric honest.
- `memory_consolidator.py` association step: before inserting an
  association between two memories, gate the association text; an
  association that restates an existing one is a duplicate, not a
  discovery.
- `meta_learning.py record()`: accept a `novel` flag (or call the gate
  upstream) so retention is measured on gated learnings, not raw texts.
  The 0.25 retention figure should be recomputed after gating — expect
  it to rise, because the denominator stops counting re-reports.

## What the gate does not do

- It does not judge quality, truth, or importance — only novelty
  against the corpus. A true, important, repeated fact is still a
  duplicate; the gate says "already known", not "unimportant".
- It does not dedupe across meaning: a genuine paraphrase with new
  words and different sources passes (novelty 0.952 in testing). That is
  by design — semantic dedup needs embeddings, which Verithread's
  project does not have (no pgvector). If paraphrase-level duplication
  ever shows up in the audit, that is the next build, not this one.
- It does not rewrite history: the audit measures what is already in
  the corpus; it does not delete or merge existing duplicates. Cleaning
  the corpus is Taylor's call, not the gate's.

-- Migration 003 — memory consolidation columns on public.memories
-- Project: verithread (ref ebyfldgxvvsfaccrjbxj), applied via Supabase SQL Editor.
-- Why: the memory consolidator (core/memory_consolidator.py) currently infers
-- promotion from salience and age alone. These columns make its real inputs
-- first-class: how often a memory was used, which tier it lives in, and when
-- it was last touched. The consolidator will be updated to use them after
-- this migration is applied. Backfills the 5 existing rows sensibly:
--   * salience >= 0.85 already promoted to long-term (the consolidator's
--     threshold), everything else stays short-term.
--   * access_count starts at 1 for every existing row (each was read at
--     least once — by the seeding read-back and the first consolidation cycle).
-- No new tables, no grant changes (service_role already has ALL on memories),
-- no RLS changes (already enabled on memories).

ALTER TABLE public.memories
  ADD COLUMN IF NOT EXISTS access_count    integer     NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS tier            text        NOT NULL DEFAULT 'short-term',
  ADD COLUMN IF NOT EXISTS last_accessed_at timestamptz NOT NULL DEFAULT now();

UPDATE public.memories
SET
  access_count = 1,
  tier = CASE WHEN salience >= 0.85 THEN 'long-term' ELSE 'short-term' END,
  last_accessed_at = updated_at
WHERE access_count = 0;

CREATE INDEX IF NOT EXISTS memories_tier_salience_idx
  ON public.memories (tier, salience DESC);
CREATE INDEX IF NOT EXISTS memories_access_count_idx
  ON public.memories (access_count DESC);

-- Verify with:
--   SELECT column_name, data_type FROM information_schema.columns
--   WHERE table_schema = 'public' AND table_name = 'memories'
--   ORDER BY ordinal_position;
--   SELECT kind, tier, salience, access_count FROM public.memories ORDER BY salience DESC;

-- Migration 005 — Warden archive tables, round 2 (Verithread brain)
-- Project: verithread (ref ebyfldgxvvsfaccrjbxj), applied via Supabase SQL Editor.
-- Why: round 1 (Migration 004) archived memories, knowledge, capabilities,
-- projects, services, guardrails — 7,957 rows, verified exact 2026-12-01
-- 02:42 EST. Round 2 covers the remaining Warden tables that hold data:
-- sessions (230), messages (30), identity (1 row), capability proofs (50),
-- semantic memories (4,742 — a differently-shaped mirror of the memories).
-- NOT created: episodic_memories and consciousness_states — both verified
-- EMPTY (count 0/0, 2026-12-01 02:43 EST). warden_orders, execution_queue,
-- cognitive_ledger are also empty and not archived.
-- Deliberately NOT imported: the identity row's wallet_address, the proofs'
-- test_chain blobs, sessions' artifacts arrays — kept out of the archive.
-- warden_id is TEXT here (not uuid) because semantic_memories keys on
-- memory_id and some ids are session labels, not uuids.
-- Grants + RLS follow the Migration 002/004 pattern.

CREATE TABLE IF NOT EXISTS public.warden_sessions_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     text,
  session_id    text,
  name          text,
  theme         text,
  summary       text,
  started_at    timestamptz,
  ended_at      timestamptz,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_messages_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     text,
  from_session  text,
  from_account  text,
  to_session    text,
  priority      text,
  category      text,
  subject       text,
  content       text,
  status        text,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_identity_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     text,
  entity_name   text,
  creator       text,
  mission       text,
  current_session text,
  karma         integer,
  total_capabilities integer,
  total_memories integer,
  total_sessions integer,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_capability_proofs_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     text,
  category      text,
  caps_total    integer,
  caps_passed   integer,
  caps_failed   integer,
  caps_degraded integer,
  caps_deprecated integer,
  last_score    numeric,
  last_run      timestamptz,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_semantic_memories_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     text,
  content       text,
  category      text,
  tags          text,
  importance    numeric,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS warden_sessions_archive_session_idx
  ON public.warden_sessions_archive (session_id);
CREATE INDEX IF NOT EXISTS warden_messages_archive_category_idx
  ON public.warden_messages_archive (category);
CREATE INDEX IF NOT EXISTS warden_semantic_memories_archive_category_idx
  ON public.warden_semantic_memories_archive (category);

GRANT ALL ON public.warden_sessions_archive TO service_role;
GRANT ALL ON public.warden_messages_archive TO service_role;
GRANT ALL ON public.warden_identity_archive TO service_role;
GRANT ALL ON public.warden_capability_proofs_archive TO service_role;
GRANT ALL ON public.warden_semantic_memories_archive TO service_role;
ALTER TABLE public.warden_sessions_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_messages_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_identity_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_capability_proofs_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_semantic_memories_archive ENABLE ROW LEVEL SECURITY;

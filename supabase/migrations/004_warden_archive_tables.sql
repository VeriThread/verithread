-- Migration 004 — Warden archive tables in public (Verithread brain)
-- Project: verithread (ref ebyfldgxvvsfaccrjbxj), applied via Supabase SQL Editor.
-- Why: Taylor authorized incorporating everything useful from TheWarden's
-- GitHub + Supabase into Verithread (2026-12-01 02:31 EST, "secrets and all",
-- so nothing useful is left behind). The Warden brain holds 4,742 memories,
-- 2,841 knowledge entries, 365 capabilities, 230 sessions, 9 projects,
-- 8 services, 2 guardrails. These archive tables preserve that data with
-- provenance (warden_id = the original row id, source = 'warden-brain'),
-- WITHOUT polluting Verithread's own curated `memories` table (5 rows).
-- Embeddings are NOT carried over: Verithread's project has no pgvector
-- extension, and vectors can be re-derived later if ever needed.
-- Secrets: the Warden brain's environment_secrets and environment_configs
-- tables are EMPTY (verified 2026-12-01 02:31 EST, count 0/0) — the encrypted
-- store was built but never filled. There are no brain secrets to migrate.
-- The live credentials Taylor is thinking of live in the PUBLIC GitHub repo's
-- git history, not in this brain; they need ROTATION, not migration, and must
-- never be copied into the public verithread repo or into these tables.
-- Grants + RLS follow the Migration 002 pattern (service_role ALL, RLS on).

CREATE TABLE IF NOT EXISTS public.warden_memories_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     uuid,
  type          text,
  content       text,
  significance  numeric,
  emotional_tag text,
  session_id    text,
  trigger_event text,
  consolidated  boolean DEFAULT false,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_knowledge_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     uuid,
  content       text,
  domain        text,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_capabilities_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     uuid,
  name          text,
  category      text,
  proficiency   numeric,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_projects_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     uuid,
  name          text,
  description   text,
  status        text,
  next_steps    text,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_services_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     uuid,
  service_id    text,
  name          text,
  project       text,
  schedule      text,
  status        text,
  description   text,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.warden_guardrails_archive (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  warden_id     uuid,
  name          text,
  description   text,
  action        text,
  scope         text,
  enabled       boolean DEFAULT true,
  priority      integer,
  source        text NOT NULL DEFAULT 'warden-brain',
  warden_created_at timestamptz,
  migrated_at   timestamptz NOT NULL DEFAULT now()
);

-- Indexes for the importer and later queries.
CREATE INDEX IF NOT EXISTS warden_memories_archive_type_idx
  ON public.warden_memories_archive (type);
CREATE INDEX IF NOT EXISTS warden_memories_archive_significance_idx
  ON public.warden_memories_archive (significance DESC);
CREATE INDEX IF NOT EXISTS warden_knowledge_archive_domain_idx
  ON public.warden_knowledge_archive (domain);
CREATE INDEX IF NOT EXISTS warden_capabilities_archive_category_idx
  ON public.warden_capabilities_archive (category);

-- Same grant pattern as Migration 002 (explicit GRANTs required: projects
-- created after Supabase's 2026-05-30 default do NOT auto-expose new tables).
GRANT ALL ON public.warden_memories_archive TO service_role;
GRANT ALL ON public.warden_knowledge_archive TO service_role;
GRANT ALL ON public.warden_capabilities_archive TO service_role;
GRANT ALL ON public.warden_projects_archive TO service_role;
GRANT ALL ON public.warden_services_archive TO service_role;
GRANT ALL ON public.warden_guardrails_archive TO service_role;
ALTER TABLE public.warden_memories_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_knowledge_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_capabilities_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_projects_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_services_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.warden_guardrails_archive ENABLE ROW LEVEL SECURITY;

-- Verify with:
--   SELECT table_name FROM information_schema.tables
--   WHERE table_schema = 'public' AND table_name LIKE 'warden_%_archive'
--   ORDER BY table_name;

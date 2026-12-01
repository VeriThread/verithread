-- Migration 002 — Verithread brain tables: memories, skills, connections, goals
-- Project: verithread (ref ebyfldgxvvsfaccrjbxj), applied via Supabase SQL Editor.
-- Pattern follows Migration 001 and the grant fix of 2026-12-01 00:46 EST:
--   * explicit GRANTs to service_role (new tables are NOT auto-exposed to the
--     Data API, even for service_role — the 42501 lesson from 2026-12-01).
--   * RLS enabled on every table; service_role bypasses RLS by design, so
--     no policies are needed for the brain's own server-side access.
--   * Pointer rule (blueprint): every row points back to GitHub
--     (source_repo / source_path / source_commit).
-- Run this whole file once in the SQL Editor, then verify with:
--   SELECT table_name FROM information_schema.tables
--   WHERE table_schema = 'public' AND table_name IN
--   ('memories','skills','connections','goals');

-- ============ memories ============
CREATE TABLE IF NOT EXISTS public.memories (
  id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  kind          text        NOT NULL,              -- fact | preference | decision | commitment | learning
  title         text        NOT NULL,
  body          text        NOT NULL DEFAULT '',
  salience      real        NOT NULL DEFAULT 0.5,  -- 0..1, how much it matters
  source_repo   text,                              -- e.g. 'VeriThread/verithread'
  source_path   text,                              -- e.g. 'docs/continuity-2026-12-01.md'
  source_commit text,                              -- commit hash the fact was saved in
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS memories_kind_salience_idx
  ON public.memories (kind, salience DESC);

-- ============ skills ============
CREATE TABLE IF NOT EXISTS public.skills (
  id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text        NOT NULL UNIQUE,       -- e.g. 'jet-fuel'
  description   text        NOT NULL DEFAULT '',
  kind          text        NOT NULL DEFAULT 'runner', -- runner | tool | playbook
  status        text        NOT NULL DEFAULT 'active', -- active | retired
  source_repo   text,
  source_path   text,
  source_commit text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

-- ============ connections ============
CREATE TABLE IF NOT EXISTS public.connections (
  id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  name          text        NOT NULL,              -- e.g. 'github-verithread'
  kind          text        NOT NULL,              -- service | account | person | repo
  details       jsonb       NOT NULL DEFAULT '{}'::jsonb, -- non-secret config only, NEVER keys
  source_repo   text,
  source_path   text,
  source_commit text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS connections_kind_idx
  ON public.connections (kind);

-- ============ goals ============
CREATE TABLE IF NOT EXISTS public.goals (
  id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text        NOT NULL UNIQUE,       -- e.g. 'nightly-sync'
  title         text        NOT NULL,
  description   text        NOT NULL DEFAULT '',
  status        text        NOT NULL DEFAULT 'active', -- active | done | paused
  target_date   date,
  source_repo   text,
  source_path   text,
  source_commit text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

-- ============ grants (service_role only, server-side brain access) ============
GRANT ALL ON TABLE
  public.memories, public.skills, public.connections, public.goals
  TO service_role;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT ALL ON TABLES TO service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO service_role;

-- ============ RLS on (service_role bypasses; no anon access) ============
ALTER TABLE public.memories     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.skills       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.connections  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.goals        ENABLE ROW LEVEL SECURITY;

-- ============ updated_at maintenance ============
CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS memories_set_updated_at ON public.memories;
CREATE TRIGGER memories_set_updated_at
  BEFORE UPDATE ON public.memories
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();
DROP TRIGGER IF EXISTS skills_set_updated_at ON public.skills;
CREATE TRIGGER skills_set_updated_at
  BEFORE UPDATE ON public.skills
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();
DROP TRIGGER IF EXISTS connections_set_updated_at ON public.connections;
CREATE TRIGGER connections_set_updated_at
  BEFORE UPDATE ON public.connections
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();
DROP TRIGGER IF EXISTS goals_set_updated_at ON public.goals;
CREATE TRIGGER goals_set_updated_at
  BEFORE UPDATE ON public.goals
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

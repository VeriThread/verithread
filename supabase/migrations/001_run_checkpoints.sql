-- run_checkpoints: idempotent run ledger for the entity's scheduled jobs.
--
-- Status: DRAFT. Not applied anywhere. Written 2026-11-30 from Muse's
-- draft schema plus Gemini's refinements (partial unique index, atomic
-- claim, stale-heartbeat reclaim, two-phase commit order).
--
-- Target: the entity's own Supabase project, once it exists. Do NOT apply
-- to the Warden brain project -- that is Taylor's, and this ledger belongs
-- to the entity's own loop.
--
-- Design invariants:
--   1. Every external mutation the job makes is tagged with run_id.
--   2. A run starts from the cursor of the latest COMPLETED row only.
--   3. External writes land first; the checkpoint flips to 'completed'
--      with cursor_out as the final step. If the VM dies between them,
--      the retry detects the already-committed work by run_id and closes
--      the checkpoint cleanly instead of duplicating it.
--
-- RLS note: enable RLS on this table and scope policies to the job's
-- database role when the project is created. A service_role key bypasses
-- RLS entirely, so prefer a dedicated role for the scheduled jobs.

create table if not exists run_checkpoints (
  run_id uuid primary key default gen_random_uuid(),
  job_name text not null,
  idempotency_key text not null,
  attempt_number int not null default 1,
  superseded_by uuid references run_checkpoints(run_id),
  status text not null default 'running'
    check (status in ('running', 'completed', 'failed', 'superseded')),
  started_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  finished_at timestamptz,
  heartbeat_at timestamptz not null default now(),
  cursor_in jsonb not null default '{}'::jsonb,
  cursor_out jsonb,
  summary jsonb not null default '{}'::jsonb,
  error text
);

-- Only one live-or-done claim per window. A superseded or failed row
-- frees the key, so a catch-up run can reclaim the same window after
-- the stale run is flipped to 'superseded'.
create unique index if not exists uniq_active_or_done_key
  on run_checkpoints (idempotency_key)
  where status in ('running', 'completed');

-- Startup lookup: latest completed row for a job.
create index if not exists idx_latest_completed
  on run_checkpoints (job_name, finished_at desc)
  where status = 'completed';

-- Claim a run window atomically. Returns the run_id if this caller won
-- the claim, or null when a live or completed claim already holds it.
-- Single statement: no check-then-insert race between two triggers.
create or replace function claim_run(
  p_job_name text,
  p_idempotency_key text,
  p_cursor_in jsonb default '{}'::jsonb
) returns uuid language plpgsql as $$
declare
  v_run_id uuid;
begin
  insert into run_checkpoints (job_name, idempotency_key, cursor_in)
  values (p_job_name, p_idempotency_key, p_cursor_in)
  on conflict (idempotency_key)
    where status in ('running', 'completed')
    do nothing
  returning run_id into v_run_id;
  return v_run_id;
end;
$$;

-- Reclaim a stale window: flip the dead running row to 'superseded' and
-- claim a new attempt under the same idempotency key, chaining the two
-- rows via superseded_by / attempt_number. Returns the new run_id, or
-- null when the old run is still alive (fresh heartbeat) or the window
-- is already completed.
create or replace function reclaim_stale_run(
  p_idempotency_key text,
  p_stale_after interval default interval '5 minutes',
  p_cursor_in jsonb default '{}'::jsonb
) returns uuid language plpgsql as $$
declare
  v_old uuid;
  v_job text;
  v_attempt int;
  v_new uuid;
begin
  update run_checkpoints
     set status = 'superseded',
         updated_at = now(),
         finished_at = now()
   where idempotency_key = p_idempotency_key
     and status = 'running'
     and heartbeat_at < now() - p_stale_after
  returning run_id, job_name, attempt_number
       into v_old, v_job, v_attempt;

  if v_old is null then
    return null;
  end if;

  insert into run_checkpoints
    (job_name, idempotency_key, attempt_number, cursor_in)
  values (v_job, p_idempotency_key, v_attempt + 1, p_cursor_in)
  returning run_id into v_new;

  update run_checkpoints
     set superseded_by = v_new
   where run_id = v_old;

  return v_new;
end;
$$;

-- Refresh the heartbeat during a long run. A running row whose heartbeat
-- goes stale past the reclaim threshold is treated as dead.
create or replace function heartbeat_run(p_run_id uuid)
returns void language sql as $$
  update run_checkpoints
     set heartbeat_at = now(),
         updated_at = now()
   where run_id = p_run_id
     and status = 'running';
$$;

-- Mark a run complete. Call this LAST, after all external writes land,
-- with the cursor the next run should start from.
create or replace function finish_run(
  p_run_id uuid,
  p_cursor_out jsonb,
  p_summary jsonb default '{}'::jsonb
) returns void language plpgsql as $$
begin
  update run_checkpoints
     set status = 'completed',
         cursor_out = p_cursor_out,
         summary = p_summary,
         finished_at = now(),
         updated_at = now(),
         heartbeat_at = now()
   where run_id = p_run_id
     and status = 'running';
end;
$$;

-- Mark a run failed, keeping the error for the post-mortem. A failed row
-- frees the idempotency key (see partial unique index), so the window
-- can be retried.
create or replace function fail_run(
  p_run_id uuid,
  p_error text
) returns void language plpgsql as $$
begin
  update run_checkpoints
     set status = 'failed',
         error = p_error,
         finished_at = now(),
         updated_at = now(),
         heartbeat_at = now()
   where run_id = p_run_id
     and status = 'running';
end;
$$;

-- Latest committed cursor for a job. Null when the job has never
-- completed a run. Every run starts from this, never from a 'running'
-- row.
create or replace function latest_completed_cursor(p_job_name text)
returns jsonb language sql stable as $$
  select cursor_out
    from run_checkpoints
   where job_name = p_job_name
     and status = 'completed'
   order by finished_at desc
   limit 1;
$$;

#!/usr/bin/env python3
"""Warden -> Verithread archive importer (one-way, batched, resumable).

Reads the Warden brain (Supabase project pxbjuhtnmvfywbwmdkdr) with the
credential from the registered connection custom.warden-supabase,
applied as a surrogate by dynamic_credentials — the key is never read
from stdin, never written to disk, memory, or logs — and inserts rows
into Verithread's Migration 004/005 archive tables via the
custom.supabase helper (whose credential is injected by the connector).

Rules:
- Provenance preserved: every archive row carries warden_id (the original
  row id) and source='warden-brain'. Verithread's own curated `memories`
  table is never touched.
- Embeddings, generated tsvector columns, wallet addresses, test-chain
  blobs and metadata arrays are NOT carried over.
- Idempotent: existing warden_ids are fetched first (fully paginated —
  PostgREST caps a single response at 1000 rows) and skipped, so a re-run
  resumes instead of duplicating.
- Pagination orders by the id column (a stable total order). Ordering by
  created_at caused 39 duplicate reads / 39 missed memories in round 1
  (found by a full id-set diff and repaired 2026-12-01 02:42 EST); the
  importer now diffs id sets after every run.
- Never reads environment_secrets / environment_configs values — those
  tables are empty anyway (verified 2026-12-01 02:31 EST, count 0/0).

Usage:
    python3 warden_importer.py [--dry-run]
    [--tables memories,knowledge,capabilities,projects,services,guardrails,sessions,messages,identity,proofs,semantic]

    The Warden credential comes from the registered connection
    custom.warden-supabase (Secure Vault); no key on stdin, no key file.
"""
import json
import os
import subprocess
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request

WARDEN_BASE = "https://pxbjuhtnmvfywbwmdkdr.supabase.co/rest/v1/"
WARDEN_HOST = "pxbjuhtnmvfywbwmdkdr.supabase.co"
VERITHREAD_BASE = "https://ebyfldgxvvsfaccrjbxj.supabase.co/rest/v1/"
HELPER = os.path.expanduser("~/workspace/custom-connectors/custom.supabase/bin/supabase.py")
STATE_PATH = os.path.expanduser("~/workspace/verithread-core/import/state.json")
REPORT_DIR = os.path.expanduser("~/workspace/verithread-core/import/reports")
BATCH = 100

# key: source table, archive table, columns to select, id column, mapper
TABLES = {
    "memories": {
        "source": "warden_memories", "archive": "warden_memories_archive",
        "select": "id,type,content,significance,emotional_tag,session_id,trigger_event,consolidated,created_at",
        "id_col": "id",
    },
    "knowledge": {
        "source": "warden_knowledge", "archive": "warden_knowledge_archive",
        "select": "id,domain,key,value,session_id,updated_at",
        "id_col": "id",
    },
    "capabilities": {
        "source": "warden_capabilities", "archive": "warden_capabilities_archive",
        "select": "id,capability,category,proficiency,last_verified,last_used",
        "id_col": "id",
    },
    "projects": {
        "source": "warden_projects", "archive": "warden_projects_archive",
        "select": "id,name,description,status,next_steps,created_at",
        "id_col": "id",
    },
    "services": {
        "source": "warden_services", "archive": "warden_services_archive",
        "select": "id,service_id,name,project,schedule,status,description,deployed_at",
        "id_col": "id",
    },
    "guardrails": {
        "source": "guardrail_policies", "archive": "warden_guardrails_archive",
        "select": "id,name,description,action,scope,enabled,priority,created_at",
        "id_col": "id",
    },
    "sessions": {
        "source": "warden_sessions", "archive": "warden_sessions_archive",
        "select": "id,session_id,name,theme,summary,started_at,ended_at",
        "id_col": "id",
    },
    "messages": {
        "source": "warden_messages", "archive": "warden_messages_archive",
        "select": "id,from_session,from_account,to_session,priority,category,subject,content,status,created_at",
        "id_col": "id",
    },
    "identity": {
        "source": "warden_identity", "archive": "warden_identity_archive",
        "select": "id,entity_name,creator,mission,current_session,karma,total_capabilities,total_memories,total_sessions,updated_at",
        "id_col": "id",
    },
    "proofs": {
        "source": "warden_capability_proofs", "archive": "warden_capability_proofs_archive",
        "select": "id,category,caps_total,caps_passed,caps_failed,caps_degraded,caps_deprecated,last_score,last_run,created_at",
        "id_col": "id",
    },
    "semantic": {
        "source": "semantic_memories", "archive": "warden_semantic_memories_archive",
        "select": "memory_id,content,category,tags,importance,created_at",
        "id_col": "memory_id",
    },
}


def warden_get(token, path):
    req = urllib.request.Request(WARDEN_BASE + path,
                                 headers={"Accept": "application/json"})
    add_surrogate_to_request(req, "custom.warden-supabase",
                             allowed_hosts=[WARDEN_HOST])
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def warden_count(token, table, id_col):
    req = urllib.request.Request(
        WARDEN_BASE + f"{table}?select={id_col}&limit=0",
        headers={"Accept": "application/json", "Prefer": "count=exact"},
    )
    add_surrogate_to_request(req, "custom.warden-supabase",
                             allowed_hosts=[WARDEN_HOST])
    with urllib.request.urlopen(req, timeout=30) as resp:
        return int(resp.headers.get("Content-Range", "*/0").split("/")[-1])


def verithread_get(path):
    req = urllib.request.Request(VERITHREAD_BASE + path,
                                 headers={"Accept": "application/json"})
    add_surrogate_to_request(req, "custom.supabase",
                             allowed_hosts=["ebyfldgxvvsfaccrjbxj.supabase.co"])
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def helper_insert(table, rows):
    proc = subprocess.run(
        ["python3", HELPER, "insert", table],
        input=json.dumps(rows).encode(),
        capture_output=True, timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"helper insert into {table} failed: "
                           f"{proc.stderr.decode()[:500]}")
    return json.loads(proc.stdout.decode() or "[]")


def existing_ids(table):
    """All warden_ids already in an archive table, fully paginated."""
    ids = set()
    offset = 0
    while True:
        rows = verithread_get(f"/{table}?select=warden_id&limit=1000&offset={offset}")
        if not rows:
            break
        ids.update(r["warden_id"] for r in rows if r.get("warden_id"))
        offset += len(rows)
        if len(rows) < 1000:
            break
    return ids


def source_ids(token, table, id_col):
    ids = set()
    offset = 0
    while True:
        rows = warden_get(token, f"{table}?select={id_col}&limit=1000&offset={offset}")
        if not rows:
            break
        ids.update(r[id_col] for r in rows)
        offset += len(rows)
        if len(rows) < 1000:
            break
    return ids


def map_row(kind, row):
    if kind == "memories":
        return {
            "warden_id": row["id"], "type": row.get("type"),
            "content": row.get("content"), "significance": row.get("significance"),
            "emotional_tag": row.get("emotional_tag"),
            "session_id": row.get("session_id"),
            "trigger_event": row.get("trigger_event"),
            "consolidated": bool(row.get("consolidated")),
            "warden_created_at": row.get("created_at"),
        }
    if kind == "knowledge":
        value = row.get("value")
        if isinstance(value, (dict, list)):
            content = (row.get("key") or "") + "\n" + json.dumps(value, indent=2)
        else:
            content = str(value) if value is not None else None
        return {
            "warden_id": row["id"], "content": content,
            "domain": row.get("domain"),
            "warden_created_at": row.get("updated_at"),
        }
    if kind == "capabilities":
        return {
            "warden_id": row["id"], "name": row.get("capability"),
            "category": row.get("category"),
            "proficiency": row.get("proficiency"),
            "warden_created_at": row.get("last_verified") or row.get("last_used"),
        }
    if kind == "projects":
        steps = row.get("next_steps")
        if isinstance(steps, list):
            steps = "\n".join(str(s) for s in steps)
        return {
            "warden_id": row["id"], "name": row.get("name"),
            "description": row.get("description"), "status": row.get("status"),
            "next_steps": steps, "warden_created_at": row.get("created_at"),
        }
    if kind == "services":
        return {
            "warden_id": row["id"], "service_id": row.get("service_id"),
            "name": row.get("name"), "project": row.get("project"),
            "schedule": row.get("schedule"), "status": row.get("status"),
            "description": row.get("description"),
            "warden_created_at": row.get("deployed_at"),
        }
    if kind == "guardrails":
        return {
            "warden_id": row["id"], "name": row.get("name"),
            "description": row.get("description"), "action": row.get("action"),
            "scope": row.get("scope"), "enabled": bool(row.get("enabled")),
            "priority": row.get("priority"),
            "warden_created_at": row.get("created_at"),
        }
    if kind == "sessions":
        return {
            "warden_id": row["id"], "session_id": row.get("session_id"),
            "name": row.get("name"), "theme": row.get("theme"),
            "summary": row.get("summary"),
            "started_at": row.get("started_at"), "ended_at": row.get("ended_at"),
            "warden_created_at": row.get("started_at") or row.get("ended_at"),
        }
    if kind == "messages":
        return {
            "warden_id": row["id"], "from_session": row.get("from_session"),
            "from_account": row.get("from_account"),
            "to_session": row.get("to_session"), "priority": row.get("priority"),
            "category": row.get("category"), "subject": row.get("subject"),
            "content": row.get("content"), "status": row.get("status"),
            "warden_created_at": row.get("created_at"),
        }
    if kind == "identity":
        # wallet_address deliberately excluded.
        return {
            "warden_id": row["id"], "entity_name": row.get("entity_name"),
            "creator": row.get("creator"), "mission": row.get("mission"),
            "current_session": row.get("current_session"),
            "karma": row.get("karma"),
            "total_capabilities": row.get("total_capabilities"),
            "total_memories": row.get("total_memories"),
            "total_sessions": row.get("total_sessions"),
            "warden_created_at": row.get("updated_at"),
        }
    if kind == "proofs":
        return {
            "warden_id": row["id"], "category": row.get("category"),
            "caps_total": row.get("caps_total"),
            "caps_passed": row.get("caps_passed"),
            "caps_failed": row.get("caps_failed"),
            "caps_degraded": row.get("caps_degraded"),
            "caps_deprecated": row.get("caps_deprecated"),
            "last_score": row.get("last_score"),
            "last_run": row.get("last_run"),
            "warden_created_at": row.get("created_at"),
        }
    if kind == "semantic":
        tags = row.get("tags")
        if isinstance(tags, list):
            tags = ", ".join(str(t) for t in tags)
        elif tags is not None:
            tags = str(tags)
        return {
            "warden_id": row["memory_id"], "content": row.get("content"),
            "category": row.get("category"), "tags": tags,
            "importance": row.get("importance"),
            "warden_created_at": row.get("created_at"),
        }
    raise ValueError(kind)


def main():
    dry = "--dry-run" in sys.argv
    only = None
    for a in sys.argv[1:]:
        if a.startswith("--tables="):
            only = a.split("=", 1)[1].split(",")
    token = None  # credential comes from the custom.warden-supabase
    # connection via add_surrogate_to_request; nothing on stdin.

    os.makedirs(REPORT_DIR, exist_ok=True)
    state = {}
    if os.path.exists(STATE_PATH):
        state = json.load(open(STATE_PATH))
    summary = {}
    started = datetime.now(timezone.utc).isoformat()

    for kind, spec in TABLES.items():
        if only and kind not in only:
            continue
        total = warden_count(token, spec["source"], spec["id_col"])
        already = existing_ids(spec["archive"])
        imported = skipped = 0
        offset = 0
        while offset < total:
            rows = warden_get(
                token,
                f"{spec['source']}?select={spec['select']}"
                f"&order={spec['id_col']}&limit={BATCH}&offset={offset}",
            )
            if not rows:
                break
            batch = [map_row(kind, r) for r in rows
                     if str(r[spec["id_col"]]) not in {str(x) for x in already}]
            skipped += len(rows) - len(batch)
            if batch and not dry:
                helper_insert(spec["archive"], batch)
                imported += len(batch)
                already.update(r["warden_id"] for r in batch)
            elif batch:
                imported += len(batch)
            offset += len(rows)
            print(f"  {kind}: {offset}/{total} read, {imported} imported, "
                  f"{skipped} already present", flush=True)
        # Full id-set diff: the honest check (round 1 missed 39 this way).
        src = source_ids(token, spec["source"], spec["id_col"])
        arch = existing_ids(spec["archive"])
        missing = sorted(src - {str(x) for x in arch})
        summary[kind] = {"source_total": total, "imported": imported,
                         "skipped_existing": skipped,
                         "archive_now": len(arch), "missing_after_run": len(missing)}
        state[kind] = {"last_run": started, **summary[kind]}
        print(f"{kind}: DONE — source {total}, imported {imported}, "
              f"skipped {skipped}, archive holds {len(arch)}, "
              f"missing {len(missing)}")

    if not dry:
        json.dump(state, open(STATE_PATH, "w"), indent=2)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        report = {"started": started,
                  "finished": datetime.now(timezone.utc).isoformat(),
                  "dry_run": False, "tables": summary}
        json.dump(report, open(f"{REPORT_DIR}/import_{stamp}.json", "w"), indent=2)
        print(json.dumps(report, indent=2))
    else:
        print("DRY RUN — nothing inserted.")
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

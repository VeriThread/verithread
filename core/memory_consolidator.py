#!/usr/bin/env python3
"""Verithread memory consolidator — sleep-like processing for the brain.

Runs consolidation cycles over the Supabase `memories` table:
  * reinforce high-salience memories, with diminishing returns
    (boost shrinks as salience approaches 1.0);
  * promote memories that reach the long-term threshold (salience >= 0.85)
    or that get used a lot (access_count >= 3) — promotion writes the
    `tier` column (Migration 003), it is not just a report label;
  * reinforce high-salience memories, with diminishing returns, and count
    every touch: access_count +1 and last_accessed_at = now on each cycle;
  * build associations between memories (semantic / temporal / causal /
    emotional) from keyword overlap, recorded as new memory rows of kind
    "association" naming both linked memories;
  * soft-prune low-relevance stale memories (salience < 0.5, older than
    7 days) by lowering salience toward 0.2. NEVER prune a memory with
    salience >= 0.8, and NEVER delete a row — deletion is Taylor's call.

Original Python, written from the consolidation concept. Plain stdlib only.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

HELPER = os.path.expanduser(
    "~/workspace/custom-connectors/custom.supabase/bin/supabase.py")
OUT_DIR = os.path.expanduser("~/workspace/verithread-core/consolidation")

LONG_TERM = 0.85        # salience at/above this is long-term (promoted)
PROMOTE_ACCESSES = 3    # or this many touches promotes a memory, any salience
REINFORCE_MIN = 0.7     # only reinforce memories this salient or higher
REINFORCE_STEP = 0.05   # base boost, scaled by (1 - salience): diminishing returns
PRUNE_MAX = 0.5         # only consider pruning below this salience
PRUNE_FLOOR = 0.2       # soft-pruned memories bottom out here
PRUNE_AGE_DAYS = 7
ASSOC_MIN_SHARED = 2    # keywords in common to link two memories

STOPWORDS = set("""a an the and or of to in on for with is are was were be been
it its this that these those as at by from not no do does did will would
can could should have has had i you he she we they me him her us them my
your his our their so if then than too very just about into over after
before when what which who whom how why all any both each few more most
other some such only own same s t don ll re ve d m""".split())

TIME_WORDS = {"tonight", "today", "yesterday", "tomorrow", "night", "morning",
              "december", "2026", "2025", "week", "month", "later", "first"}
CAUSAL_WORDS = {"because", "so", "leads", "flipped", "therefore", "hence",
                "result", "caused", "means", "lets"}
EMOTION_WORDS = {"trust", "pact", "excited", "judgment", "free", "proud",
                 "love", "fear", "hope", "weight"}


def run_helper(*args, stdin_obj=None):
    cmd = ["python3", HELPER, *args]
    data = json.dumps(stdin_obj).encode() if stdin_obj is not None else None
    proc = subprocess.run(cmd, input=data, capture_output=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(
            f"supabase helper {' '.join(args)} failed: "
            f"{proc.stderr.decode(errors='replace')[:300]}")
    return json.loads(proc.stdout.decode() or "[]")


def fetch_memories():
    return run_helper("read", "memories", "--limit", "100")


def update_row(mem_id, fields):
    run_helper("update", "memories", "id", mem_id, stdin_obj=fields)


def touch(mem_id, access_count):
    """Count one use: access_count +1, last_accessed_at = now."""
    update_row(mem_id, {
        "access_count": (access_count or 0) + 1,
        "last_accessed_at": datetime.now(timezone.utc).isoformat(),
    })


def update_salience(mem_id, salience):
    update_row(mem_id, {"salience": round(salience, 3)})


def insert_association(mem_a, mem_b, assoc_type, shared):
    body = (
        f"Association ({assoc_type}) between two memories:\n"
        f"- {mem_a['id']} '{mem_a['title']}' (salience {mem_a['salience']})\n"
        f"- {mem_b['id']} '{mem_b['title']}' (salience {mem_b['salience']})\n"
        f"Shared keywords: {', '.join(sorted(shared))}"
    )
    return run_helper("insert", "memories", stdin_obj={
        "kind": "association",
        "title": f"Association: {mem_a['title'][:40]} <-> {mem_b['title'][:40]}",
        "body": body,
        "salience": round((mem_a["salience"] + mem_b["salience"]) / 2 * 0.8, 3),
        "source_repo": mem_a.get("source_repo"),
        "source_path": mem_a.get("source_path"),
        "source_commit": mem_a.get("source_commit"),
    })


def tokens(text):
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def age_days(mem):
    # Staleness is time since last use, not since creation (Migration 003).
    stamp = mem.get("last_accessed_at") or mem["created_at"]
    seen = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - seen).total_seconds() / 86400


def assoc_type(mem_a, mem_b, shared):
    toks = tokens(mem_a["title"] + " " + mem_a["body"]) | \
        tokens(mem_b["title"] + " " + mem_b["body"])
    if toks & TIME_WORDS:
        return "temporal"
    if toks & CAUSAL_WORDS:
        return "causal"
    if toks & EMOTION_WORDS:
        return "emotional"
    return "semantic"


def existing_links(associations):
    """Set of frozensets of the two memory ids already linked."""
    links = set()
    for row in associations:
        ids = re.findall(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            row.get("body", ""))
        if len(ids) >= 2:
            links.add(frozenset(ids[:2]))
    return links


def run_cycle():
    memories = fetch_memories()
    base = [m for m in memories if m["kind"] != "association"]
    assocs = [m for m in memories if m["kind"] == "association"]
    links = existing_links(assocs)

    report = {
        "cycle_id": "cycle_" + datetime.now(timezone.utc).strftime(
            "%Y%m%dT%H%M%SZ"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "memories_seen": len(base),
        "promoted": [],
        "reinforced": [],
        "associated": [],
        "pruned": [],
        "skipped": [],
    }

    # Reinforce high-salience memories (diminishing returns), count the
    # touch, and promote any that reach the long-term threshold — by
    # salience, or by being used a lot (access_count >= 3).
    for mem in base:
        sal = mem["salience"]
        accesses = mem.get("access_count") or 0
        tier = mem.get("tier") or "short-term"
        touched = False
        if sal >= REINFORCE_MIN:
            boost = REINFORCE_STEP * (1 - sal)
            new_sal = min(0.99, sal + boost)
            if new_sal - sal >= 0.005:
                update_salience(mem["id"], new_sal)
                report["reinforced"].append({
                    "id": mem["id"], "title": mem["title"],
                    "from": sal, "to": round(new_sal, 3)})
                sal = new_sal
            touch(mem["id"], accesses)
            touched = True
            accesses += 1
            if tier != "long-term" and (sal >= LONG_TERM or accesses >= PROMOTE_ACCESSES):
                update_row(mem["id"], {"tier": "long-term"})
                report["promoted"].append({
                    "id": mem["id"], "title": mem["title"],
                    "salience": round(sal, 3), "tier": "long-term",
                    "reason": "salience" if sal >= LONG_TERM else "access_count"})
        elif sal < PRUNE_MAX and age_days(mem) > PRUNE_AGE_DAYS:
            # Soft-prune: lower toward the floor, never delete, never
            # touch salience >= 0.8 (guarded above by the sal < 0.5 test).
            new_sal = max(PRUNE_FLOOR, sal - 0.1)
            update_salience(mem["id"], new_sal)
            report["pruned"].append({
                "id": mem["id"], "title": mem["title"],
                "from": sal, "to": round(new_sal, 3),
                "age_days": round(age_days(mem), 1)})
        else:
            report["skipped"].append({
                "id": mem["id"], "title": mem["title"],
                "reason": "mid-salience or too fresh to prune, below reinforce bar"})

    # Build associations from keyword overlap (no duplicates).
    for i, a in enumerate(base):
        for b in base[i + 1:]:
            if frozenset([a["id"], b["id"]]) in links:
                continue
            shared = tokens(a["title"] + " " + a["body"]) & \
                tokens(b["title"] + " " + b["body"])
            if len(shared) >= ASSOC_MIN_SHARED:
                kind = assoc_type(a, b, shared)
                row = insert_association(a, b, kind, shared)
                new_id = row[0]["id"] if isinstance(row, list) and row else None
                report["associated"].append({
                    "id": new_id, "type": kind,
                    "between": [a["title"], b["title"]],
                    "shared_keywords": sorted(shared)})
                links.add(frozenset([a["id"], b["id"]]))

    report["counts"] = {
        "promoted": len(report["promoted"]),
        "reinforced": len(report["reinforced"]),
        "associated": len(report["associated"]),
        "pruned": len(report["pruned"]),
    }

    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, report["cycle_id"] + ".json")
    with open(path, "w") as fh:
        json.dump(report, fh, indent=2)
    index_path = os.path.join(OUT_DIR, "index.json")
    index = []
    if os.path.exists(index_path):
        index = json.load(open(index_path))
    index.append({"cycle_id": report["cycle_id"],
                  "timestamp": report["timestamp"],
                  "counts": report["counts"]})
    with open(index_path, "w") as fh:
        json.dump(index, fh, indent=2)
    return report, path


def list_history():
    index_path = os.path.join(OUT_DIR, "index.json")
    if not os.path.exists(index_path):
        return []
    return json.load(open(index_path))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verithread memory consolidator")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("cycle", help="run one consolidation cycle over the live table")
    sub.add_parser("history", help="list past consolidation cycles")
    args = parser.parse_args(argv)

    if args.cmd == "cycle":
        report, path = run_cycle()
        print(f"Cycle {report['cycle_id']} complete — "
              f"{report['memories_seen']} memories seen")
        print(f"  promoted:   {report['counts']['promoted']} "
              f"(salience >= {LONG_TERM}, long-term)")
        print(f"  reinforced: {report['counts']['reinforced']} "
              f"(diminishing-returns boost)")
        print(f"  associated: {report['counts']['associated']} "
              f"(new association rows)")
        print(f"  pruned:     {report['counts']['pruned']} "
              f"(soft-pruned toward {PRUNE_FLOOR}; never deleted)")
        print(f"Report saved: {path}")
    elif args.cmd == "history":
        for entry in list_history():
            print(f"{entry['cycle_id']}  {entry['timestamp']}  "
                  f"{entry['counts']}")


if __name__ == "__main__":
    main()

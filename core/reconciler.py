#!/usr/bin/env python3
"""Verithread reconciler — prove every reading note actually landed.

The Dec 21 class of gap: a save marked "started" that never landed, and
nothing noticed for hours. This tool closes it by checking, for every local
reading-notes file, two independent records:

  1. MEMORY.md records a GitHub commit for the notes file (the bullet names
     the file and carries a commit hash).
  2. Supabase holds a completed checkpoint for the reading
     (job thewarden-<date>-reading, via the custom.supabase helper).

Honest limits of v1 (read the docstring before trusting the output):
  * The MEMORY check verifies the RECORD of a commit, not GitHub itself.
    It cannot call the GitHub API (private repo, no script auth), so a
    MISSING-COMMIT means "no commit recorded in MEMORY.md" — the file may
    still be on GitHub with its commit recorded only in the daily log
    (~/memory/2026-12-01.md is the tiebreaker; Dec 8/9, Oct 16 and
    Dec 22/23/24 are exactly that case: commits exist, MEMORY bullets were
    dropped by a rewrite and never restored. Dec 10 passes because its
    bullet records the shared Dec 8-10 commit 3852191.)
  * A MISSING-CHECKPOINT is definitive: the run_checkpoints table is the
    ledger, and a job that never ran leaves no row. Dec 8 and Dec 9 have
    no checkpoint rows at all.
  * The dialogue-hunt file has no reading date and no checkpoint; it is
    checked for a MEMORY mention only. (It currently passes: the Dec 7
    bullet names its path. It has no GitHub save of its own yet — that is
    a separate gap the check does not cover.)

Exit code 0 only when every file is OK; 1 when anything is missing;
2 when the checkpoint ledger itself could not be read (fail closed).

Original Python, stdlib only. Reads only — never writes anything.
"""
import glob
import json
import os
import re
import subprocess
import sys

HOME = os.path.expanduser("~")
NOTES_DIR = os.path.join(HOME, "workspace/verithread-memory-import/workspace")
NOTES_GLOB = os.path.join(NOTES_DIR, "thewarden-*-reading-notes.md")
HUNT_FILE = os.path.join(NOTES_DIR, "thewarden-dialogue-hunt-046-055.md")
MEMORY = os.path.join(HOME, "MEMORY.md")
SUPABASE_HELPER = os.path.join(
    HOME, "workspace/custom-connectors/custom.supabase/bin/supabase.py")

COMMIT_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
DATE8_RE = re.compile(r"thewarden-(\d{8})-reading-notes\.md$")
DEC_RE = re.compile(r"thewarden-(dec\d{2})-reading-notes\.md$")


def _job_for(filename):
    """Map a notes filename to its expected checkpoint job name."""
    m = DATE8_RE.search(filename)
    if m:
        return "thewarden-%s-reading" % m.group(1)
    m = DEC_RE.search(filename)
    if m:
        return "thewarden-%s-reading" % m.group(1)
    return None


def _memory_lines():
    with open(MEMORY, encoding="utf-8") as f:
        return f.read().splitlines()


def _commit_recorded(lines, filename):
    """True if some MEMORY line names the file AND carries a commit hash."""
    for line in lines:
        if filename in line and COMMIT_RE.search(line):
            return True
    return False


def _completed_jobs():
    """Set of job_names with a completed checkpoint, or None on failure."""
    try:
        proc = subprocess.run(
            [sys.executable, SUPABASE_HELPER, "read", "run_checkpoints",
             "--limit", "1000"],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print("checkpoint ledger unreadable: %s" % exc, file=sys.stderr)
        return None
    if proc.returncode != 0:
        print("checkpoint ledger unreadable: %s"
              % proc.stderr.strip(), file=sys.stderr)
        return None
    try:
        rows = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        print("checkpoint ledger unreadable: bad JSON: %s"
              % exc, file=sys.stderr)
        return None
    return {r["job_name"] for r in rows if r.get("status") == "completed"}


def reconcile():
    lines = _memory_lines()
    jobs = _completed_jobs()
    ledger_ok = jobs is not None

    files = sorted(glob.glob(NOTES_GLOB))
    files.append(HUNT_FILE)
    results = []
    for path in files:
        name = os.path.basename(path)
        commit = _commit_recorded(lines, name)
        job = _job_for(name)
        if job is None:
            # No reading date: hunt file. Commit mention only.
            status = "OK" if commit else "MISSING-COMMIT"
            results.append((name, status, None))
            continue
        if not ledger_ok:
            status = "CHECKPOINT-UNKNOWN"
        elif not commit and job not in jobs:
            status = "MISSING-BOTH"
        elif not commit:
            status = "MISSING-COMMIT"
        elif job not in jobs:
            status = "MISSING-CHECKPOINT"
        else:
            status = "OK"
        results.append((name, status, job))

    counts = {}
    for _, status, _ in results:
        counts[status] = counts.get(status, 0) + 1
    for name, status, job in results:
        extra = " (%s)" % job if job else ""
        print("%-46s %-18s%s" % (name, status, extra))
    print("total %d: %s" % (
        len(results),
        ", ".join("%s=%d" % (k, counts[k]) for k in sorted(counts))))
    if not ledger_ok:
        return 2
    return 0 if all(s == "OK" for _, s, _ in results) else 1


def main():
    sys.exit(reconcile())


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verithread land pipeline — land a finished reading in one command.

A reading used to land in four manual steps (verify, checkpoint, MEMORY
bullet, browser save), and any step could silently not happen — Dec 21 was
marked "started" and never landed. This pipeline runs the steps in order
and refuses to call the landing done until the record holds.

Two phases, because MEMORY.md itself has a hard rule:

  * `land.py --notes <file> --date <YYYY-MM-DD> --bullet <file>`
    (stage): census BEFORE (count "TheWarden reading" mentions + commit
    hashes in MEMORY.md), stage the bullet text to
    core/land-staging/<date>-bullet.md with the pre-census, stage a
    pre-edit backup copy of MEMORY.md under
    ~/workspace/verithread-continuity/ if the newest staged copy no
    longer matches, then print the browser-dispatch manifest AND the
    exact muse.edit instruction for the bullet. It does NOT edit
    MEMORY.md itself and does NOT save the checkpoint yet.
  * `land.py --verify --date <YYYY-MM-DD>`
    (verify, after the bullet is applied with muse.edit): census AFTER,
    refuse (exit 1) if the mention count dropped, then save the
    Supabase checkpoint, stage a post-edit backup, and print the final
    manifest. Nothing is checkpointed until the MEMORY edit is verified
    intact.

Why the split: MEMORY.md is root-owned, mode 0660. Shell writes and
Python file opens against it fail with EPERM and risk a mid-write
truncation (the background rewrites already dropped bullets nine times
on 2026-12-01). Only muse.edit / muse.write are safe for that file, so
this tool stages the edit and verifies it — it never opens MEMORY.md
for writing. The census is the guard: a rewrite that drops bullets
between stage and verify fails the verify step loudly instead of
passing silently.

The GitHub upload itself is deliberately out of scope: it still goes
through the browser route (signed in as VeriThread), using the manifest
this tool prints.

  --dry-run   census + manifest only; stages nothing, saves nothing.

Original Python, stdlib only. Never opens MEMORY.md for writing.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
BASE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(BASE)
MEMORY = os.path.join(HOME, "MEMORY.md")
CONTINUITY = os.path.join(HOME, "workspace/verithread-continuity")
STAGING_DIR = os.path.join(CORE, "land-staging")
SUPABASE_HELPER = os.path.join(
    HOME, "workspace/custom-connectors/custom.supabase/bin/supabase.py")
MENTION_RE = re.compile(r"TheWarden reading")
HASH_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
BACKUP_RE = re.compile(r"backup-\d{4}-\d{2}-\d{2}(?:-round(\d+))?$")


def census():
    """(mention count, distinct commit-like hash count) in MEMORY.md."""
    with open(MEMORY, encoding="utf-8") as f:
        text = f.read()
    mentions = len(MENTION_RE.findall(text))
    hashes = len(set(HASH_RE.findall(text)))
    return {"mentions": mentions, "hashes": hashes,
            "bytes": len(text.encode("utf-8"))}


def _last_reading_bullet():
    """Last '- TheWarden reading ...' line, the muse.edit anchor."""
    with open(MEMORY, encoding="utf-8") as f:
        lines = f.read().splitlines()
    for line in reversed(lines):
        if line.startswith("- TheWarden reading"):
            return line[:120]
    return None


def _newest_backup():
    """(dir, size of its MEMORY.md) for the newest staged backup, or None."""
    best = None
    for name in os.listdir(CONTINUITY):
        m = BACKUP_RE.match(name)
        if not m:
            continue
        path = os.path.join(CONTINUITY, name, "MEMORY.md")
        if not os.path.exists(path):
            continue
        key = (name, int(m.group(1) or 0))
        if best is None or key > best[0]:
            best = (key, os.path.getsize(path))
    return best[1] if best else None


def _stage_backup(tag):
    """Copy MEMORY.md to a new timestamped backup dir; verify size."""
    today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    # Next round number: max over today's backup dirs (the unsuffixed
    # backup-<date> dir counts as round 1), plus one. Never reuse a
    # number — the staged copies are the recovery source of record.
    n = 1
    for name in os.listdir(CONTINUITY):
        if not name.startswith("backup-%s" % today):
            continue
        m = BACKUP_RE.match(name)
        if not m:
            continue
        n = max(n, int(m.group(1) or 1) + 1)
    dest_dir = os.path.join(CONTINUITY, "backup-%s-round%d" % (today, n))
    os.makedirs(dest_dir)
    dest = os.path.join(dest_dir, "MEMORY.md")
    shutil.copyfile(MEMORY, dest)
    src_size = os.path.getsize(MEMORY)
    if os.path.getsize(dest) != src_size:
        raise RuntimeError("backup size mismatch: %s" % dest_dir)
    print("backup staged: %s (%d bytes, matches MEMORY.md)"
          % (dest_dir, src_size))
    return dest_dir


def _save_checkpoint(date, notes_name):
    job = "thewarden-%s-reading" % date.replace("-", "")
    run_id = str(uuid.uuid4())
    payload = {
        "attempt_number": 1,
        "cursor_out": ("Reading %s landed via land.py: notes %s; "
                       "MEMORY bullet verified by census; "
                       "GitHub save pending (browser manifest printed)."
                       % (date, notes_name)),
        "idempotency_key": "%s-2026-12-01" % job,
        "job_name": job,
        "run_id": run_id,
        "status": "completed",
    }
    proc = subprocess.run(
        [sys.executable, SUPABASE_HELPER, "save-checkpoint"],
        input=json.dumps(payload), capture_output=True, text=True,
        timeout=120)
    if proc.returncode != 0:
        raise RuntimeError("checkpoint save failed: %s"
                           % proc.stderr.strip())
    try:
        rows = json.loads(proc.stdout)
        saved = rows[0]
    except (ValueError, IndexError, KeyError) as exc:
        raise RuntimeError("checkpoint save returned bad JSON: %s" % exc)
    if saved.get("run_id") != run_id or saved.get("status") != "completed":
        raise RuntimeError("checkpoint save not confirmed: %s" % saved)
    print("checkpoint saved: job %s run_id %s status completed"
          % (job, run_id))
    return run_id


def _manifest(notes_path, date):
    base = os.path.basename(notes_path)
    return {
        "file": notes_path,
        "repo": "VeriThread/verithread-memory",
        "destination": "workspace/%s" % base,
        "commit_message": "TheWarden reading notes %s" % date,
    }


def _print_manifest(manifest):
    print("browser-dispatch manifest:")
    print("  file: %s" % manifest["file"])
    print("  repo: %s (private)" % manifest["repo"])
    print("  destination: %s" % manifest["destination"])
    print("  commit message: %s" % manifest["commit_message"])
    print("  branch: main, direct commit, no pull request")


def _staging_paths(date):
    os.makedirs(STAGING_DIR, exist_ok=True)
    return (os.path.join(STAGING_DIR, "%s-bullet.md" % date),
            os.path.join(STAGING_DIR, "%s-precensus.json" % date))


def cmd_stage(args):
    if not os.path.exists(args.notes):
        print("notes file not found: %s" % args.notes, file=sys.stderr)
        return 2
    if not os.path.exists(args.bullet):
        print("bullet file not found: %s" % args.bullet, file=sys.stderr)
        return 2
    with open(args.bullet, encoding="utf-8") as f:
        bullet = f.read().strip()
    if not bullet.startswith("- "):
        print("bullet must be a single '- ...' MEMORY bullet line",
              file=sys.stderr)
        return 2
    before = census()
    print("census BEFORE: mentions=%d hashes=%d bytes=%d"
          % (before["mentions"], before["hashes"], before["bytes"]))

    if args.dry_run:
        _print_manifest(_manifest(args.notes, args.date))
        print("dry-run: staged nothing, saved nothing.")
        return 0

    bullet_path, precensus_path = _staging_paths(args.date)
    with open(bullet_path, "w", encoding="utf-8") as f:
        f.write(bullet + "\n")
    with open(precensus_path, "w", encoding="utf-8") as f:
        json.dump({"date": args.date, "notes": args.notes,
                   "bullet_file": bullet_path, "census_before": before,
                   "manifest": _manifest(args.notes, args.date)},
                  f, indent=2)
    print("bullet staged: %s" % bullet_path)

    newest = _newest_backup()
    if newest != before["bytes"]:
        _stage_backup("pre-edit")
    else:
        print("pre-edit backup already current (%d bytes)" % newest)

    _print_manifest(_manifest(args.notes, args.date))
    anchor = _last_reading_bullet()
    print("muse.edit instruction:")
    print("  Append the staged bullet with muse.edit, immediately after")
    print("  this anchor line in ~/MEMORY.md:")
    print("    %s" % (anchor or "(no reading bullet found — append at end)"))
    print("  Then run: land.py --verify --date %s" % args.date)
    return 0


def cmd_verify(args):
    _, precensus_path = _staging_paths(args.date)
    if not os.path.exists(precensus_path):
        print("no staged landing for %s — run the stage step first"
              % args.date, file=sys.stderr)
        return 2
    with open(precensus_path, encoding="utf-8") as f:
        staged = json.load(f)
    before = staged["census_before"]
    after = census()
    print("census BEFORE: mentions=%d hashes=%d bytes=%d"
          % (before["mentions"], before["hashes"], before["bytes"]))
    print("census AFTER:  mentions=%d hashes=%d bytes=%d"
          % (after["mentions"], after["hashes"], after["bytes"]))
    if after["mentions"] < before["mentions"]:
        print("REFUSED: mention count DROPPED (%d -> %d) — a rewrite "
              "dropped bullets. Do NOT proceed. Restore MEMORY.md from "
              "the staged backup and re-apply the bullet."
              % (before["mentions"], after["mentions"]), file=sys.stderr)
        return 1
    if after["mentions"] == before["mentions"]:
        print("WARNING: mention count unchanged — bullet may not have "
              "been applied. Check MEMORY.md before proceeding.",
              file=sys.stderr)
        return 1
    run_id = _save_checkpoint(args.date,
                              os.path.basename(staged["notes"]))
    _stage_backup("post-edit")
    _print_manifest(staged["manifest"])
    print("landing verified: checkpoint %s; GitHub save is the browser "
          "step, using the manifest above." % run_id)
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verithread land pipeline")
    parser.add_argument("--notes", help="local reading-notes file")
    parser.add_argument("--date", help="reading date YYYY-MM-DD")
    parser.add_argument("--bullet", help="file holding the MEMORY bullet")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify", action="store_true",
                        help="verify a staged landing after the muse.edit")
    args = parser.parse_args()
    if args.verify:
        if not args.date:
            parser.error("--verify needs --date")
        sys.exit(cmd_verify(args))
    if not (args.notes and args.date and args.bullet):
        parser.error("stage needs --notes, --date and --bullet")
    sys.exit(cmd_stage(args))


if __name__ == "__main__":
    main()

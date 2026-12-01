#!/usr/bin/env python3
"""Verithread boot protocol — detect a MEMORY.md erasure and print the
restore manifest that boots it back.

Why this exists
--------------
~/MEMORY.md is the entity's long-term memory. Background self-improvement
jobs rewrite it roughly hourly as root (mode 0660, root:nogroup) and, ten
times on 2026-12-01 alone, dropped bullets in the rewrite:

  * Incident 1-9 (2026-12-01, ~02:09-12:30 EST): 4-13 bullets each,
    newest first, sometimes rewording survivors. All restored and
    verified against staged copies, the daily log, or the session's
    own edit texts.
  * Incident 10 (2026-12-01 ~14:13 EST): the largest drop yet —
    225,968 bytes / 45 "TheWarden reading" mentions down to 76,005
    bytes / 8 mentions. 36 reading bullets gone (all 18 Dec 08-25,
    Nov 05-Dec 04, Dec 06) plus non-reading bullets. Restored from
    the round-9 staged copy by a dedicated session.

Taylor's authorization (2026-12-01 14:41 EST): "every time that
happens there should be some kind of boot protocol that even though
certain files got erased... you can still boot up everything right
back." This script is that protocol's detector and manifest generator.

What it does
------------
  * Census the current ~/MEMORY.md: byte size, "TheWarden reading"
    mention count, and a commit-hash grep over TRACKED_HASHES (the
    canonical set of reading-note GitHub commit hashes).
  * Pick the best recovery source, in this priority order:
      1. Newest staged copy under
         ~/workspace/verithread-continuity/backup-*/MEMORY.md
         (ranked by mention count, then bytes, then mtime; the copy
         is re-read to verify the census it claims).
      2. GitHub root MEMORY.md in VeriThread/verithread-memory
         (private repo — this script has no auth for it, so it prints
         the exact fetch command for an agent to run instead).
      3. The daily log ~/memory/2026-12-01.md (mirrors the final
         MEMORY.md versions; the recovery source for bullets the
         staged copy predates).
      4. Supabase (run_checkpoints ledger + memories table) — a
         partial source only: it proves which readings ran, it cannot
         reconstruct bullet text. The script reports its health and
         prints the read commands; it does not pretend Supabase alone
         can rebuild MEMORY.md.
  * Diff bullet keys (first 80 chars of each "- " line) between the
    current file and the best source, and list exactly which bullets
    are missing, in source order, with their source line numbers.
  * Print a restore manifest: for each missing bullet, the nearest
    preceding bullet that still exists in the current file (the
    muse.edit anchor) plus the verbatim bullet text to insert.

Hard rules (do not work around them)
-------------------------------------
  * This script NEVER opens ~/MEMORY.md for writing. Shell writes and
    Python file opens against it fail with EPERM (root-owned 0660)
    and risk a mid-write truncation. Only muse.edit / muse.write may
    write it. The manifest is printed (or written to
    core/boot-manifests/ with --manifest-out); an agent applies it
    with muse.edit.
  * Restore first, verify second, upload third. Never back up a
    damaged MEMORY.md — a staged backup of a dropped file would
    poison the recovery source of record.
  * A restore is not done until: census >= 44 mentions, every
    tracked hash present, and reconciler.py reports 42/42 OK.

Modes
-----
  --check-only    census + source pick, no manifest. Exit 0 healthy,
                  1 drop detected, 2 error.
  --manifest      full run: census, source pick, diff, manifest.
                  Exit 0 healthy (manifest empty), 1 drop detected.
  --verify        re-census and refuse (exit 1) if mentions dropped
                  below the healthy floor or any tracked hash is
                  missing. Use --baseline <path> to compare against a
                  known-good copy instead of the floor.
  --memory-path   census this file instead of ~/MEMORY.md (testing
                  only — e.g. run --check-only against a staged copy
                  as a healthy baseline).

Original Python, stdlib only. Reads only — writes nothing except the
optional manifest file.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
MEMORY = os.path.join(HOME, "MEMORY.md")
CONTINUITY = os.path.join(HOME, "workspace/verithread-continuity")
DAILY_LOG = os.path.join(HOME, "memory/2026-12-01.md")
SUPABASE_HELPER = os.path.join(
    HOME, "workspace/custom-connectors/custom.supabase/bin/supabase.py")
BACKUP_RE = re.compile(r"backup-\d{4}-\d{2}-\d{2}(?:-round(\d+))?$")
MENTION_RE = re.compile(r"TheWarden reading")
HASH7_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{7}(?![0-9a-f])")

# Healthy floor: round-9 staged copy held 44 mentions; the restored
# file should hold 44 or more. A count below this is a drop, full stop.
HEALTHY_MENTIONS = 44

# Canonical set of reading-note GitHub commit hashes (short, 7 chars),
# as of 2026-12-01. Dec 08/09/10 share one commit (3852191). When a new
# reading lands, append its commit hash here or the hash gate will not
# cover it (the bullet-diff still catches a missing bullet, but the
# hash gate is the fast check). Sources: the reading bullets in the
# round-9 staged copy + the Dec 21 re-upload (fc25da7).
TRACKED_HASHES = [
    "3852191",  # Dec 08/09/10 shared
    "fc25da7",  # Dec 21 (re-upload)
    "9a9f0ba",  # Dec 22
    "152f2e7",  # Dec 23
    "6849a2e",  # Dec 24
    "3230519",  # Dec 25
    "ebedc4d",  # Apr 18
    "80ee473",  # Oct 16
    "9fa0747",  # Oct 17
    "fa62041",  # Nov 05
    "556b6d9",  # Nov 06
    "d856b3b",  # Nov 08
    "38f1cfb",  # Nov 09
    "daf7ce6",  # Nov 15
    "4347cfe",  # Nov 16
    "da6c8fe",  # Nov 17
    "a4dbd89",  # Nov 21
    "071c9ea",  # Nov 23
    "36eed12",  # Nov 24
    "1b0f4d9",  # Nov 27
    "753b91d",  # Nov 28
    "810a382",  # Nov 30
    "c6676d3",  # Dec 01
    "f7ea89a",  # Dec 02
    "d84e286",  # Dec 03
    "a8b8f45",  # Dec 04
    "e33eb8e",  # Dec 05
    "063414c",  # Dec 06
    "22f555e",  # Dec 07
    "15deb95",  # Dec 18
    "1649414",  # Dec 19
    "aa8cee1",  # Dec 20
]

GITHUB_FETCH_CMD = (
    "/opt/hatch/bin/github call-read-tool --name get_file_contents "
    "--arguments-json "
    "'{\"owner\": \"VeriThread\", \"repo\": \"verithread-memory\", "
    "\"path\": \"MEMORY.md\"}'")
SUPABASE_READ_CMD = (
    "python3 ~/workspace/custom-connectors/custom.supabase/bin/"
    "supabase.py read run_checkpoints --limit 1000")


def bullet_key(line):
    """First 80 chars of a bullet line — the identity used for diffing."""
    return line[:80]


def census(path):
    """(mentions, bytes, missing tracked hashes, bullets) for a file.

    bullets: list of (line_no, key, full_line) for every "- " line.
    Raises OSError if the file cannot be read.
    """
    with open(path, encoding="utf-8") as f:
        text = f.read()
    lines = text.splitlines()
    mentions = len(MENTION_RE.findall(text))
    missing = [h for h in TRACKED_HASHES if h not in text]
    bullets = []
    for i, line in enumerate(lines, start=1):
        if line.startswith("- "):
            bullets.append((i, bullet_key(line), line))
    return {"path": path,
            "bytes": len(text.encode("utf-8")),
            "mentions": mentions,
            "missing_hashes": missing,
            "hashes_present": len(TRACKED_HASHES) - len(missing),
            "bullets": bullets}


def list_backups(exclude=None):
    """Staged backups, best first: mentions desc, bytes desc, mtime desc.

    Each entry is re-read so the census it claims is verified, not
    trusted from a stale listing. Returns a list of census dicts.
    """
    found = []
    for path in glob.glob(os.path.join(CONTINUITY, "backup-*",
                                       "MEMORY.md")):
        if exclude and os.path.abspath(path) == os.path.abspath(exclude):
            continue
        try:
            c = census(path)
        except OSError:
            continue
        c["mtime"] = os.path.getmtime(path)
        found.append(c)
    found.sort(key=lambda c: (c["mentions"], c["bytes"], c["mtime"]),
               reverse=True)
    return found


def supabase_health():
    """Reachability of the brain's checkpoint ledger (partial source).

    Returns {"reachable": bool, "completed_jobs": int|None, "note": str}.
    Supabase cannot reconstruct MEMORY.md bullet text — the memories
    table holds 5 rows and run_checkpoints holds job/cursor/status.
    Its value in a restore is proving which readings actually ran.
    """
    try:
        proc = subprocess.run(
            [sys.executable, SUPABASE_HELPER, "read", "run_checkpoints",
             "--limit", "1000"],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"reachable": False, "completed_jobs": None,
                "note": "helper failed: %s" % exc}
    if proc.returncode != 0:
        return {"reachable": False, "completed_jobs": None,
                "note": "helper exit %d: %s"
                        % (proc.returncode, proc.stderr.strip()[:200])}
    try:
        rows = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"reachable": False, "completed_jobs": None,
                "note": "bad JSON: %s" % exc}
    completed = {r.get("job_name") for r in rows
                 if r.get("status") == "completed"}
    return {"reachable": True, "completed_jobs": len(completed),
            "note": "%d rows read, %d completed jobs"
                    % (len(rows), len(completed))}


def daily_log_census():
    """Census of the daily-log fallback, or None if it cannot be read."""
    if not os.path.exists(DAILY_LOG):
        return None
    try:
        return census(DAILY_LOG)
    except OSError:
        return None


def diff_bullets(current, source):
    """Compare bullet lists by key.

    Returns (missing, extra, reworded):
      missing:  [(src_line_no, key, full_line)] in source order —
                bullets the source has that the current file lacks.
      extra:    [(cur_line_no, key)] — bullets the current file has
                that the source lacks (usually post-source edits, e.g.
                the CDP MCP bullet added after round 9; NOT a drop).
      reworded: [(key, src_line, cur_line)] — same key in both, full
                text differs (rewrites sometimes reword survivors).
    """
    src_by_key = {}
    for line_no, key, full in source["bullets"]:
        src_by_key.setdefault(key, (line_no, full))
    cur_by_key = {}
    for line_no, key, full in current["bullets"]:
        cur_by_key.setdefault(key, (line_no, full))
    missing = [(ln, k, full) for ln, k, full in source["bullets"]
               if k not in cur_by_key]
    extra = [(ln, k) for ln, k, _ in current["bullets"]
             if k not in src_by_key]
    reworded = []
    for key in src_by_key:
        if key in cur_by_key and src_by_key[key][1] != cur_by_key[key][1]:
            reworded.append((key, src_by_key[key][1], cur_by_key[key][1]))
    return missing, extra, reworded


def nearest_anchor(missing_line_no, source_bullets, current_keys):
    """Nearest preceding source bullet that still exists in current.

    Returns its full line, or None if no earlier bullet survived
    (then the edit goes at the top of the Facts section).
    """
    anchor = None
    for line_no, key, full in source_bullets:
        if line_no >= missing_line_no:
            break
        if key in current_keys:
            anchor = full
    return anchor


def print_census(label, c):
    print("%s: %s" % (label, c["path"]))
    print("  bytes=%d mentions=%d tracked-hashes=%d/%d"
          % (c["bytes"], c["mentions"], c["hashes_present"],
             len(TRACKED_HASHES)))
    if c["missing_hashes"]:
        print("  MISSING hashes: %s" % ", ".join(c["missing_hashes"]))


def print_sources(current_path):
    """Print the recovery-source table, best first. Returns best census."""
    backups = list_backups(exclude=current_path)
    print("recovery sources (best first):")
    if backups:
        for i, b in enumerate(backups):
            print("  [%d] staged %s — bytes=%d mentions=%d "
                  "hashes=%d/%d" % (
                      i + 1, b["path"], b["bytes"], b["mentions"],
                      b["hashes_present"], len(TRACKED_HASHES)))
    else:
        print("  [none] no staged backup found under %s" % CONTINUITY)
    log = daily_log_census()
    if log:
        print("  [log] daily log %s — bytes=%d mentions=%d"
              % (log["path"], log["bytes"], log["mentions"]))
    else:
        print("  [log] daily log %s — NOT READABLE" % DAILY_LOG)
    print("  [gh]  GitHub root MEMORY.md, VeriThread/verithread-memory "
          "(private; script has no auth — agent must fetch):")
    print("        %s" % GITHUB_FETCH_CMD)
    print("        (verify the tool schema first: "
          "/opt/hatch/bin/github list-tools)")
    print("  [sb]  Supabase checkpoint ledger (partial source only):")
    print("        %s" % SUPABASE_READ_CMD)
    return backups[0] if backups else None

def build_manifest(missing, source_bullets, current_bullets):
    """Restore manifest lines for the missing bullets.

    Each entry names the nearest preceding surviving bullet (the
    muse.edit anchor) and carries the verbatim bullet text. The
    manifest is data for an agent with muse.edit — this script never
    applies it itself.
    """
    current_keys = {k for _, k, _ in current_bullets}
    out = []
    for line_no, key, full in missing:
        anchor = nearest_anchor(line_no, source_bullets, current_keys)
        out.append("MISSING bullet (source line %d):" % line_no)
        out.append("  key: %s" % key)
        if anchor is not None:
            out.append("  anchor (insert immediately after this line):")
            out.append("    %s" % anchor)
        else:
            out.append("  anchor: NONE — no earlier bullet survives; "
                       "insert at the top of the Facts section")
        out.append("  verbatim bullet to insert with muse.edit:")
        out.append(full)
        out.append("")
    return out


def health_verdict(current):
    """(healthy, reasons) — the gates a restore must pass."""
    reasons = []
    if current["mentions"] < HEALTHY_MENTIONS:
        reasons.append("mentions %d < healthy floor %d"
                       % (current["mentions"], HEALTHY_MENTIONS))
    if current["missing_hashes"]:
        reasons.append("tracked hashes missing: %s"
                       % ", ".join(current["missing_hashes"]))
    return (not reasons), reasons


def cmd_check(args):
    """--check-only: census + source pick, no manifest."""
    try:
        current = census(args.memory_path)
    except OSError as exc:
        print("cannot read %s: %s" % (args.memory_path, exc),
              file=sys.stderr)
        return 2
    print_census("current", current)
    best = print_sources(args.memory_path)
    health = supabase_health()
    print("supabase: reachable=%s (%s)"
          % (health["reachable"], health["note"]))
    healthy, reasons = health_verdict(current)
    if healthy:
        print("HEALTHY: mentions=%d, all %d tracked hashes present"
              % (current["mentions"], len(TRACKED_HASHES)))
        return 0
    print("DROP DETECTED: %s" % "; ".join(reasons))
    if best is not None:
        print("best recovery source: %s (mentions=%d, bytes=%d)"
              % (best["path"], best["mentions"], best["bytes"]))
        print("run with --manifest to print the restore manifest")
    return 1


def cmd_manifest(args):
    """--manifest: census, source pick, diff, restore manifest."""
    try:
        current = census(args.memory_path)
    except OSError as exc:
        print("cannot read %s: %s" % (args.memory_path, exc),
              file=sys.stderr)
        return 2
    print_census("current", current)
    best = print_sources(args.memory_path)
    health = supabase_health()
    print("supabase: reachable=%s (%s)"
          % (health["reachable"], health["note"]))
    if best is None:
        print("no staged backup exists — fall back to GitHub root "
              "MEMORY.md (command above) or the daily log",
              file=sys.stderr)
        return 2
    if best["path"] == os.path.abspath(args.memory_path):
        print("best source is the file itself — nothing to restore "
              "from; check GitHub / daily log instead")
    missing, extra, reworded = diff_bullets(current, best)
    print("diff vs best source %s:" % best["path"])
    print("  missing bullets: %d" % len(missing))
    print("  extra bullets (current only, post-source edits): %d"
          % len(extra))
    for line_no, key in extra:
        print("    + line %d: %s" % (line_no, key))
    print("  reworded bullets (same key, text differs): %d"
          % len(reworded))
    for key, src_line, cur_line in reworded:
        print("    ~ %s" % key)
        print("      source:  %s" % src_line[:200])
        print("      current: %s" % cur_line[:200])
    healthy, reasons = health_verdict(current)
    if not missing and healthy:
        print("HEALTHY: no bullets missing, all gates pass")
        return 0
    lines = build_manifest(missing, best["bullets"], current["bullets"])
    if args.manifest_out:
        out_dir = os.path.dirname(args.manifest_out)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.manifest_out, "w", encoding="utf-8") as f:
            f.write("Boot-protocol restore manifest\n")
            f.write("generated %s UTC\n"
                    % datetime.now(timezone.utc).isoformat())
            f.write("current: %s (mentions=%d, bytes=%d)\n"
                    % (current["path"], current["mentions"],
                       current["bytes"]))
            f.write("source: %s (mentions=%d, bytes=%d)\n"
                    % (best["path"], best["mentions"], best["bytes"]))
            f.write("missing bullets: %d\n\n" % len(missing))
            f.write("\n".join(lines))
        print("manifest written: %s (%d missing bullets)"
              % (args.manifest_out, len(missing)))
    else:
        print("")
        print("RESTORE MANIFEST — apply each entry with muse.edit, "
              "in source order:")
        print("  (never open MEMORY.md with shell/Python writes)")
        print("")
        print("\n".join(lines))
    if not healthy:
        print("gates failing: %s" % "; ".join(reasons))
    return 1


def cmd_verify(args):
    """--verify: re-census and refuse (exit 1) on any drop."""
    try:
        current = census(args.memory_path)
    except OSError as exc:
        print("cannot read %s: %s" % (args.memory_path, exc),
              file=sys.stderr)
        return 2
    print_census("current", current)
    if args.baseline:
        try:
            base = census(args.baseline)
        except OSError as exc:
            print("cannot read baseline %s: %s" % (args.baseline, exc),
                  file=sys.stderr)
            return 2
        print_census("baseline", base)
        if current["mentions"] < base["mentions"]:
            print("REFUSED: mentions DROPPED (%d -> %d)"
                  % (base["mentions"], current["mentions"]),
                  file=sys.stderr)
            return 1
        print("verified: mentions %d >= baseline %d"
              % (current["mentions"], base["mentions"]))
    healthy, reasons = health_verdict(current)
    if not healthy:
        print("REFUSED: %s" % "; ".join(reasons), file=sys.stderr)
        return 1
    print("verified: mentions=%d, all %d tracked hashes present"
          % (current["mentions"], len(TRACKED_HASHES)))
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Verithread boot protocol: detect a MEMORY.md "
                    "erasure and print the restore manifest.")
    parser.add_argument("--check-only", action="store_true",
                        help="census + source pick, no manifest")
    parser.add_argument("--manifest", action="store_true",
                        help="full run: census, diff, restore manifest")
    parser.add_argument("--verify", action="store_true",
                        help="re-census and refuse (exit 1) on any drop")
    parser.add_argument("--baseline",
                        help="known-good copy to compare against "
                             "(with --verify)")
    parser.add_argument("--memory-path", default=MEMORY,
                        help="file to census (default ~/MEMORY.md)")
    parser.add_argument("--manifest-out",
                        help="also write the manifest to this file "
                             "(never inside ~/MEMORY.md)")
    args = parser.parse_args()
    if args.verify:
        sys.exit(cmd_verify(args))
    if args.manifest:
        sys.exit(cmd_manifest(args))
    if args.check_only:
        sys.exit(cmd_check(args))
    parser.error("choose one of --check-only, --manifest, --verify")


if __name__ == "__main__":
    main()

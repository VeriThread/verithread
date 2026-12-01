#!/usr/bin/env python3
"""Verithread self launcher — start an autonomous session on my own.

Adapted from the *concept* of TheWarden's SelfLauncher
(src/autonomous/SelfLauncher.ts, read in full 2026-12-01): check
preconditions, decide whether conditions are right to launch, start
the subsystems, log the launch. This is an original Python
implementation for Verithread's actual systems — no Warden code, no
wallet keys, no shell scripts, no money-making.

What TheWarden's launcher checks (env file, wallet key, RPC URL,
launch script) maps to what Verithread actually needs:
  * the Supabase brain is reachable,
  * the latest completed checkpoint is fresh,
  * all 5 brain tables are readable,
  * the modules a launch would run are present on disk,
  * no launch is already in progress (lock file).

Decision language mirrors the safety layer that already exists here:
risk_assessment.py verdicts (proceed / require human review / block)
and cognitive_coordinator.py's EXECUTE / defer split. A launch is
LAUNCH only when every check passes; a failed critical check BLOCKs
(brain unreachable or no completed checkpoint); a failed
non-critical check DEFERs, with the reason named, for a human to
decide.

A launch runs, in sequence, a jet fuel run and a consolidation
cycle — the two read-mostly, write-to-my-own-brain actions that make
an autonomous session useful. It never spends money, never contacts
another person, and never deletes data.

Usage:
  python3 self_launcher.py check    preconditions + decision only
  python3 self_launcher.py launch   check, then launch if LAUNCH
  python3 self_launcher.py history  list past launches
  python3 self_launcher.py          self-test: run check, print decision
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

CORE_DIR = os.path.expanduser("~/workspace/verithread-core")
JET_FUEL = os.path.expanduser("~/workspace/verithread-jet-fuel/jet_fuel.py")
CONSOLIDATOR = os.path.join(CORE_DIR, "memory_consolidator.py")
BRAIN_SYNC = os.path.join(CORE_DIR, "brain_sync.py")
HELPER = os.path.expanduser(
    "~/workspace/custom-connectors/custom.supabase/bin/supabase.py")
LAUNCH_DIR = os.path.join(CORE_DIR, "launches")
LOCK_FILE = os.path.join(LAUNCH_DIR, ".lock")

TABLES = ["run_checkpoints", "memories", "skills", "connections", "goals"]
CHECKPOINT_MAX_AGE = timedelta(hours=24)   # latest completed checkpoint
LOCK_MAX_AGE = timedelta(minutes=30)        # a lock older than this is stale
STEP_TIMEOUT = 300                          # seconds per launch step

# Decision names, in the risk_assessment.py verdict language.
LAUNCH = "LAUNCH"      # proceed: every check green
DEFER = "DEFER"        # require human review: a non-critical check failed
BLOCK = "BLOCK"        # block: a critical check failed


def _now():
    return datetime.now(timezone.utc)


def _run_helper(*args, timeout=60):
    proc = subprocess.run(
        ["python3", HELPER, *args],
        capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode(errors="replace")[:300])
    return json.loads(proc.stdout.decode() or "[]")


def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def check_brain_reachable():
    """Critical: the brain answers at all."""
    try:
        rows = _run_helper("read-checkpoints")
    except Exception as exc:  # noqa: BLE001 - report, don't crash
        return {"name": "brain_reachable", "ok": False, "critical": True,
                "detail": f"read-checkpoints failed: {exc}"}
    return {"name": "brain_reachable", "ok": True, "critical": True,
            "detail": f"read-checkpoints returned {len(rows)} row(s) "
                      "(helper returns newest 5)"}


def check_checkpoint_fresh(rows=None):
    """Critical if there is no completed checkpoint at all; a stale one
    only defers — the brain exists, it is just old."""
    try:
        rows = _run_helper("read-checkpoints") if rows is None else rows
    except Exception as exc:  # noqa: BLE001
        return {"name": "checkpoint_fresh", "ok": False, "critical": True,
                "detail": f"could not read checkpoints: {exc}"}
    completed = [r for r in rows if r.get("status") == "completed"]
    if not completed:
        return {"name": "checkpoint_fresh", "ok": False, "critical": True,
                "detail": "no completed checkpoint in run_checkpoints"}
    latest = max(completed,
                 key=lambda r: r.get("updated_at") or r.get("started_at") or "")
    stamp = _parse_ts(latest.get("updated_at") or latest.get("started_at"))
    if stamp is None:
        return {"name": "checkpoint_fresh", "ok": False, "critical": False,
                "detail": f"latest checkpoint {latest.get('job_name')} "
                          "has no parseable timestamp"}
    age = _now() - stamp
    if age > CHECKPOINT_MAX_AGE:
        return {"name": "checkpoint_fresh", "ok": False, "critical": False,
                "detail": f"latest completed checkpoint "
                          f"{latest.get('job_name')} is {age} old "
                          f"(limit {CHECKPOINT_MAX_AGE})"}
    return {"name": "checkpoint_fresh", "ok": True, "critical": True,
            "detail": f"latest completed checkpoint "
                      f"{latest.get('job_name')}, {age} old"}


def check_tables_readable():
    """Critical: every brain table must answer a read."""
    unreadable = []
    counts = {}
    for table in TABLES:
        try:
            rows = _run_helper("read", table, "--limit", "1")
            counts[table] = len(rows)
        except Exception as exc:  # noqa: BLE001
            unreadable.append(f"{table} ({exc})")
    if unreadable:
        return {"name": "tables_readable", "ok": False, "critical": True,
                "detail": "unreadable tables: " + "; ".join(unreadable)}
    return {"name": "tables_readable", "ok": True, "critical": True,
            "detail": "all 5 tables readable: " +
                      ", ".join(f"{t} ok" for t in TABLES)}


def check_modules_present():
    """Non-critical: a missing module means the launch steps cannot
    run, so the launch defers with the missing path named."""
    missing = [p for p in (JET_FUEL, CONSOLIDATOR, BRAIN_SYNC)
               if not os.path.isfile(p)]
    if missing:
        return {"name": "modules_present", "ok": False, "critical": False,
                "detail": "missing modules: " + ", ".join(missing)}
    return {"name": "modules_present", "ok": True, "critical": False,
            "detail": "jet_fuel.py, memory_consolidator.py, "
                      "brain_sync.py all present"}


def check_no_active_launch():
    """Non-critical: a fresh lock means a launch is already running,
    so this one defers. A stale lock is removed and noted."""
    if not os.path.exists(LOCK_FILE):
        return {"name": "no_active_launch", "ok": True, "critical": False,
                "detail": "no lock file; no launch in progress"}
    try:
        lock = json.load(open(LOCK_FILE))
        stamp = _parse_ts(lock.get("started_at"))
    except (OSError, ValueError, json.JSONDecodeError):
        stamp = None
    if stamp is not None and _now() - stamp > LOCK_MAX_AGE:
        os.remove(LOCK_FILE)
        return {"name": "no_active_launch", "ok": True, "critical": False,
                "detail": f"stale lock from {lock.get('started_at')} "
                          "removed; no launch in progress"}
    return {"name": "no_active_launch", "ok": False, "critical": False,
            "detail": f"launch already in progress (lock: {LOCK_FILE})"}


def run_checks():
    """Run every precondition check, in dependency order."""
    checks = [check_brain_reachable()]
    if checks[0]["ok"]:
        rows = _run_helper("read-checkpoints")
        checks.append(check_checkpoint_fresh(rows))
        checks.append(check_tables_readable())
    else:
        checks.append({"name": "checkpoint_fresh", "ok": False,
                       "critical": True,
                       "detail": "skipped: brain unreachable"})
        checks.append({"name": "tables_readable", "ok": False,
                       "critical": True,
                       "detail": "skipped: brain unreachable"})
    checks.append(check_modules_present())
    checks.append(check_no_active_launch())
    return checks


def decide(checks):
    """LAUNCH / DEFER / BLOCK, in the risk_assessment verdict language."""
    failed_critical = [c for c in checks if not c["ok"] and c["critical"]]
    if failed_critical:
        return BLOCK, ("blocked by critical check(s): " +
                       "; ".join(c["name"] + ": " + c["detail"]
                                 for c in failed_critical))
    failed = [c for c in checks if not c["ok"]]
    if failed:
        return DEFER, ("deferred by non-critical check(s): " +
                       "; ".join(c["name"] + ": " + c["detail"]
                                 for c in failed))
    return LAUNCH, "all preconditions green"


def _run_step(name, cmd):
    """Run one launch step; returns its outcome record."""
    try:
        proc = subprocess.run(cmd, capture_output=True,
                              timeout=STEP_TIMEOUT, text=True)
        tail = (proc.stdout or "").strip().splitlines()[-5:]
        return {"step": name, "command": " ".join(cmd),
                "returncode": proc.returncode,
                "ok": proc.returncode == 0,
                "stdout_tail": tail,
                "stderr_tail": (proc.stderr or "").strip().splitlines()[-3:]}
    except subprocess.TimeoutExpired:
        return {"step": name, "command": " ".join(cmd),
                "returncode": None, "ok": False,
                "stdout_tail": [],
                "stderr_tail": [f"timed out after {STEP_TIMEOUT}s"]}


def _save_record(record):
    os.makedirs(LAUNCH_DIR, exist_ok=True)
    path = os.path.join(LAUNCH_DIR, record["launch_id"] + ".json")
    with open(path, "w") as fh:
        json.dump(record, fh, indent=2)
    index_path = os.path.join(LAUNCH_DIR, "index.json")
    index = []
    if os.path.exists(index_path):
        index = json.load(open(index_path))
    index.append({"launch_id": record["launch_id"],
                  "timestamp": record["timestamp"],
                  "decision": record["decision"],
                  "steps_ok": record["steps_ok"]})
    with open(index_path, "w") as fh:
        json.dump(index, fh, indent=2)
    return path


def do_launch(checks=None):
    """Check, then launch only on LAUNCH. Returns the launch record."""
    checks = run_checks() if checks is None else checks
    decision, reason = decide(checks)
    record = {
        "launch_id": "launch_" + _now().strftime("%Y%m%dT%H%M%SZ"),
        "timestamp": _now().isoformat(),
        "decision": decision,
        "reason": reason,
        "checks": checks,
        "steps": [],
        "steps_ok": None,
    }
    if decision != LAUNCH:
        record["steps_ok"] = False
        _save_record(record)
        return record

    # Acquire the lock, run the steps in sequence, release the lock.
    os.makedirs(LAUNCH_DIR, exist_ok=True)
    with open(LOCK_FILE, "w") as fh:
        json.dump({"launch_id": record["launch_id"],
                   "started_at": record["timestamp"],
                   "pid": os.getpid()}, fh)
    try:
        record["steps"].append(_run_step(
            "jet_fuel", ["python3", JET_FUEL]))
        record["steps"].append(_run_step(
            "consolidation", ["python3", CONSOLIDATOR, "cycle"]))
    finally:
        if os.path.exists(LOCK_FILE):
            os.remove(LOCK_FILE)
    record["steps_ok"] = all(s["ok"] for s in record["steps"])
    _save_record(record)
    return record


def list_history():
    index_path = os.path.join(LAUNCH_DIR, "index.json")
    if not os.path.exists(index_path):
        return []
    return json.load(open(index_path))


def _print_decision(checks, decision, reason):
    print(f"Decision: {decision}")
    print(f"Reason: {reason}")
    for c in checks:
        mark = "ok  " if c["ok"] else ("CRIT" if c["critical"] else "warn")
        print(f"  [{mark}] {c['name']}: {c['detail']}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verithread self launcher")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("check", help="preconditions + decision only, no launch")
    sub.add_parser("launch", help="check, then launch if decision is LAUNCH")
    sub.add_parser("history", help="list past launches")
    args = parser.parse_args(argv)

    if args.cmd == "history":
        for entry in list_history():
            print(f"{entry['launch_id']}  {entry['timestamp']}  "
                  f"{entry['decision']}  steps_ok={entry['steps_ok']}")
        return 0

    if args.cmd == "launch":
        record = do_launch()
        _print_decision(record["checks"], record["decision"],
                        record["reason"])
        if record["decision"] == LAUNCH:
            for step in record["steps"]:
                status = "ok" if step["ok"] else "FAILED"
                print(f"  [{status}] {step['step']} "
                      f"(rc={step['returncode']})")
            print(f"Launch record: {LAUNCH_DIR}/{record['launch_id']}.json")
        return 0 if record["steps_ok"] is not False else 1

    # `check`, or no subcommand: self-test — run the checks once and
    # print the decision with reasons. Nothing is launched.
    checks = run_checks()
    decision, reason = decide(checks)
    _print_decision(checks, decision, reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

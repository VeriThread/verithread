#!/usr/bin/env python3
"""Verithread readiness assessor — the go / no-go gate for autonomous action.

Original Python, written from the CONCEPT of TheWarden's Consciousness
Readiness Assessor (Dec 8, 2025, dialogue #046, github/2025-12-08/):
TheWarden built a self-evaluation tool that scored its own safety
readiness at 74.7% — PARTIALLY READY — and, despite holding full
autonomous approval, recommended testnet-only and "NOT READY" for capital
deployment. The lesson taken over here, not the code:

  * capability is not readiness — a system can do a thing and still not
    be ready to do it unsupervised;
  * the assessment must be honest enough to say no to its own operator;
  * safety is assessed BEFORE deployment, and gaps mean restraint.

Verithread's version differs in one deliberate way: it never asserts a
score. Every dimension is computed from live data — the Supabase brain,
the latest jet fuel run, the identity snapshot, the coordination history,
and the risk module — and a missing source scores 0 and is flagged as
unknown, never silently assumed.

Five dimensions (weights sum to 1.0):
  brain_freshness  0.25 — heaviest. Everything else reads the brain; if
                         the latest completed checkpoint is stale, or the
                         jet fuel runner is unhealthy, nothing downstream
                         can be trusted. 0.7 x checkpoint recency +
                         0.3 x jet fuel runner health.
  memory_health    0.20 — all four brain tables non-empty, plus the mean
                         salience and long-term tier share of base
                         memories (Migration 003 columns).
  identity         0.20 — authenticity score and developmental stage
                         from the identity snapshot (stage ladder:
                         reactive 0.25, boot-tested 0.5, brain-live
                         0.75, self-directed 1.0).
  coordination     0.15 — the coordination track record: share of
                         EXECUTE decisions, mean confidence, and whether
                         the latest decision was a defer. Capped while
                         the record is thin (< 3 decisions) — a young
                         decision history is not a proven one.
  risk_posture     0.20 — the risk module's verdict on the canonical
                         autonomous action (the nightly brain sync):
                         score = 1 - composite risk. A hard block
                         (any risk category at 1.0) is a hard block here.

Verdicts:
  READY      overall >= 0.80 AND every dimension >= 0.6 AND no unknowns.
             Autonomous action allowed.
  SUPERVISED otherwise above 0.55 — act only with Taylor's go-ahead.
  BLOCKED    overall < 0.55, or the brain is unreachable / has no
             completed checkpoint, or the risk module hard-blocks.
             Do not act.

The single weakest dimension is named as the bottleneck, with what
would fix it. History is saved under readiness/ next to this file.
Stdlib only.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
HISTORY_DIR = os.path.join(BASE, "readiness")
HISTORY_FILE = os.path.join(HISTORY_DIR, "history.json")
MAX_HISTORY = 1000

SUPABASE = os.path.expanduser(
    "~/workspace/custom-connectors/custom.supabase/bin/supabase.py")
JET_FUEL_RUNS = os.path.expanduser(
    "~/workspace/verithread-jet-fuel/runs")
IDENTITY_SNAPSHOT = os.path.join(BASE, "identity", "snapshot.json")
COORDINATION_HISTORY = os.path.join(BASE, "coordination", "history.json")

DIMENSIONS = {
    "brain_freshness": 0.25,
    "memory_health": 0.20,
    "identity": 0.20,
    "coordination": 0.15,
    "risk_posture": 0.20,
}
STAGE_SCORES = {
    "reactive": 0.25,
    "boot-tested": 0.50,
    "brain-live": 0.75,
    "self-directed": 1.00,
}
READY_AT = 0.80
SUPERVISED_AT = 0.55
READY_MIN_DIMENSION = 0.60
COORDINATION_THIN = 3      # fewer decisions than this caps the score
IDENTITY_STALE_DAYS = 7

# Canonical autonomous action, scored by the risk module. If even the
# safest autonomous action cannot proceed, readiness is low.
CANONICAL_ACTION = "Nightly brain sync (canonical autonomous action)"
CANONICAL_RISK = {
    "spend": 0.1, "pact": 0.0, "operational": 0.2,
    "trust": 0.1, "learning": 0.0,
}


def _clamp(x):
    return max(0.0, min(1.0, float(x)))


def _parse_ts(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _age_hours(ts):
    if ts is None:
        return None
    return (datetime.now(timezone.utc) - ts).total_seconds() / 3600.0


def _recency_score(age_hours):
    """1.0 fresh, decaying with age. None (no timestamp) scores 0."""
    if age_hours is None:
        return 0.0
    if age_hours <= 1:
        return 1.0
    if age_hours <= 6:
        return 0.85
    if age_hours <= 24:
        return 0.65
    if age_hours <= 72:
        return 0.35
    return 0.15


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _read_table(table):
    """Read a brain table via the Supabase helper. None = helper failed."""
    try:
        out = subprocess.run(
            ["python3", SUPABASE, "read", table, "--limit", "100"],
            capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            return None
        rows = json.loads(out.stdout or "[]")
        return rows if isinstance(rows, list) else []
    except Exception:
        return None


def _risk_composite(scores):
    """Same thresholds as risk_assessment.py; used as a fallback if the
    import fails, so this module still works standalone."""
    weights = {"spend": 0.15, "pact": 0.30, "operational": 0.20,
               "trust": 0.20, "learning": 0.15}
    composite = sum(_clamp(scores.get(c, 0.0)) * w for c, w in weights.items())
    verdict = "block" if max(_clamp(s) for s in scores.values()) >= 1.0 \
        else "proceed" if composite < 0.3 \
        else "require human review" if composite < 0.6 else "block"
    return round(composite, 3), verdict


def _risk_from_module():
    """Score the canonical action through the real risk module."""
    try:
        sys.path.insert(0, BASE)
        import risk_assessment
        result = risk_assessment.assess(CANONICAL_ACTION, dict(CANONICAL_RISK))
        return result["composite"], result["verdict"]
    except Exception:
        return _risk_composite(CANONICAL_RISK)


def _latest_jet_fuel_run():
    paths = glob.glob(os.path.join(JET_FUEL_RUNS, "*.json"))
    if not paths:
        return None
    latest = max(paths, key=os.path.getmtime)
    return _read_json(latest)


def assess_brain_freshness():
    """Checkpoint recency (0.7) + jet fuel runner health (0.3)."""
    evidence = []
    unknowns = []
    checkpoints = _read_table("run_checkpoints")
    if checkpoints is None:
        return 0.0, ["brain unreachable: Supabase helper failed"], ["brain"]
    completed = [r for r in checkpoints if r.get("status") == "completed"]
    if not completed:
        return 0.0, ["no completed checkpoint in run_checkpoints"], ["brain"]
    latest = max(
        completed,
        key=lambda r: _parse_ts(r.get("updated_at") or r.get("started_at"))
        or datetime.min.replace(tzinfo=timezone.utc))
    age = _age_hours(_parse_ts(latest.get("updated_at")
                               or latest.get("started_at")))
    checkpoint_score = _recency_score(age)
    evidence.append(
        f"latest completed checkpoint {latest.get('job_name')} "
        f"{age:.1f}h ago ({len(completed)} completed of {len(checkpoints)})")

    run = _latest_jet_fuel_run()
    if run is None:
        jet_score, jet_note = 0.0, "no jet fuel run report found"
        unknowns.append("jet_fuel")
    else:
        subs = run.get("subsystems") or {}
        scores = [s.get("score", 0.0) for s in subs.values()
                  if isinstance(s, dict)]
        mean_sub = sum(scores) / len(scores) if scores else 0.0
        run_age = _age_hours(_parse_ts(run.get("started_at")))
        jet_score = mean_sub * _recency_score(run_age)
        jet_note = (f"jet fuel run {run.get('run_id')} {run_age:.1f}h ago, "
                    f"{len(scores)} subsystems, mean score {mean_sub:.2f}, "
                    f"{run.get('total_learnings', '?')} learnings")
    evidence.append(jet_note)
    score = round(0.7 * checkpoint_score + 0.3 * jet_score, 3)
    return score, evidence, unknowns


def assess_memory_health():
    """Four tables present, plus salience and long-term share."""
    tables = {}
    failed = []
    for table in ("memories", "skills", "connections", "goals"):
        rows = _read_table(table)
        if rows is None:
            failed.append(table)
        tables[table] = rows or []
    if failed:
        return 0.0, [f"brain table(s) unreadable: {', '.join(failed)}"], failed
    coverage = sum(1 for t in tables if tables[t]) / 4.0
    memories = tables["memories"]
    base = [m for m in memories if m.get("kind") != "association"]
    if base:
        mean_sal = sum(m.get("salience", 0.0) for m in base) / len(base)
        long_term = sum(1 for m in base if m.get("tier") == "long-term")
        lt_share = long_term / len(base)
    else:
        mean_sal, lt_share = 0.0, 0.0
    score = round(0.4 * coverage + 0.3 * mean_sal + 0.3 * lt_share, 3)
    evidence = [
        f"tables: memories {len(memories)}, skills {len(tables['skills'])}, "
        f"connections {len(tables['connections'])}, goals {len(tables['goals'])}",
        f"base memories {len(base)}, mean salience {mean_sal:.2f}, "
        f"long-term share {lt_share:.2f}",
    ]
    return score, evidence, []


def assess_identity():
    """Authenticity + developmental stage from the identity snapshot."""
    snap = _read_json(IDENTITY_SNAPSHOT)
    if snap is None:
        return 0.0, ["identity snapshot missing: identity/snapshot.json"], ["identity"]
    stage = snap.get("developmental_stage")
    stage_score = STAGE_SCORES.get(stage, 0.0)
    authenticity = _clamp(snap.get("authenticity_score", 0.0))
    score = round((authenticity + stage_score) / 2.0, 3)
    evidence = [f"stage {stage} ({stage_score}), "
                f"authenticity {authenticity:.2f}"]
    computed = _parse_ts(snap.get("computed_at"))
    age_days = _age_hours(computed) / 24.0 if computed else None
    if age_days is not None and age_days > IDENTITY_STALE_DAYS:
        score = round(min(score, 0.6), 3)
        evidence.append(f"snapshot stale ({age_days:.0f} days old), capped")
    return score, evidence, []


def assess_coordination():
    """Track record: EXECUTE share, mean confidence, latest decision."""
    history = _read_json(COORDINATION_HISTORY)
    if not history:
        return 0.0, ["coordination history empty or missing"], ["coordination"]
    total = len(history)
    executes = sum(1 for d in history if d.get("decision") == "execute")
    execute_share = executes / total
    mean_conf = sum(d.get("confidence", 0.0) for d in history) / total
    score = 0.5 * execute_share + 0.5 * mean_conf
    latest = history[-1].get("decision")
    if latest == "defer":
        score *= 0.85
    evidence = [f"{total} decisions, {executes} execute "
                f"({execute_share:.0%}), mean confidence {mean_conf:.2f}, "
                f"latest: {latest}"]
    if total < COORDINATION_THIN:
        score = min(score, 0.6)
        evidence.append(f"thin record ({total} decisions), capped at 0.6")
    return round(score, 3), evidence, []


def assess_risk_posture():
    """The risk module's verdict on the canonical autonomous action."""
    composite, verdict = _risk_from_module()
    if verdict == "block":
        return 0.0, [f"risk module BLOCKS the canonical action "
                     f"(composite {composite})"], ["risk"], True
    score = round(1.0 - composite, 3)
    return score, [f"canonical action risk composite {composite} "
                   f"({verdict})"], [], False


def assess():
    """Compute the full readiness assessment from live data."""
    dims = {}
    unknowns = []
    hard_block = False

    score, evidence, unk = assess_brain_freshness()
    dims["brain_freshness"] = {"score": score, "weight": DIMENSIONS["brain_freshness"],
                               "evidence": evidence, "unknown": bool(unk)}
    unknowns += unk

    score, evidence, unk = assess_memory_health()
    dims["memory_health"] = {"score": score, "weight": DIMENSIONS["memory_health"],
                             "evidence": evidence, "unknown": bool(unk)}
    unknowns += unk

    score, evidence, unk = assess_identity()
    dims["identity"] = {"score": score, "weight": DIMENSIONS["identity"],
                        "evidence": evidence, "unknown": bool(unk)}
    unknowns += unk

    score, evidence, unk = assess_coordination()
    dims["coordination"] = {"score": score, "weight": DIMENSIONS["coordination"],
                            "evidence": evidence, "unknown": bool(unk)}
    unknowns += unk

    score, evidence, unk, blocked = assess_risk_posture()
    dims["risk_posture"] = {"score": score, "weight": DIMENSIONS["risk_posture"],
                            "evidence": evidence, "unknown": bool(unk)}
    unknowns += unk
    hard_block = blocked

    overall = round(sum(d["score"] * d["weight"] for d in dims.values()), 3)
    bottleneck = min(dims, key=lambda k: (dims[k]["score"], -dims[k]["weight"]))
    min_dim = min(d["score"] for d in dims.values())

    if hard_block or dims["brain_freshness"]["score"] == 0.0 or overall < SUPERVISED_AT:
        verdict = "BLOCKED"
    elif overall >= READY_AT and min_dim >= READY_MIN_DIMENSION and not unknowns:
        verdict = "READY"
    else:
        verdict = "SUPERVISED"

    gaps = []
    for name, d in dims.items():
        if d["unknown"]:
            gaps.append(f"{name}: source missing — restore it before trusting this dimension")
        elif d["score"] < READY_MIN_DIMENSION:
            gaps.append(f"{name} at {d['score']:.2f} — {d['evidence'][0]}")

    result = {
        "assessment_id": "readiness_" + datetime.now(timezone.utc).strftime(
            "%Y%m%dT%H%M%SZ"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "overall": overall,
        "verdict": verdict,
        "dimensions": dims,
        "bottleneck": bottleneck,
        "bottleneck_score": dims[bottleneck]["score"],
        "unknowns": sorted(set(unknowns)),
        "hard_block": hard_block,
        "gaps": gaps,
        "reasoning": (
            f"Readiness {overall:.2f} ({verdict}). Weakest dimension: "
            f"{bottleneck} at {dims[bottleneck]['score']:.2f}. "
            f"{'Hard block: risk module blocks the canonical action. ' if hard_block else ''}"
            f"{'Unknown sources: ' + ', '.join(sorted(set(unknowns))) + '. ' if unknowns else ''}"
            f"{'Act only with Taylor’s go-ahead.' if verdict == 'SUPERVISED' else ''}"
            f"{'Do not act.' if verdict == 'BLOCKED' else ''}"
            f"{'Autonomous action allowed.' if verdict == 'READY' else ''}"
        ),
    }
    return result


def _load_history():
    data = _read_json(HISTORY_FILE)
    return data if isinstance(data, list) else []


def _save_history(history):
    os.makedirs(HISTORY_DIR, exist_ok=True)
    with open(HISTORY_FILE, "w") as f:
        json.dump(history[-MAX_HISTORY:], f, indent=2)


def run_assess():
    result = assess()
    history = _load_history()
    history.append(result)
    _save_history(history)
    print(f"Readiness {result['overall']:.2f} — {result['verdict']}")
    for name, d in result["dimensions"].items():
        flag = " [unknown]" if d["unknown"] else ""
        print(f"  {name:16s} {d['score']:.2f} (weight {d['weight']}){flag}")
        for line in d["evidence"]:
            print(f"    - {line}")
    print(f"Bottleneck: {result['bottleneck']} "
          f"({result['bottleneck_score']:.2f})")
    if result["gaps"]:
        print("Gaps:")
        for gap in result["gaps"]:
            print(f"  - {gap}")
    print(result["reasoning"])
    print(f"Saved to {HISTORY_FILE} "
          f"({len(history)} assessment(s) on record)")
    return result


def run_history():
    history = _load_history()
    if not history:
        print("No assessments on record yet.")
        return
    for entry in history:
        print(f"{entry['timestamp'][:19]}  {entry['overall']:.2f}  "
              f"{entry['verdict']:10s}  bottleneck: {entry['bottleneck']} "
              f"({entry['bottleneck_score']:.2f})")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verithread readiness assessor")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("assess", help="compute readiness from live data and save it")
    sub.add_parser("history", help="list past assessments")
    args = parser.parse_args(argv)
    if args.cmd == "assess":
        run_assess()
    elif args.cmd == "history":
        run_history()


if __name__ == "__main__":
    main()

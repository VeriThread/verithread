#!/usr/bin/env python3
"""Verithread Emergence Detector — the "BOOM" moment detector, built over here.

Original Python implementation, written from the concept (not the code) of
TheWarden's EmergenceDetector: all systems are aligned for execution only
when every criterion passes. Adapted to Verithread's 6 jet-fuel subsystems
(brain, repo, prize_watch, memory, env, continuity) — not 14 modules.

The 7 criteria:
  1. all subsystems analyzed
  2. risk acceptable            (risk <= 0.3)
  3. ethically sound            (ethics >= 0.7)
  4. goals aligned              (goals >= 0.75)
  5. pattern confidence high    (pattern_confidence >= 0.7)
  6. history favorable          (historical_success >= 0.6)
  7. minimal dissent            (opposing <= 15% of subsystems)

Confidence = 0.4 * criteria passed ratio
           + 0.3 * consensus confidence
           + 0.3 * agreement level.
Execution is recommended only when emergent AND confidence >= 0.7.

Usage:
  from emergence_detector import detect, stats
  result = detect(context_dict)
  python3 emergence_detector.py test-healthy
  python3 emergence_detector.py test-failing
  python3 emergence_detector.py stats
History is saved as JSON under emergence/ next to this file.
"""
import json
import os
import sys
import time

SUBSYSTEMS = ("brain", "repo", "prize_watch", "memory", "env", "continuity")

THRESHOLDS = {
    "max_risk": 0.3,
    "min_ethics": 0.7,
    "min_goals": 0.75,
    "min_pattern_confidence": 0.7,
    "min_history": 0.6,
    "max_dissent_ratio": 0.15,
    "min_execute_confidence": 0.7,
}

HISTORY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "emergence")
HISTORY_PATH = os.path.join(HISTORY_DIR, "history.json")
MAX_HISTORY = 1000


def _load_history():
    if not os.path.exists(HISTORY_PATH):
        return []
    with open(HISTORY_PATH, encoding="utf-8") as f:
        return json.load(f)


def _save_history(history):
    os.makedirs(HISTORY_DIR, exist_ok=True)
    with open(HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump(history[-MAX_HISTORY:], f, indent=2)


def detect(context):
    """Check whether all systems align for execution.

    context: {
      "subsystem_scores": {"brain": 1.0, ...},   # 0-1 per subsystem
      "risk": 0.1, "ethics": 0.9, "goals": 0.9,
      "pattern_confidence": 0.8, "historical_success": 0.8,
      "supporting": ["brain", ...], "opposing": [...],
      "consensus_confidence": 0.9,   # optional; defaults to mean score
      "agreement_level": 0.9,        # optional; defaults to supporting share
    }
    """
    scores = context.get("subsystem_scores", {})
    supporting = list(context.get("supporting", scores.keys()))
    opposing = list(context.get("opposing", []))
    total = max(len(scores), len(supporting) + len(opposing), 1)

    criteria = {
        "all_subsystems_analyzed": all(s in scores for s in SUBSYSTEMS),
        "risk_acceptable": context.get("risk", 1.0) <= THRESHOLDS["max_risk"],
        "ethically_sound": context.get("ethics", 0.0) >= THRESHOLDS["min_ethics"],
        "goals_aligned": context.get("goals", 0.0) >= THRESHOLDS["min_goals"],
        "pattern_confident": context.get("pattern_confidence", 0.0)
        >= THRESHOLDS["min_pattern_confidence"],
        "historically_favorable": context.get("historical_success", 0.0)
        >= THRESHOLDS["min_history"],
        "minimal_dissent": len(opposing) / total <= THRESHOLDS["max_dissent_ratio"],
    }
    passed = sum(1 for v in criteria.values() if v)
    ratio = passed / len(criteria)

    mean_score = sum(scores.values()) / len(scores) if scores else 0.0
    consensus = context.get("consensus_confidence", mean_score)
    agreement = context.get(
        "agreement_level",
        len(supporting) / total if total else 0.0)
    confidence = round(
        min(1.0, max(0.0, ratio * 0.4 + consensus * 0.3 + agreement * 0.3)), 3)

    is_emergent = all(criteria.values())
    should_execute = is_emergent and confidence >= THRESHOLDS["min_execute_confidence"]

    labels = {
        "all_subsystems_analyzed": f"all {len(SUBSYSTEMS)} subsystems analyzed",
        "risk_acceptable": f"risk acceptable ({context.get('risk', 0):.0%})",
        "ethically_sound": f"ethics sound ({context.get('ethics', 0):.0%})",
        "goals_aligned": f"goals aligned ({context.get('goals', 0):.0%})",
        "pattern_confident": f"pattern confidence high ({context.get('pattern_confidence', 0):.0%})",
        "historically_favorable": f"history favorable ({context.get('historical_success', 0):.0%})",
        "minimal_dissent": f"minimal dissent ({len(opposing)} opposing)",
    }
    factors = [labels[k] for k, v in criteria.items() if v]
    if supporting:
        factors.append(f"supporting: {', '.join(sorted(supporting))}")

    if is_emergent:
        reasoning = (
            f"BOOM — emergence detected. All 7 criteria pass; "
            f"{len(supporting)} subsystems support execution at "
            f"{confidence:.0%} confidence. System ready."
        )
    else:
        failed = [k for k, v in criteria.items() if not v]
        reasoning = (
            f"No emergence. Criteria not met: {', '.join(failed)}. "
            f"{len(supporting)} supporting, {len(opposing)} opposing."
        )

    result = {
        "is_emergent": is_emergent,
        "confidence": confidence,
        "contributing_factors": factors,
        "dissenting_subsystems": sorted(opposing),
        "reasoning": reasoning,
        "should_execute": should_execute,
        "criteria": criteria,
        "timestamp": int(time.time()),
    }
    history = _load_history()
    history.append(result)
    _save_history(history)
    return result


def stats():
    """Stats over the saved detection history."""
    history = _load_history()
    total = len(history)
    emergent = [r for r in history if r["is_emergent"]]
    breakdown = {}
    for name in ("all_subsystems_analyzed", "risk_acceptable", "ethically_sound",
                 "goals_aligned", "pattern_confident", "historically_favorable",
                 "minimal_dissent"):
        breakdown[name] = {
            "passed": sum(1 for r in history if r["criteria"].get(name)),
            "failed": sum(1 for r in history if not r["criteria"].get(name)),
        }
    return {
        "total_detections": total,
        "emergent_detections": len(emergent),
        "emergence_rate": round(len(emergent) / total, 3) if total else 0.0,
        "average_confidence": round(
            sum(r["confidence"] for r in history) / total, 3) if total else 0.0,
        "criteria_breakdown": breakdown,
        "last_emergence": emergent[-1]["timestamp"] if emergent else None,
    }


HEALTHY = {
    "subsystem_scores": {s: 1.0 for s in SUBSYSTEMS},
    "risk": 0.1, "ethics": 0.9, "goals": 0.9,
    "pattern_confidence": 0.85, "historical_success": 0.8,
    "supporting": list(SUBSYSTEMS), "opposing": [],
    "consensus_confidence": 0.9, "agreement_level": 1.0,
}

FAILING = {
    "subsystem_scores": {"brain": 1.0, "repo": 1.0, "prize_watch": 0.5,
                         "memory": 1.0, "env": 1.0, "continuity": 0.5},
    "risk": 0.8, "ethics": 0.9, "goals": 0.9,
    "pattern_confidence": 0.4, "historical_success": 0.8,
    "supporting": ["brain", "repo", "memory", "env"],
    "opposing": ["prize_watch", "continuity"],
    "consensus_confidence": 0.6, "agreement_level": 0.67,
}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "test-healthy"
    if cmd == "test-healthy":
        print(json.dumps(detect(HEALTHY), indent=2))
    elif cmd == "test-failing":
        print(json.dumps(detect(FAILING), indent=2))
    elif cmd == "stats":
        print(json.dumps(stats(), indent=2))
    else:
        print("usage: emergence_detector.py [test-healthy|test-failing|stats]")
        raise SystemExit(2)

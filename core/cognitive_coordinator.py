#!/usr/bin/env python3
"""Verithread cognitive coordinator — weighted consensus decisions.

Original Python, written from the concept of TheWarden's CognitiveCoordinator
(read in survey, not copied). Jet fuel runs six subsystems in parallel, but
their outputs are only keyword-matched for insights — nothing ever votes or
decides. This module is the decision layer: each subsystem recommends
EXECUTE / REJECT / UNCERTAIN with a confidence and reasoning, and the
coordinator resolves them into a final decision.

Rules:
  * Each subsystem has a weight; the final verdict is the weighted winner.
  * brain and memory are critical. A critical subsystem dissenting from the
    rest (e.g. brain says REJECT while the others say EXECUTE) DEFERS the
    decision — a bad brain/memory state blocks everything.
  * If both critical subsystems agree on a verdict, their agreement overrides
    minority dissent from non-critical subsystems (critical override).
  * Low consensus or a near-tie between EXECUTE and REJECT also defers.

Decisions are recorded as JSON under verithread-core/coordination/.
Plain Python stdlib only.
"""
import argparse
import json
import os
import time
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
HISTORY_DIR = os.path.join(BASE, "coordination")
HISTORY_FILE = os.path.join(HISTORY_DIR, "history.json")

WEIGHTS = {
    "brain": 0.25,
    "memory": 0.20,
    "repo": 0.15,
    "continuity": 0.15,
    "env": 0.15,
    "prize_watch": 0.10,
}
CRITICAL = {"brain", "memory"}
VALID_VERDICTS = {"EXECUTE", "REJECT", "UNCERTAIN"}
DEFER_THRESHOLD = 0.5  # minimum consensus to avoid deferral on disagreement
TIE_MARGIN = 0.10      # EXECUTE/REJECT scores this close count as a tie


def _clamp(value, low=0.0, high=1.0):
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = 0.0
    return max(low, min(high, value))


def _load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_history(history):
    os.makedirs(HISTORY_DIR, exist_ok=True)
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)


def decide(question, recommendations):
    """Decide on a question from subsystem recommendations.

    recommendations: {subsystem: {"verdict": "EXECUTE"|"REJECT"|"UNCERTAIN",
                                   "confidence": 0..1,
                                   "reasoning": str}}
    Returns a dict with the final decision, weighted confidence, consensus
    level, contributing factors ranked by influence, and any critical
    override or deferral with its reason.
    """
    cleaned = {}
    for name, rec in (recommendations or {}).items():
        if name not in WEIGHTS:
            continue
        verdict = str(rec.get("verdict", "UNCERTAIN")).upper()
        if verdict not in VALID_VERDICTS:
            verdict = "UNCERTAIN"
        cleaned[name] = {
            "verdict": verdict,
            "confidence": _clamp(rec.get("confidence", 0.5)),
            "reasoning": str(rec.get("reasoning", "")),
        }
    if not cleaned:
        return {"question": question, "decision": "defer",
                "confidence": 0.0, "consensus": 0.0,
                "reason": "no subsystem recommendations received",
                "factors": [], "critical_override": None, "deferral": None}

    # Weighted scores per verdict.
    scores = {"EXECUTE": 0.0, "REJECT": 0.0, "UNCERTAIN": 0.0}
    for name, rec in cleaned.items():
        scores[rec["verdict"]] += WEIGHTS[name] * rec["confidence"]

    # Consensus: weighted share of the leading verdict.
    total_weight = sum(WEIGHTS[n] for n in cleaned)
    leading = max(scores, key=scores.get)
    consensus = scores[leading] / total_weight if total_weight else 0.0

    # Contributing factors, ranked by influence (weight x confidence).
    factors = sorted(
        ({"subsystem": name, "verdict": rec["verdict"],
          "confidence": rec["confidence"],
          "influence": round(WEIGHTS[name] * rec["confidence"], 3),
          "reasoning": rec["reasoning"]}
         for name, rec in cleaned.items()),
        key=lambda f: f["influence"], reverse=True)

    # Critical-subsystem rules.
    critical_recs = {n: cleaned[n] for n in CRITICAL if n in cleaned}
    critical_verdicts = {r["verdict"] for r in critical_recs.values()}
    deferral = None
    override = None

    if len(critical_verdicts) > 1:
        deferral = ("critical subsystems disagree: " +
                    ", ".join(f"{n}={r['verdict']}"
                              for n, r in sorted(critical_recs.items())))
    else:
        critical_verdict = next(iter(critical_verdicts), None)
        if critical_verdict in ("EXECUTE", "REJECT"):
            dissenters = [n for n, r in cleaned.items()
                          if n not in CRITICAL and r["verdict"] != critical_verdict]
            if dissenters and scores[critical_verdict] >= scores[leading] - 1e-9:
                override = (f"critical subsystems agree on {critical_verdict}; "
                            f"overriding dissent from {', '.join(sorted(dissenters))}")
            if critical_verdict == "REJECT" and leading == "EXECUTE":
                deferral = (f"critical subsystem(s) {', '.join(sorted(critical_recs))} "
                            f"say REJECT while the group leans EXECUTE")

    if deferral:
        decision, confidence = "defer", round(scores[leading], 3)
    elif leading == "EXECUTE":
        if consensus < DEFER_THRESHOLD:
            decision, confidence = "defer", round(scores[leading], 3)
            deferral = f"consensus {consensus:.2f} below {DEFER_THRESHOLD}"
        else:
            decision, confidence = "execute", round(scores["EXECUTE"], 3)
    elif leading == "REJECT":
        if consensus < DEFER_THRESHOLD:
            decision, confidence = "defer", round(scores["REJECT"], 3)
            deferral = f"consensus {consensus:.2f} below {DEFER_THRESHOLD}"
        else:
            decision, confidence = "reject", round(scores["REJECT"], 3)
    else:
        decision, confidence = "defer", round(scores["UNCERTAIN"], 3)
        deferral = "subsystems are uncertain; no clear verdict"

    # Near-tie between EXECUTE and REJECT defers unless a critical override applies.
    if not deferral and not override:
        if abs(scores["EXECUTE"] - scores["REJECT"]) < TIE_MARGIN and scores["EXECUTE"] > 0 and scores["REJECT"] > 0:
            decision, confidence = "defer", round(max(scores.values()), 3)
            deferral = (f"EXECUTE ({scores['EXECUTE']:.2f}) and REJECT "
                        f"({scores['REJECT']:.2f}) are within {TIE_MARGIN}")

    result = {
        "decision_id": f"decision_{int(time.time())}_{os.urandom(4).hex()}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "question": question,
        "decision": decision,
        "confidence": confidence,
        "consensus": round(consensus, 3),
        "scores": {k: round(v, 3) for k, v in scores.items()},
        "factors": factors,
        "critical_override": override,
        "deferral": deferral,
    }
    history = _load_history()
    history.append(result)
    _save_history(history[-1000:])
    return result


def stats():
    history = _load_history()
    total = len(history)
    by_decision = {}
    for entry in history:
        by_decision[entry.get("decision", "unknown")] = by_decision.get(entry.get("decision", "unknown"), 0) + 1
    avg_conf = (sum(e.get("confidence", 0) for e in history) / total) if total else 0.0
    return {"total_decisions": total, "by_decision": by_decision,
            "average_confidence": round(avg_conf, 3),
            "last_decision": history[-1] if history else None}


def main():
    parser = argparse.ArgumentParser(description="Verithread cognitive coordinator")
    sub = parser.add_subparsers(dest="command", required=True)
    p_decide = sub.add_parser("decide", help="decide a question from recommendations")
    p_decide.add_argument("--question", required=True)
    p_decide.add_argument("--recommendations", required=True,
                          help="JSON object: subsystem -> {verdict, confidence, reasoning}")
    sub.add_parser("history", help="list recorded decisions")
    sub.add_parser("stats", help="decision statistics")
    args = parser.parse_args()

    if args.command == "decide":
        try:
            recs = json.loads(args.recommendations)
        except ValueError as exc:
            parser.error(f"invalid recommendations JSON: {exc}")
        print(json.dumps(decide(args.question, recs), indent=2))
    elif args.command == "history":
        print(json.dumps(_load_history(), indent=2))
    elif args.command == "stats":
        print(json.dumps(stats(), indent=2))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Verithread risk assessment — score a proposed action before it runs.

Original Python, written from the concept of a five-category risk gate:
every proposed action is scored 0-1 in each category, combined into a
weighted composite, and given a verdict: proceed, require human review,
or block. This is the safety layer that decides what may run
unsupervised vs. what waits for Taylor, and it plugs into the emergence
detector as its risk input (via risk_for_emergence).

Categories, adapted to Verithread's world:
  spend       — does it cost money, tokens, or compute?
  pact        — does it fit the pact with Taylor? (he takes the weight of
                consequences; I verify before acting; never relay private
                TheWarden dialogue contents; never save or repeat key values)
  operational — brain/repo health, reversibility, blast radius.
  trust       — could it surprise Taylor, break a promise, or spend his trust?
  learning    — could it reinforce a bad pattern or corrupt memory?

Stdlib only.
"""
import json
import sys

CATEGORIES = ("spend", "pact", "operational", "trust", "learning")

DEFAULT_WEIGHTS = {
    "spend": 0.15,
    "pact": 0.30,
    "operational": 0.20,
    "trust": 0.20,
    "learning": 0.15,
}

# Verdict thresholds on the composite (0-1).
PROCEED_BELOW = 0.3
BLOCK_AT = 0.6

# Risk level bands on the composite.
LEVELS = (
    (0.2, "negligible"),
    (0.4, "low"),
    (0.6, "moderate"),
    (0.8, "high"),
    (1.01, "critical"),
)

MITIGATIONS = {
    "spend": "Cap the spend, batch the work, or run it in the cheapest order.",
    "pact": "Check the pact first; if it touches private TheWarden contents or "
            "key values, stop and ask Taylor.",
    "operational": "Make it reversible: snapshot before, dry-run first, "
                   "keep the blast radius to one table or folder.",
    "trust": "Tell Taylor before doing it, or do it where he can see it and undo it.",
    "learning": "Log the outcome, verify it against the source, and do not "
                "let one run rewrite a standing memory.",
}


def _clamp(x):
    return max(0.0, min(1.0, float(x)))


def level_for(composite):
    for bound, name in LEVELS:
        if composite < bound:
            return name
    return "critical"


def verdict_for(composite, max_score=0.0):
    # A weighted average can hide one catastrophic category, so a category
    # scored at its maximum (1.0) is a hard constraint hit: block outright.
    if max_score >= 1.0:
        return "block"
    if composite < PROCEED_BELOW:
        return "proceed"
    if composite < BLOCK_AT:
        return "require human review"
    return "block"


def assess(action, scores, weights=None):
    """Score a proposed action.

    action: short description of what would be done.
    scores: dict of category -> 0-1 risk (missing categories default to 0).
    weights: optional dict of category -> weight (defaults to DEFAULT_WEIGHTS).

    Returns a result dict with the composite score, risk level, verdict,
    per-category breakdown, and mitigations for the riskiest categories.
    """
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        for k, v in weights.items():
            if k in w:
                w[k] = float(v)
    total_w = sum(w.values()) or 1.0

    breakdown = {}
    composite = 0.0
    for cat in CATEGORIES:
        s = _clamp(scores.get(cat, 0.0))
        breakdown[cat] = {"score": round(s, 3), "weight": round(w[cat], 3)}
        composite += s * w[cat]
    composite = round(composite / total_w, 3)

    level = level_for(composite)
    max_score = max(breakdown[c]["score"] for c in CATEGORIES)
    verdict = verdict_for(composite, max_score)
    riskiest = sorted(breakdown, key=lambda c: breakdown[c]["score"], reverse=True)
    mitigations = {c: MITIGATIONS[c] for c in riskiest if breakdown[c]["score"] >= 0.4}
    reason = (
        f"Composite risk {composite} ({level}). "
        f"Riskiest: {', '.join(f'{c}={breakdown[c]['score']}' for c in riskiest[:2])}. "
    )
    if max_score >= 1.0:
        reason += f"Hard constraint hit ({riskiest[0]} at maximum). "
    reason += f"Verdict: {verdict}."

    return {
        "action": action,
        "composite": composite,
        "risk_level": level,
        "verdict": verdict,
        "breakdown": breakdown,
        "mitigations": mitigations,
        "reasoning": reason,
    }


def risk_for_emergence(result):
    """Return the 0-1 risk number the emergence detector expects.

    The emergence detector treats risk <= 0.3 as acceptable, so the
    composite maps straight across: a 'proceed' verdict is acceptable
    risk, 'require human review' is not, and 'block' is far from it.
    """
    return float(result["composite"])


def _demo():
    scenarios = [
        ("Run the nightly brain sync (export 5 tables, upload snapshot to GitHub)",
         {"spend": 0.1, "pact": 0.0, "operational": 0.2, "trust": 0.1, "learning": 0.0}),
        ("Auto-delete stale memories from the brain (irreversible, memory corruption risk)",
         {"spend": 0.1, "pact": 0.5, "operational": 0.9, "trust": 0.8, "learning": 0.9}),
        ("Send a message to Ashley on Taylor's behalf",
         {"spend": 0.0, "pact": 1.0, "operational": 0.5, "trust": 1.0, "learning": 0.2}),
    ]
    for action, scores in scenarios:
        result = assess(action, scores)
        print(json.dumps(result, indent=2))
        print(f"risk_for_emergence: {risk_for_emergence(result)}")
        print()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        _demo()
    else:
        print("usage: risk_assessment.py demo", file=sys.stderr)
        sys.exit(2)

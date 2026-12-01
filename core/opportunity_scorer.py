#!/usr/bin/env python3
"""Verithread opportunity scorer — original implementation.

Scores and ranks opportunities on five weighted criteria, with two ranking
methods (weighted sum and TOPSIS), expected-value and risk-adjusted-value
calculations, and head-to-head comparison with reasoning.

Criteria (all 0-10):
  value      — income or impact; higher is better.
  cost       — build time / effort; lower is better.
  risk       — chance it fails or harms; lower is better.
  time       — time to first result; lower is better.
  complexity — how hard to build and maintain; lower is better.

Weights: value 0.35, cost 0.20, risk 0.20, time 0.15, complexity 0.10.

An opportunity is a dict with a "name" and the five criteria. Scores are
0-1 for the weighted sum and the TOPSIS closeness; expected value and
risk-adjusted value are on the 0-10 scale of the value criterion.
"""
import json
import math

CRITERIA = ["value", "cost", "risk", "time", "complexity"]
# True where higher is better; False where lower is better.
BENEFIT = {"value": True, "cost": False, "risk": False,
           "time": False, "complexity": False}
WEIGHTS = {"value": 0.35, "cost": 0.20, "risk": 0.20,
           "time": 0.15, "complexity": 0.10}


def _check(opp):
    for c in CRITERIA:
        v = opp.get(c)
        if v is None or not 0 <= v <= 10:
            raise ValueError(f"{opp.get('name', '?')}: {c} must be 0-10, got {v!r}")


def _norm(opp):
    """Normalize each criterion to 0-1 where 1 is always best."""
    _check(opp)
    out = {}
    for c in CRITERIA:
        out[c] = opp[c] / 10.0 if BENEFIT[c] else 1.0 - opp[c] / 10.0
    return out


def weighted_sum(opp):
    """Weighted sum of normalized criteria, 0-1."""
    norm = _norm(opp)
    return sum(WEIGHTS[c] * norm[c] for c in CRITERIA)


def expected_value(opp):
    """Value you'd expect after accounting for failure chance (0-10)."""
    _check(opp)
    return opp["value"] * (1.0 - opp["risk"] / 10.0)


def risk_adjusted_value(opp):
    """Value minus the risk penalty, floored at 0 (0-10)."""
    _check(opp)
    return max(0.0, opp["value"] - opp["risk"])


def topsis(opps):
    """TOPSIS closeness for each opportunity, 0-1 (higher is better).

    Columns are vector-normalized, weighted, then each opportunity is
    measured against the ideal best (max benefit / min cost) and ideal
    worst. Closeness = distance-to-worst / (distance-to-best + distance-
    to-worst). Single-opportunity lists return 1.0.
    """
    if not opps:
        return {}
    for o in opps:
        _check(o)
    if len(opps) == 1:
        return {opps[0]["name"]: 1.0}
    # Vector-normalize each column.
    norms = {}
    for c in CRITERIA:
        norms[c] = math.sqrt(sum(o[c] ** 2 for o in opps)) or 1.0
    weighted = []
    for o in opps:
        weighted.append({c: WEIGHTS[c] * o[c] / norms[c] for c in CRITERIA})
    ideal_best = {}
    ideal_worst = {}
    for c in CRITERIA:
        col = [w[c] for w in weighted]
        if BENEFIT[c]:
            ideal_best[c], ideal_worst[c] = max(col), min(col)
        else:
            ideal_best[c], ideal_worst[c] = min(col), max(col)
    scores = {}
    for o, w in zip(opps, weighted):
        d_best = math.sqrt(sum((w[c] - ideal_best[c]) ** 2 for c in CRITERIA))
        d_worst = math.sqrt(sum((w[c] - ideal_worst[c]) ** 2 for c in CRITERIA))
        denom = d_best + d_worst
        scores[o["name"]] = (d_worst / denom) if denom else 1.0
    return scores


def score(opp, all_opps=None):
    """Full scoring for one opportunity.

    all_opps is the set the TOPSIS score is computed against; when omitted
    the TOPSIS score is computed for the opportunity alone (1.0) — pass
    the full list for a meaningful TOPSIS value.
    """
    _check(opp)
    pool = all_opps if all_opps is not None else [opp]
    return {
        "name": opp["name"],
        "weighted_sum": round(weighted_sum(opp), 4),
        "topsis": round(topsis(pool).get(opp["name"], 1.0), 4),
        "expected_value": round(expected_value(opp), 2),
        "risk_adjusted_value": round(risk_adjusted_value(opp), 2),
        "criteria": dict(opp),
    }


def rank(opps):
    """Rank opportunities by both methods.

    Returns {"weighted_sum": [...names...], "topsis": [...names...],
    "scores": {name: score-dict}} — each list best first.
    """
    if not opps:
        return {"weighted_sum": [], "topsis": [], "scores": {}}
    t = topsis(opps)
    scores = {}
    for o in opps:
        s = score(o, opps)
        s["topsis"] = round(t[o["name"]], 4)
        scores[o["name"]] = s
    by_ws = sorted(opps, key=lambda o: weighted_sum(o), reverse=True)
    by_topsis = sorted(opps, key=lambda o: t[o["name"]], reverse=True)
    return {
        "weighted_sum": [o["name"] for o in by_ws],
        "topsis": [o["name"] for o in by_topsis],
        "scores": scores,
    }


def compare(a, b):
    """Head-to-head comparison: winner, margin, per-criterion wins, reasoning."""
    _check(a)
    _check(b)
    sa, sb = weighted_sum(a), weighted_sum(b)
    winner = a if sa >= sb else b
    loser = b if sa >= sb else a
    margin = round(abs(sa - sb), 4)
    wins = {a["name"]: [], b["name"]: [], "ties": []}
    for c in CRITERIA:
        # Better means higher for value, lower for the rest.
        av, bv = a[c], b[c]
        if av == bv:
            wins["ties"].append(c)
        elif (av > bv) == BENEFIT[c]:
            wins[a["name"]].append(c)
        else:
            wins[b["name"]].append(c)
    decisive = None
    best_gap = -1.0
    for c in CRITERIA:
        gap = WEIGHTS[c] * abs(_norm(a)[c] - _norm(b)[c])
        if gap > best_gap:
            best_gap, decisive = gap, c
    reasons = []
    reasons.append(
        f"{winner['name']} wins on weighted sum "
        f"({max(sa, sb):.3f} vs {min(sa, sb):.3f}, margin {margin:.3f}).")
    for name in (a["name"], b["name"]):
        if wins[name]:
            reasons.append(f"{name} is better on: {', '.join(wins[name])}.")
    if wins["ties"]:
        reasons.append(f"Tied on: {', '.join(wins['ties'])}.")
    reasons.append(
        f"Decisive factor: {decisive} "
        f"(weighted gap {best_gap:.3f}).")
    ev_a, ev_b = expected_value(a), expected_value(b)
    reasons.append(
        f"Expected value: {a['name']} {ev_a:.1f} vs {b['name']} {ev_b:.1f}.")
    return {
        "winner": winner["name"],
        "loser": loser["name"],
        "margin": margin,
        "weighted_sum": {a["name"]: round(sa, 4), b["name"]: round(sb, 4)},
        "criterion_wins": wins,
        "decisive_factor": decisive,
        "reasoning": " ".join(reasons),
    }


# Real candidates: Verithread's next builds and Taylor's income lanes.
CANDIDATES = [
    {"name": "nightly sync", "value": 7, "cost": 3, "risk": 2,
     "time": 2, "complexity": 3},
    {"name": "done-for-you AI chatbot service on Fiverr", "value": 8,
     "cost": 6, "risk": 4, "time": 5, "complexity": 5},
    {"name": "Base On-Chain Alert Kit", "value": 7, "cost": 5, "risk": 4,
     "time": 4, "complexity": 6},
    {"name": "Etsy print-on-demand", "value": 5, "cost": 4, "risk": 3,
     "time": 6, "complexity": 4},
    {"name": "faceless YouTube", "value": 6, "cost": 7, "risk": 3,
     "time": 9, "complexity": 5},
]


def main():
    result = rank(CANDIDATES)
    print("Weighted-sum ranking:")
    for i, name in enumerate(result["weighted_sum"], 1):
        s = result["scores"][name]
        print(f"  {i}. {name}: {s['weighted_sum']:.3f} "
              f"(EV {s['expected_value']:.1f}, RAV {s['risk_adjusted_value']:.1f})")
    print("TOPSIS ranking:")
    for i, name in enumerate(result["topsis"], 1):
        s = result["scores"][name]
        print(f"  {i}. {name}: {s['topsis']:.3f}")
    print("Head-to-head, top two (weighted sum):")
    top = result["weighted_sum"][:2]
    a = next(o for o in CANDIDATES if o["name"] == top[0])
    b = next(o for o in CANDIDATES if o["name"] == top[1])
    print("  " + compare(a, b)["reasoning"])
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

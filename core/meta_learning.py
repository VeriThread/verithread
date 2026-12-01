#!/usr/bin/env python3
"""Verithread meta-learning engine — learn how to learn.

Original Python, written from the concept of TheWarden's MetaLearningEngine
(never copied): track learning effectiveness per domain, auto-adjust learning
rates from recent performance, and evolve learning strategies over
generations. Four base strategies (aggressive, conservative, balanced,
adaptive); every five generations the top performers are bred into hybrids.

Domains are Verithread's six jet fuel subsystems (brain, repo, prize_watch,
memory, env, continuity) plus wonder types.

Honesty rule: every metric is labelled measured or estimated. A metric is
measured only when the recorded data actually supports it; anything else is
an estimate and says so. Nothing here invents a measured number.
"""
import argparse
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(HERE, "meta-learning")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
RUNS_DIR = os.path.expanduser("~/workspace/verithread-jet-fuel/runs")

DOMAINS = ["brain", "repo", "prize_watch", "memory", "env", "continuity"]
BASE_STRATEGIES = ["aggressive", "conservative", "balanced", "adaptive"]
DEFAULT_RATE = 0.5


def _load():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {
        "generation": 1,
        "domains": {},
        "strategies": {s: {"uses": 0, "wins": 0} for s in BASE_STRATEGIES},
    }


def _save(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def _domain(state, name):
    d = state["domains"].setdefault(name, {
        "records": [], "learning_rate": DEFAULT_RATE,
        "strategy": "balanced",
    })
    return d


def record(domain, learnings, insights, texts=None):
    """Record one observation for a domain. learnings/insights are counts
    from a jet fuel run; texts (optional) are the learning strings, used to
    measure retention as novelty across runs."""
    state = _load()
    d = _domain(state, domain)
    d["records"].append({
        "timestamp": time.time(),
        "learnings": int(learnings),
        "insights": int(insights),
        "texts": list(texts or []),
    })
    _save(state)
    return d


def effectiveness(domain):
    """Return the four metrics for a domain.

    effectiveness: mean learnings per record, normalised against the best
        domain mean seen so far (measured, when >=1 record).
    convergence: slope of learnings across records (measured, when >=2).
    retention: share of learning texts that are new vs. seen before
        (measured only when texts were recorded; otherwise estimated 0.5).
    adaptability: how much the domain's output varies run to run — a domain
        that responds to change scores higher (measured when >=2 records).
    """
    state = _load()
    d = state["domains"].get(domain)
    if not d or not d["records"]:
        return {m: {"value": 0.5, "source": "estimated",
                     "reason": "no records yet"}
                for m in ("effectiveness", "convergence",
                          "retention", "adaptability")}
    recs = d["records"]
    # effectiveness: mean learnings, normalised by best domain mean
    best = 1.0
    for other in state["domains"].values():
        if other["records"]:
            mean = sum(r["learnings"] for r in other["records"]) / len(other["records"])
            best = max(best, mean)
    mean = sum(r["learnings"] for r in recs) / len(recs)
    eff = {"value": round(mean / best, 2), "source": "measured",
           "reason": f"mean {mean:.1f} learnings/record, best domain mean {best:.1f}"}
    # convergence: slope across records
    if len(recs) >= 2:
        slope = (recs[-1]["learnings"] - recs[0]["learnings"]) / max(1, len(recs) - 1)
        conv = {"value": round(max(0.0, min(1.0, 0.5 + slope * 0.25)), 2),
                "source": "measured",
                "reason": f"learnings moved {recs[0]['learnings']} -> {recs[-1]['learnings']} over {len(recs)} records"}
    else:
        conv = {"value": 0.5, "source": "estimated",
                "reason": "only one record — no trend yet"}
    # retention: novelty of learning texts
    seen, novel, total = set(), 0, 0
    for r in recs:
        for t in r["texts"]:
            total += 1
            if t not in seen:
                novel += 1
                seen.add(t)
    if total:
        ret = {"value": round(novel / total, 2), "source": "measured",
               "reason": f"{novel} novel of {total} learning texts"}
    else:
        ret = {"value": 0.5, "source": "estimated",
               "reason": "no learning texts recorded — no before/after signal"}
    # adaptability: normalised spread of learnings per record
    if len(recs) >= 2:
        spread = (max(r["learnings"] for r in recs)
                  - min(r["learnings"] for r in recs))
        ad = {"value": round(max(0.0, min(1.0, 0.5 + spread * 0.1)), 2),
              "source": "measured",
              "reason": f"learnings spread {spread} across {len(recs)} records"}
    else:
        ad = {"value": 0.5, "source": "estimated",
              "reason": "only one record — no variation to measure"}
    return {"effectiveness": eff, "convergence": conv,
            "retention": ret, "adaptability": ad}


def adjust(domain):
    """Decide whether the domain's learning rate goes up, down, or stays,
    from its measured metrics. Returns the decision and why."""
    state = _load()
    d = _domain(state, domain)
    m = effectiveness(domain)
    eff = m["effectiveness"]["value"]
    conv = m["convergence"]["value"]
    measured = [m[k]["source"] == "measured"
                for k in ("effectiveness", "convergence")]
    if not any(measured):
        return {"domain": domain, "action": "stay",
                "learning_rate": d["learning_rate"], "strategy": d["strategy"],
                "reason": "no measured signal yet — hold the rate"}
    if eff >= 0.8 and conv >= 0.5:
        d["learning_rate"] = round(min(1.0, d["learning_rate"] + 0.1), 2)
        d["strategy"] = "aggressive"
        action, why = "up", "high effectiveness and non-negative trend — push harder"
    elif eff < 0.4 or conv < 0.3:
        d["learning_rate"] = round(max(0.1, d["learning_rate"] - 0.1), 2)
        d["strategy"] = "conservative"
        action, why = "down", "low effectiveness or declining trend — slow down and consolidate"
    else:
        d["strategy"] = "adaptive"
        action, why = "stay", "mid-range effectiveness — adapt per run instead of forcing a direction"
    state["strategies"].setdefault(d["strategy"], {"uses": 0, "wins": 0})
    state["strategies"][d["strategy"]]["uses"] += 1
    if action == "up":
        state["strategies"][d["strategy"]]["wins"] += 1
    _save(state)
    return {"domain": domain, "action": action,
            "learning_rate": d["learning_rate"], "strategy": d["strategy"],
            "reason": why}


def evolve():
    """Advance one generation. Every five generations, breed hybrid
    strategies from the two best-performing base strategies by win rate."""
    state = _load()
    state["generation"] += 1
    bred = []
    if state["generation"] % 5 == 0:
        ranked = sorted(
            ((name, s["wins"] / max(1, s["uses"]))
             for name, s in state["strategies"].items()
             if not name.startswith("hybrid-")),
            key=lambda kv: kv[1], reverse=True)
        top = [name for name, _ in ranked[:2]]
        if len(top) == 2:
            hybrid = f"hybrid-{top[0]}-{top[1]}"
            state["strategies"].setdefault(hybrid, {"uses": 0, "wins": 0})
            bred.append(hybrid)
    _save(state)
    return {"generation": state["generation"], "bred": bred,
            "strategies": state["strategies"]}


def seed_from_runs():
    """Record every jet fuel run report found on disk, per subsystem."""
    seeded = []
    for path in sorted(glob.glob(os.path.join(RUNS_DIR, "*.json"))):
        with open(path) as f:
            run = json.load(f)
        n_insights = len(run.get("cross_system_insights", []))
        for name, sub in run.get("subsystems", {}).items():
            ls = sub.get("learnings", [])
            record(name, len(ls), n_insights, texts=ls)
        seeded.append(os.path.basename(path))
    return seeded


def main(argv):
    p = argparse.ArgumentParser(description="Verithread meta-learning engine")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("domain")
    r.add_argument("learnings", type=int)
    r.add_argument("insights", type=int, default=0)
    e = sub.add_parser("effectiveness")
    e.add_argument("domain")
    a = sub.add_parser("adjust")
    a.add_argument("domain")
    sub.add_parser("evolve")
    sub.add_parser("seed")
    sub.add_parser("stats")
    args = p.parse_args(argv)
    if args.cmd == "record":
        d = record(args.domain, args.learnings, args.insights)
        print(f"{args.domain}: {len(d['records'])} records, rate {d['learning_rate']}, strategy {d['strategy']}")
    elif args.cmd == "effectiveness":
        print(json.dumps({args.domain: effectiveness(args.domain)}, indent=2))
    elif args.cmd == "adjust":
        print(json.dumps(adjust(args.domain), indent=2))
    elif args.cmd == "evolve":
        print(json.dumps(evolve(), indent=2))
    elif args.cmd == "seed":
        seeded = seed_from_runs()
        print(f"seeded {len(seeded)} run reports: {', '.join(seeded)}")
    elif args.cmd == "stats":
        state = _load()
        print(json.dumps({
            "generation": state["generation"],
            "domains": {k: {"records": len(v["records"]),
                            "rate": v["learning_rate"],
                            "strategy": v["strategy"]}
                        for k, v in state["domains"].items()},
            "strategies": state["strategies"],
        }, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])

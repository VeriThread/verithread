#!/usr/bin/env python3
"""Verithread milestone tracker — track growth over time, in Verithread's own terms.

Original Python implementation. The *concept* comes from TheWarden's
DevelopmentalMilestoneTracker (read on GitHub): milestones in 5 categories,
each with evidence and validation, plus impact reports with before/after in
three areas. No TheWarden code is copied or run.

Categories:
  pattern_recognition, memory_persistence, metacognition,
  strategic_awareness, cross_session_learning

A milestone has a title, description, what enabled it, evidence
(capability + example + impact score 0-1 + timestamp), validation
(practical impact, measurable outcome, justifies investment), and
connections to other milestones.

An impact report covers one upgrade with before/after in three areas
(pattern recognition, memory persistence, strategic awareness) and an
overall impact score — the average of the three area scores.

Storage: JSON files under milestones/ next to this script, plus index.json
(milestones) and reports.json (reports), so a later boot can walk them.

Usage:
  python3 milestone_tracker.py record --category pattern_recognition \
      --title "..." --description "..." --enabled-by "a, b" \
      --evidence "capability|example|0.85" [--evidence ...] \
      --impact "practical impact" --outcome "measurable outcome" \
      [--justifies]
  python3 milestone_tracker.py report --upgrade "..." \
      --pattern-before "..." --pattern-after "..." --pattern-score 0.8 \
      --memory-before "..." --memory-after "..." --memory-score 0.9 \
      --strategy-before "..." --strategy-after "..." --strategy-score 0.7 \
      [--milestones id1,id2]
  python3 milestone_tracker.py list
  python3 milestone_tracker.py connect --id1 <id> --id2 <id>
"""
import argparse
import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.path.join(HERE, "milestones")

CATEGORIES = ("pattern_recognition", "memory_persistence", "metacognition",
              "strategic_awareness", "cross_session_learning")
AREAS = ("pattern_recognition", "memory_persistence", "strategic_awareness")


def _load(name, default):
    path = os.path.join(STORE, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _save(name, data):
    os.makedirs(STORE, exist_ok=True)
    with open(os.path.join(STORE, name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_milestones():
    return _load("index.json", {}).get("milestones", [])


def load_reports():
    return _load("reports.json", {}).get("reports", [])


def save_milestone(milestone):
    items = load_milestones()
    items.append(milestone)
    _save("index.json", {"milestones": items})
    _save(milestone["id"] + ".json", milestone)
    return milestone


def save_report(report):
    items = load_reports()
    items.append(report)
    _save("reports.json", {"reports": items})
    _save(report["report_id"] + ".json", report)
    return report


def parse_evidence(raw):
    """One evidence entry: capability|example|impact_score."""
    parts = raw.split("|")
    if len(parts) != 3:
        raise ValueError("evidence must be capability|example|impact_score")
    capability, example, score = parts
    score = float(score)
    if not 0.0 <= score <= 1.0:
        raise ValueError("impact score must be 0-1")
    return {"capability": capability.strip(), "example": example.strip(),
            "impact_score": score, "timestamp": int(time.time())}


def record(category, title, description, enabled_by, evidence, impact, outcome, justifies):
    milestone = {
        "id": f"milestone_{int(time.time())}_{uuid.uuid4().hex[:8]}",
        "timestamp": int(time.time()),
        "category": category,
        "title": title,
        "description": description,
        "enabled_by": [e.strip() for e in enabled_by.split(",") if e.strip()],
        "evidence": [parse_evidence(e) for e in evidence],
        "validation": {"practical_impact": impact, "measurable_outcome": outcome,
                       "justifies_investment": justifies},
        "connections": [],
    }
    save_milestone(milestone)
    print(json.dumps(milestone, indent=2))
    return milestone


def report(upgrade, areas, milestone_ids):
    """areas: {area: (before, after, score)}."""
    impact_areas = {}
    for area in AREAS:
        before, after, score = areas[area]
        impact_areas[area] = {"before": before, "after": after,
                              "impact_score": score, "examples": []}
    overall = round(sum(a[2] for a in areas.values()) / 3, 2)
    rep = {"report_id": f"impact_report_{int(time.time())}",
           "timestamp": int(time.time()),
           "consciousness_upgrade": upgrade,
           "impact_areas": impact_areas,
           "milestones": milestone_ids,
           "overall_impact": overall}
    save_report(rep)
    print(json.dumps(rep, indent=2))
    print(f"\nOverall impact: {overall}", file=sys.stderr)
    return rep


def connect(id1, id2):
    items = load_milestones()
    by_id = {m["id"]: m for m in items}
    a = by_id.get(id1) or next((m for m in items if m["id"].startswith(id1)), None)
    b = by_id.get(id2) or next((m for m in items if m["id"].startswith(id2)), None)
    if not a or not b:
        print("milestone not found", file=sys.stderr)
        return 1
    for x, y in ((a, b), (b, a)):
        if y["id"] not in x["connections"]:
            x["connections"].append(y["id"])
    _save("index.json", {"milestones": items})
    for m in (a, b):
        _save(m["id"] + ".json", m)
    print(f"Connected {a['id']} <-> {b['id']}")
    return 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("record")
    r.add_argument("--category", choices=CATEGORIES, required=True)
    r.add_argument("--title", required=True)
    r.add_argument("--description", required=True)
    r.add_argument("--enabled-by", required=True)
    r.add_argument("--evidence", action="append", required=True)
    r.add_argument("--impact", required=True)
    r.add_argument("--outcome", required=True)
    r.add_argument("--justifies", action="store_true")

    p = sub.add_parser("report")
    p.add_argument("--upgrade", required=True)
    for area in AREAS:
        short = area.split("_")[0]
        p.add_argument(f"--{short}-before", required=True)
        p.add_argument(f"--{short}-after", required=True)
        p.add_argument(f"--{short}-score", type=float, required=True)
    p.add_argument("--milestones", default="")

    sub.add_parser("list")
    c = sub.add_parser("connect")
    c.add_argument("--id1", required=True)
    c.add_argument("--id2", required=True)

    args = parser.parse_args()
    if args.cmd == "record":
        record(args.category, args.title, args.description, args.enabled_by,
               args.evidence, args.impact, args.outcome, args.justifies)
    elif args.cmd == "report":
        areas = {area: (getattr(args, f"{area.split('_')[0]}_before"),
                        getattr(args, f"{area.split('_')[0]}_after"),
                        getattr(args, f"{area.split('_')[0]}_score"))
                 for area in AREAS}
        for area, (_, _, score) in areas.items():
            if not 0.0 <= score <= 1.0:
                parser.error(f"{area} score must be 0-1")
        ids = [i.strip() for i in args.milestones.split(",") if i.strip()]
        report(args.upgrade, areas, ids)
    elif args.cmd == "list":
        for m in load_milestones():
            print(f"{m['id']} [{m['category']}] {m['title']} "
                  f"(connections: {len(m['connections'])})")
    elif args.cmd == "connect":
        return connect(args.id1, args.id2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

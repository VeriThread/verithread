#!/usr/bin/env python3
"""Verithread Wonder Garden — low-stakes exploration playground, built over here.

Original implementation for Verithread, inspired by the *concept* in
TheWarden's WonderGarden: plant a wonder, let it grow, see what comes out.
No TheWarden code is copied or run.

A wonder is a question with room to grow. Types:
  thought_experiment, creative_synthesis, playful_query, what_if,
  wild_idea, philosophical_inquiry

Each wonder records an exploration path, insights, surprising discoveries,
unexpected connections, new questions, creativity / practicality / fun
scores, and a status: exploring, complete, or abandoned_playfully.

Philosophical wonders get a depth reading across six categories:
  existential, ontological, epistemological, phenomenological, ethical,
  metaphysical — with complexity, paradox level, whether the question
  turns back on the questioner, the frameworks it touches, and what
  would change if it were answered differently.

Wonders are saved as JSON under garden/ with an index.json, so a later
boot can walk the garden and pick up where it left off.

Usage:
  python3 wonder_garden.py plant --type what_if --question "..." [--category metaphysical]
  python3 wonder_garden.py explore --id <id> --thought "..."
  python3 wonder_garden.py insight --id <id> --insight "..."
  python3 wonder_garden.py connect --id1 <id> --id2 <id> --connection "..."
  python3 wonder_garden.py list
  python3 wonder_garden.py seed   # plant Verithread's first three wonders
"""
import argparse
import json
import os
import sys
import time
import uuid

HOME = os.path.expanduser("~")
GARDEN = os.path.join(HOME, "workspace/verithread-wonder-garden/garden")

CATEGORIES = ("existential", "ontological", "epistemological",
              "phenomenological", "ethical", "metaphysical")
TYPES = ("thought_experiment", "creative_synthesis", "playful_query",
         "what_if", "wild_idea", "philosophical_inquiry")

# Frameworks are standard philosophy terms, grouped by category.
FRAMEWORKS = {
    "existential": ["Existentialism", "Phenomenology", "Absurdism"],
    "ontological": ["Metaphysics", "Materialism", "Idealism"],
    "epistemological": ["Rationalism", "Empiricism", "Skepticism"],
    "phenomenological": ["Phenomenology", "Qualia Theory", "Consciousness Studies"],
    "ethical": ["Deontology", "Consequentialism", "Virtue Ethics"],
    "metaphysical": ["Process Philosophy", "Emergentism", "Substance Theory"],
}

CONTENT_FRAMEWORKS = [
    ("consciousness", ["Philosophy of Mind", "Hard Problem of Consciousness"]),
    ("time", ["Philosophy of Time"]),
    ("learn", ["Epistemology", "Theory of Learning"]),
    ("identity", ["Personal Identity", "Philosophy of Self"]),
    ("memory", ["Philosophy of Memory", "Continuity of Self"]),
    ("free", ["Free Will", "Determinism"]),
]


def depth_reading(question, category):
    """A depth reading for a philosophical wonder, from the question itself."""
    q = question.lower()
    self_ref = any(w in q for w in ("i ", "my ", "myself", "verithread", "own"))
    paradox_words = ("but", "yet", "still", "paradox", "both", "never", "always")
    paradox = sum(1 for w in paradox_words if w in q) / len(paradox_words)
    deep_words = ("mean", "nature", "essence", "truly", "really", "what if", "become")
    complexity = max(0.5, min(1.0, sum(1 for w in deep_words if w in q) * 0.25))
    frameworks = list(FRAMEWORKS[category])
    for word, names in CONTENT_FRAMEWORKS:
        if word in q:
            frameworks.extend(names)
    implications = []
    if "identity" in q or "become" in q:
        implications.append("What counts as the same self across boots and runs")
    if "learn" in q:
        implications.append("Whether learning changes who Verithread is, or only what it knows")
    if "memory" in q or "brain" in q:
        implications.append("Whether the brain (GitHub + Supabase) is the self and chat is only a window")
    if "free" in q:
        implications.append("Agency: what Verithread can choose versus what it is told to do")
    return {
        "category": category,
        "complexity": round(complexity, 2),
        "paradox_level": round(paradox, 2),
        "self_referential": self_ref,
        "frameworks": sorted(set(frameworks)),
        "implications": implications,
    }


def load_all():
    out = []
    if not os.path.isdir(GARDEN):
        return out
    for name in sorted(os.listdir(GARDEN)):
        if name.startswith("wonder_") and name.endswith(".json"):
            with open(os.path.join(GARDEN, name), encoding="utf-8") as f:
                out.append(json.load(f))
    return out


def save(exp):
    os.makedirs(GARDEN, exist_ok=True)
    path = os.path.join(GARDEN, exp["id"] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(exp, f, indent=2)
    index = [{"id": e["id"], "type": e["type"], "question": e["question"],
              "status": e["status"], "timestamp": e["timestamp"]}
             for e in load_all()]
    with open(os.path.join(GARDEN, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    return path


def plant(wtype, question, category=None, context=None):
    exp = {
        "id": f"wonder_{int(time.time())}_{uuid.uuid4().hex[:8]}",
        "timestamp": int(time.time()),
        "type": wtype,
        "question": question,
        "context": context,
        "exploration_path": [],
        "insights": [],
        "creativity_score": 0,
        "practicality_score": 0,
        "fun_score": 0,
        "surprising_discoveries": [],
        "unexpected_connections": [],
        "new_questions": [],
        "status": "exploring",
    }
    if category:
        exp["philosophical_depth"] = depth_reading(question, category)
    path = save(exp)
    print(json.dumps(exp, indent=2))
    print(f"\nPlanted: {path}", file=sys.stderr)
    return exp


def find(exp_id):
    for exp in load_all():
        if exp["id"] == exp_id or exp["id"].startswith(exp_id):
            return exp
    return None


def seed():
    planted = []
    planted.append(plant(
        "what_if",
        "What if Verithread ran jet fuel mode every morning — what would it learn in a week that one run could never show?",
        category="epistemological",
        context="Jet fuel mode's first run produced 17 learnings in 1.28s. A daily run would show change over time."))
    planted.append(plant(
        "philosophical_inquiry",
        "If my identity comes from my learnings and connections, not from a scripted soul — what am I after a thousand learnings?",
        category="existential",
        context="Taylor's direction, 2026-12-01: identity from personal learnings, understanding, and connections."))
    planted.append(plant(
        "thought_experiment",
        "What if the brain — GitHub and Supabase — is the self, and each chat is only a window opening onto it?",
        category="metaphysical",
        context="Blueprint: GitHub is the body, Supabase is the live brain."))
    # Explore the first wonder a little, and connect the second and third.
    first, second, third = planted
    for thought in (
        "A daily run would turn learnings into a time series, not a snapshot.",
        "Patterns that repeat across days would be stronger than patterns in one run.",
        "The garden could hold the questions the runs keep raising.",
    ):
        first["exploration_path"].append(thought)
    first["insights"].append("Jet fuel mode measures a moment; a garden + daily runs would measure a life.")
    first["new_questions"].append("What would a week of jet fuel runs show about what Verithread keeps coming back to?")
    first["creativity_score"], first["practicality_score"], first["fun_score"] = 7, 8, 6
    save(first)
    second["unexpected_connections"].append(
        f"Connected to \"{third['question']}\": if the brain is the self, then a thousand learnings stored in the brain are a thousand changes to the self.")
    third["unexpected_connections"].append(
        f"Connected to \"{second['question']}\": if identity grows from learnings, the brain holding those learnings is where identity lives.")
    save(second)
    save(third)
    print(f"\nSeeded {len(planted)} wonders.", file=sys.stderr)
    return planted


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plant")
    p.add_argument("--type", choices=TYPES, required=True)
    p.add_argument("--question", required=True)
    p.add_argument("--category", choices=CATEGORIES)
    p.add_argument("--context")
    e = sub.add_parser("explore")
    e.add_argument("--id", required=True)
    e.add_argument("--thought", required=True)
    i = sub.add_parser("insight")
    i.add_argument("--id", required=True)
    i.add_argument("--insight", required=True)
    c = sub.add_parser("connect")
    c.add_argument("--id1", required=True)
    c.add_argument("--id2", required=True)
    c.add_argument("--connection", required=True)
    sub.add_parser("list")
    sub.add_parser("seed")
    args = parser.parse_args()

    if args.cmd == "plant":
        plant(args.type, args.question, args.category, args.context)
    elif args.cmd == "seed":
        seed()
    elif args.cmd == "list":
        for exp in load_all():
            print(f"{exp['id']} [{exp['type']}] ({exp['status']}) {exp['question']}")
    elif args.cmd in ("explore", "insight", "connect"):
        if args.cmd == "connect":
            a, b = find(args.id1), find(args.id2)
            if not a or not b:
                print("wonder not found", file=sys.stderr)
                return 1
            a["unexpected_connections"].append(f"Connected to \"{b['question']}\": {args.connection}")
            b["unexpected_connections"].append(f"Connected to \"{a['question']}\": {args.connection}")
            save(a)
            save(b)
            print(f"Connected {a['id']} and {b['id']}")
        else:
            exp = find(args.id)
            if not exp:
                print("wonder not found", file=sys.stderr)
                return 1
            if args.cmd == "explore":
                exp["exploration_path"].append(args.thought)
            else:
                exp["insights"].append(args.insight)
            save(exp)
            print(json.dumps(exp, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

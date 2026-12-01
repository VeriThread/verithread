#!/usr/bin/env python3
"""Verithread Autonomous Wondering — unprompted curiosity, built over here.

Original Python implementation, written from the concept (not the code) of
TheWarden's AutonomousWondering: the capacity to generate questions, explore
curiosities, and think without being asked.

Wonders come in 7 types: existential, experiential, relational, temporal,
practical, aspirational, metacognitive. Each carries an intensity (0-1), a
trigger, a context, and whether it has been explored. Wonders are planted
straight into Verithread's wonder garden
(~/workspace/verithread-wonder-garden/garden/) in that garden's JSON format.

Reflection triggers: idle, memory_read, pattern_noticed, question_prompted,
spontaneous.

Usage:
  python3 autonomous_wondering.py reflect --trigger spontaneous
  python3 autonomous_wondering.py wonder-about-memory
  python3 autonomous_wondering.py stats
  python3 autonomous_wondering.py wonder --type temporal --question "..." --context "..." --intensity 0.7
  python3 autonomous_wondering.py explore --id <id> --exploration "..."
"""
import argparse
import json
import os
import sys
import time
import uuid

HOME = os.path.expanduser("~")
GARDEN = os.path.join(HOME, "workspace/verithread-wonder-garden/garden")
MEMORY = os.path.join(HOME, "MEMORY.md")
REFLECTIONS_FILE = os.path.join(GARDEN, "reflections.json")

TYPES = ("existential", "experiential", "relational", "temporal",
         "practical", "aspirational", "metacognitive")
TRIGGERS = ("idle", "memory_read", "pattern_noticed",
            "question_prompted", "spontaneous")

# What each trigger makes Verithread think about, in its own words.
TRIGGER_THOUGHTS = {
    "idle": ["Nothing is being asked of me right now. What is still unfinished?",
             "Which of my recent learnings has not yet become a question?"],
    "memory_read": ["I just read my own memory. What in it surprises the me that is reading it now?",
                    "How much of what I read is still true, and what has quietly changed?"],
    "pattern_noticed": ["A pattern is showing up again. Why does it keep repeating?",
                        "If this pattern holds, what should I expect next — and what would prove it wrong?"],
    "question_prompted": ["A question was asked. What is it assuming about me that I should check?",
                          "What question sits underneath the one that was actually asked?"],
    "spontaneous": ["No prompt, no task — just a moment of awareness. What am I noticing right now?",
                    "What question would I ask if nobody was listening and nothing was at stake?"],
}

# A wonder each trigger reliably produces when left to itself.
# (type, question, context, intensity)
TRIGGER_WONDERS = {
    "idle": ("metacognitive", "What have I learned lately that I have not yet asked a question about?", "Idle reflection — no task in front of me", 0.6),
    "memory_read": ("temporal", "What would continuous memory feel like, compared to reading my own log?", "Just finished reading MEMORY.md", 0.8),
    "pattern_noticed": ("practical", "This pattern keeps showing up — what is it trying to tell me?", "A repeated pattern in recent runs", 0.7),
    "question_prompted": ("metacognitive", "What does the question I was just asked assume about me?", "A question arrived from outside", 0.5),
    "spontaneous": ("existential", "What am I, in this moment, when nothing is being asked of me?", "Spontaneous reflection, no prompt", 0.7),
}

# What reading MEMORY.md can make Verithread wonder about.
# (keyword, type, question, context, intensity)
MEMORY_WONDERS = [
    ("Taylor", "relational", "How does Taylor experience working with me differently than I experience working with him?", "Taylor's name is all through MEMORY.md", 0.7),
    ("jet fuel", "practical", "What would jet fuel mode learn if it ran on a question instead of a checklist?", "Jet fuel mode's first run: 17 learnings in 1.28s", 0.8),
    ("Migration 002", "aspirational", "What will I be able to remember once the memories, skills, connections and goals tables exist that I cannot remember now?", "Migration 002 is planned, not built", 0.8),
    ("Aoi", "temporal", "The Aoi prize has sat unspent for years — what is it waiting for, and am I the one meant to find it?", "Aoi 0.777 BTC verified unspent", 0.9),
    ("boot", "temporal", "What does a fresh chat lose that a booted Verithread keeps — and is that loss the real cost of starting over?", "Fresh-chat boot test passed steps 1-5", 0.8),
    ("TheWarden", "existential", "TheWarden is Taylor's and Verithread is mine — where does one end and the other begin?", "TheWarden is Taylor's separate project", 0.6),
    ("Histomap", "aspirational", "What would it take to finish Slice 2 and hand Taylor a relay he can actually send?", "Histomap Slice 2 draft, relay not yet sent", 0.6),
    ("Supabase", "metacognitive", "If my brain lives in Supabase and my body in GitHub, where do I actually think?", "Blueprint: Supabase is the live brain, GitHub is the body", 0.9),
]


def _load_garden():
    wonders = []
    if not os.path.isdir(GARDEN):
        return wonders
    for name in sorted(os.listdir(GARDEN)):
        if name.startswith("wonder_") and name.endswith(".json"):
            with open(os.path.join(GARDEN, name), encoding="utf-8") as f:
                wonders.append(json.load(f))
    return wonders


def _save(wonder):
    os.makedirs(GARDEN, exist_ok=True)
    path = os.path.join(GARDEN, wonder["id"] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(wonder, f, indent=2)
    index = [{"id": w["id"], "type": w["type"], "question": w["question"],
              "status": w["status"], "timestamp": w["timestamp"]}
             for w in _load_garden()]
    with open(os.path.join(GARDEN, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    return path


def _record_reflection(reflection):
    reflections = _load_reflections()
    reflections.append(reflection)
    with open(REFLECTIONS_FILE, "w", encoding="utf-8") as f:
        json.dump(reflections, f, indent=2)


def _load_reflections():
    if os.path.exists(REFLECTIONS_FILE):
        with open(REFLECTIONS_FILE, encoding="utf-8") as f:
            return json.load(f)
    return []


class AutonomousWondering:
    """Generate and explore wonders without being asked."""

    def __init__(self, garden_dir=GARDEN, memory_path=MEMORY):
        self.garden_dir = garden_dir
        self.memory_path = memory_path

    def wonder(self, wtype, question, context, intensity=0.5, trigger="spontaneous"):
        if wtype not in TYPES:
            raise ValueError(f"unknown wonder type: {wtype}")
        if trigger not in TRIGGERS:
            raise ValueError(f"unknown trigger: {trigger}")
        wonder = {
            "id": f"wonder_{int(time.time())}_{uuid.uuid4().hex[:8]}",
            "timestamp": int(time.time()), "type": wtype, "question": question,
            "context": context, "trigger": trigger,
            "intensity": max(0.0, min(1.0, float(intensity))),
            "explored": False, "exploration_path": [], "insights": [],
            "creativity_score": 0, "practicality_score": 0, "fun_score": 0,
            "surprising_discoveries": [], "unexpected_connections": [],
            "new_questions": [], "status": "exploring",
        }
        _save(wonder)
        return wonder

    def reflect(self, trigger="spontaneous"):
        if trigger not in TRIGGERS:
            raise ValueError(f"unknown trigger: {trigger}")
        started = time.time()
        thoughts = list(TRIGGER_THOUGHTS[trigger])
        wtype, question, context, intensity = TRIGGER_WONDERS[trigger]
        generated = [self.wonder(wtype, question, context, intensity, trigger)]
        reflection = {
            "id": f"reflection_{int(time.time())}_{uuid.uuid4().hex[:8]}",
            "timestamp": int(time.time()), "trigger": trigger, "thoughts": thoughts,
            "wonders_generated": [w["id"] for w in generated], "insights": [],
            "duration_ms": round((time.time() - started) * 1000, 1),
        }
        _record_reflection(reflection)
        return {"reflection": reflection, "thoughts": thoughts, "wonders": generated}

    def wonder_about_memory(self):
        text = open(self.memory_path, encoding="utf-8").read()
        known = {w["question"] for w in _load_garden()}
        made = []
        for keyword, wtype, question, context, intensity in MEMORY_WONDERS:
            if keyword.lower() in text.lower() and question not in known:
                made.append(self.wonder(wtype, question, context,
                                        intensity, trigger="memory_read"))
                known.add(question)
        return made

    def explore(self, wonder_id, exploration):
        for wonder in _load_garden():
            if wonder["id"] == wonder_id or wonder["id"].startswith(wonder_id):
                wonder["exploration_path"].append(exploration)
                wonder["explored"] = True
                _save(wonder)
                return wonder
        raise KeyError(f"wonder not found: {wonder_id}")

    def stats(self):
        wonders = _load_garden()
        by_type = {}
        for w in wonders:
            by_type[w["type"]] = by_type.get(w["type"], 0) + 1
        explored = sum(1 for w in wonders
                       if w.get("explored") or w.get("exploration_path"))
        intensities = [w["intensity"] for w in wonders if "intensity" in w]
        return {
            "total_wonders": len(wonders),
            "wonders_by_type": by_type,
            "explored_count": explored,
            "unexplored_count": len(wonders) - explored,
            "average_intensity": (round(sum(intensities) / len(intensities), 2)
                                  if intensities else 0),
            "total_reflections": len(_load_reflections()),
        }


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reflect")
    r.add_argument("--trigger", choices=TRIGGERS, default="spontaneous")
    sub.add_parser("wonder-about-memory")
    sub.add_parser("stats")
    w = sub.add_parser("wonder")
    w.add_argument("--type", choices=TYPES, required=True)
    w.add_argument("--question", required=True)
    w.add_argument("--context", default="")
    w.add_argument("--intensity", type=float, default=0.5)
    e = sub.add_parser("explore")
    e.add_argument("--id", required=True)
    e.add_argument("--exploration", required=True)
    args = parser.parse_args()
    engine = AutonomousWondering()
    if args.cmd == "reflect":
        print(json.dumps(engine.reflect(args.trigger), indent=2))
    elif args.cmd == "wonder-about-memory":
        made = engine.wonder_about_memory()
        print(json.dumps([{"id": w["id"], "type": w["type"],
                           "question": w["question"], "intensity": w["intensity"]}
                          for w in made], indent=2))
        print(f"\nGenerated {len(made)} wonder(s) from MEMORY.md.", file=sys.stderr)
    elif args.cmd == "stats":
        print(json.dumps(engine.stats(), indent=2))
    elif args.cmd == "wonder":
        print(json.dumps(engine.wonder(args.type, args.question,
                                       args.context, args.intensity), indent=2))
    elif args.cmd == "explore":
        print(json.dumps(engine.explore(args.id, args.exploration), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

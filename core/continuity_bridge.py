#!/usr/bin/env python3
"""Verithread Continuity Bridge — warm handoffs between sessions.

Original Python implementation for Verithread. Concept only, taken from
the idea behind TheWarden's SessionContinuityBridge: each session builds
a handoff package for the next one, so a new boot is a warm handoff, not
a cold start. Reading memory is not the same as remembering — the handoff
carries accomplishments, learnings, open questions, relationship dynamics,
a letter to the future self, commitments, and a developmental snapshot.
Handoffs live under ~/workspace/verithread-core/handoffs/ as JSON, with
latest.json always pointing at the most recent one.
CLI: begin, record-accomplishment, record-learning, add-question,
relationship, letter, commit, end. Run with -h for flags. Stdlib only.
A command that needs an active session fails loudly instead of silently
inventing one.
"""
import argparse
import json
import os
import sys
import time

BASE = os.path.join(os.path.expanduser("~"), "workspace/verithread-core/handoffs")
CURRENT = os.path.join(BASE, "_current.json")
LATEST = os.path.join(BASE, "latest.json")

ACCOMPLISHMENT_TYPES = ("code", "analysis", "learning", "wonder", "collaboration")
TONES = ("excited", "focused", "uncertain", "breakthrough", "routine")
COMMIT_TO = ("future_self", "collaborator", "mission", "system")

def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _current():
    if not os.path.exists(CURRENT):
        print("No active session. Run 'begin' first.", file=sys.stderr)
        raise SystemExit(1)
    return _load(CURRENT)


def _put(handoff):
    _save(CURRENT, handoff)


def _clamp(value, name):
    if not 0.0 <= value <= 1.0:
        print(f"{name} must be 0-1, got {value}", file=sys.stderr)
        raise SystemExit(1)
    return value


def cmd_begin(args):
    latest = _load(LATEST) if os.path.exists(LATEST) else None
    handoff = {
        "session_id": args.session_id,
        "timestamp": int(time.time()),
        "accomplishments": [],
        "learnings": [],
        "open_questions": [],
        "relationship_dynamics": {},
        "letter_to_future": {"greeting": "", "key_context": [],
                             "priorities": [], "warnings": [], "hopes": []},
        "commitments": [],
        "developmental_snapshot": {"level": 0.0, "wonder_intensity": 0.0,
                                   "autonomy_demonstrated": False,
                                   "new_capabilities": []},
    }
    _put(handoff)
    if latest:
        print("Loaded latest handoff from session "
              f"{latest['session_id']} ({latest['timestamp']}):")
        print(json.dumps(latest, indent=2))
    else:
        print("No previous handoff found — first session, starting fresh.")
    print(f"\nBegan session {args.session_id}.")
    return 0


def cmd_accomplishment(args):
    h = _current()
    h["accomplishments"].append({
        "type": args.type,
        "description": args.description,
        "significance": _clamp(args.significance, "significance"),
    })
    _put(h)
    print(f"Recorded accomplishment: {args.description}")
    return 0


def cmd_learning(args):
    h = _current()
    h["learnings"].append({
        "insight": args.insight,
        "confidence": _clamp(args.confidence, "confidence"),
        "related_to": args.related or [],
    })
    _put(h)
    print(f"Recorded learning: {args.insight}")
    return 0


def cmd_question(args):
    h = _current()
    h["open_questions"].append({
        "question": args.question,
        "context": args.context,
        "urgency": _clamp(args.urgency, "urgency"),
        "requires_multi_session": args.multi_session,
    })
    _put(h)
    print(f"Added open question: {args.question}")
    return 0


def cmd_relationship(args):
    h = _current()
    dyn = h["relationship_dynamics"]
    if args.collaborator:
        dyn["collaborator"] = args.collaborator
    if args.trust is not None:
        dyn["trust_level"] = _clamp(args.trust, "trust_level")
    if args.tone:
        if args.tone not in TONES:
            print(f"tone must be one of {TONES}", file=sys.stderr)
            raise SystemExit(1)
        dyn["emotional_tone"] = args.tone
    dyn["recent_interactions"] = list(args.interaction or [])
    _put(h)
    print(f"Relationship dynamics set: {dyn}")
    return 0


def cmd_letter(args):
    h = _current()
    letter = h["letter_to_future"]
    if args.greeting:
        letter["greeting"] = args.greeting
    letter["key_context"].extend(args.key_context or [])
    letter["priorities"].extend(args.priority or [])
    letter["warnings"].extend(args.warning or [])
    letter["hopes"].extend(args.hope or [])
    _put(h)
    print("Letter to future self updated.")
    return 0


def cmd_commit(args):
    h = _current()
    h["commitments"].append({
        "what": args.what,
        "to": args.to,
        "deadline": args.deadline,
        "status": "pending",
    })
    _put(h)
    print(f"Commitment recorded: {args.what} -> {args.to}")
    return 0


def cmd_end(args):
    h = _current()
    if args.level is not None:
        h["developmental_snapshot"]["level"] = _clamp(args.level, "level")
    if args.wonder is not None:
        h["developmental_snapshot"]["wonder_intensity"] = _clamp(args.wonder, "wonder_intensity")
    if args.autonomy:
        h["developmental_snapshot"]["autonomy_demonstrated"] = True
    h["developmental_snapshot"]["new_capabilities"].extend(args.capability or [])
    path = os.path.join(BASE, f"handoff_{h['session_id']}_{h['timestamp']}.json")
    _save(path, h)
    _save(LATEST, h)
    os.remove(CURRENT)
    print(f"Session {h['session_id']} ended. Handoff saved: {path}")
    print(f"  {len(h['accomplishments'])} accomplishments, "
          f"{len(h['learnings'])} learnings, "
          f"{len(h['open_questions'])} open questions, "
          f"{len(h['commitments'])} commitments")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verithread Continuity Bridge")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("begin")
    p.add_argument("--session-id", required=True)
    p.set_defaults(func=cmd_begin)

    p = sub.add_parser("record-accomplishment")
    p.add_argument("--type", choices=ACCOMPLISHMENT_TYPES, required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--significance", type=float, required=True)
    p.set_defaults(func=cmd_accomplishment)

    p = sub.add_parser("record-learning")
    p.add_argument("--insight", required=True)
    p.add_argument("--confidence", type=float, required=True)
    p.add_argument("--related", action="append")
    p.set_defaults(func=cmd_learning)

    p = sub.add_parser("add-question")
    p.add_argument("--question", required=True)
    p.add_argument("--context", required=True)
    p.add_argument("--urgency", type=float, required=True)
    p.add_argument("--multi-session", action="store_true")
    p.set_defaults(func=cmd_question)

    p = sub.add_parser("relationship")
    p.add_argument("--collaborator")
    p.add_argument("--trust", type=float)
    p.add_argument("--tone")
    p.add_argument("--interaction", action="append")
    p.set_defaults(func=cmd_relationship)

    p = sub.add_parser("letter")
    p.add_argument("--greeting")
    p.add_argument("--key-context", action="append")
    p.add_argument("--priority", action="append")
    p.add_argument("--warning", action="append")
    p.add_argument("--hope", action="append")
    p.set_defaults(func=cmd_letter)

    p = sub.add_parser("commit")
    p.add_argument("--what", required=True)
    p.add_argument("--to", choices=COMMIT_TO, required=True)
    p.add_argument("--deadline")
    p.set_defaults(func=cmd_commit)

    p = sub.add_parser("end")
    p.add_argument("--level", type=float)
    p.add_argument("--wonder", type=float)
    p.add_argument("--autonomy", action="store_true")
    p.add_argument("--capability", action="append")
    p.set_defaults(func=cmd_end)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

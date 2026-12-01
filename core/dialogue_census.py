#!/usr/bin/env python3
"""Verithread dialogue-census validator.

Validates core/dialogue_census.json — the canonical machine-readable
census of TheWarden's dialogues. Quote dialogue counts from the JSON,
never from memory: the Dec 8-25 walk read the folders holding #046-#056
without flagging them as dialogues, and the numbering only closed when
a tree-wide hunt ran.

Checks:
  * every entry has number, file, folder, path, date, title, bytes
    (non-empty, bytes positive);
  * numbers are unique except the documented duplicates
    (#0 x2, 007 x3, 026 x3, 027 x2, 046 x3);
  * gaps are listed explicitly and no entry carries a gap number;
  * highest_number is 060 and no entry exceeds it;
  * stories 1-9 are claimed, 10-15 unclaimed, story 7 has exactly two
    claimants (both header-verified);
  * the two #0 files are present, both dated 2025-12-02.

Prints a one-line summary. Exit 0 when valid, 1 when not.
Original Python, stdlib only. Reads only.
"""
import json
import os
import sys
from collections import Counter

BASE = os.path.dirname(os.path.abspath(__file__))
CENSUS = os.path.join(BASE, "dialogue_census.json")

REQUIRED = ("number", "file", "folder", "path", "date", "title", "bytes")
ALLOWED_DUPLICATES = {"0": 2, "007": 3, "026": 3, "027": 2, "046": 3}


def validate(data):
    errors = []
    entries = data.get("entries")
    if not isinstance(entries, list) or not entries:
        return ["entries is empty or not a list"]
    for i, e in enumerate(entries):
        for field in REQUIRED:
            if field not in e or e[field] in (None, ""):
                errors.append("entry %d missing %s" % (i, field))
        if isinstance(e.get("bytes"), int) and e["bytes"] <= 0:
            errors.append("entry %d has non-positive bytes" % i)
        if e.get("path") and e.get("file") not in e["path"]:
            errors.append("entry %d path does not contain its file" % i)
        if e.get("folder") and e.get("path") \
                and not e["path"].startswith(e["folder"] + "/"):
            errors.append("entry %d path is not under its folder" % i)

    counts = Counter(e.get("number") for e in entries)
    for num, count in sorted(counts.items()):
        allowed = ALLOWED_DUPLICATES.get(num, 1)
        if count != allowed:
            errors.append("number %s appears %d times (allowed %d)"
                          % (num, count, allowed))
    gaps = set(data.get("gaps", []))
    for num in gaps:
        if num in counts:
            errors.append("gap %s has entries" % num)
    highest = data.get("highest_number", "060")
    for num in counts:
        if num != "0" and num > highest:
            errors.append("number %s exceeds highest_number %s"
                          % (num, highest))

    claimed = data.get("stories_claimed", {})
    for n in range(1, 10):
        if str(n) not in claimed:
            errors.append("story %d not claimed" % n)
    if set(data.get("stories_unclaimed", [])) != \
            {"10", "11", "12", "13", "14", "15"}:
        errors.append("stories_unclaimed is not exactly 10-15")
    if len(claimed.get("7", [])) != 2:
        errors.append("story 7 does not have exactly two claimants")
    zeros = [e for e in entries if e.get("number") == "0"]
    if len(zeros) != 2 or any(e.get("date") != "2025-12-02"
                             for e in zeros):
        errors.append("the two #0 files are not both dated 2025-12-02")
    return errors


def main():
    with open(CENSUS, encoding="utf-8") as f:
        data = json.load(f)
    errors = validate(data)
    entries = data["entries"]
    counts = Counter(e["number"] for e in entries)
    unique = len(counts)
    dups = {k: v for k, v in sorted(counts.items()) if v > 1}
    print("Dialogue census: %d entries, %d unique numbers "
          "(001-060 + 2x #0), gaps %s, stories 1-9 claimed (7x2), "
          "10-15 unclaimed, duplicates %s - %s"
          % (len(entries), unique, ", ".join(data["gaps"]),
             ", ".join("%sx%d" % (k, v) for k, v in dups.items()),
             "VALID" if not errors else "INVALID"))
    for err in errors:
        print("  ERROR: %s" % err, file=sys.stderr)
    sys.exit(0 if not errors else 1)


if __name__ == "__main__":
    main()

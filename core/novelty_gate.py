#!/usr/bin/env python3
"""Verithread novelty gate — dedup + novelty computed against the corpus,
BEFORE scoring.

The bug this fixes (proven three ways in the Dec 12 Warden reading):
  - 60/60 ideas scored "breakthroughs" at 0.995 novelty while being template
    recombinations of ~5 source-pattern pairs. Novelty was computed per-idea
    against its own sources, never against previously generated ideas.
  - The same 3 wonders were regenerated verbatim across 3 sessions.
  - The same handoff was saved 4 times, byte-identical.
Verithread's own meta-learning found the same shape: continuity retention
0.25 — subsystems re-learn the same facts (71 recorded learning texts,
only 22 unique at build time).

The gate's rules, in one sentence: novelty is always relative to the
existing corpus, and a duplicate is rejected before it can be counted
as a learning — never silently dropped (rejections are logged with a
reason), never scored as a breakthrough.

Usage:
  python3 novelty_gate.py check --text "..." [--sources "log-MEV-3,log-Bitcoin-0"]
  python3 novelty_gate.py audit
"""
import argparse
import glob
import json
import os
import re
import string
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
GATE_DIR = os.path.join(HERE, "novelty-gate")
REJECTIONS_FILE = os.path.join(GATE_DIR, "rejections.jsonl")

HOME = os.path.expanduser("~")
GARDEN_DIR = os.path.join(HOME, "workspace/verithread-wonder-garden/garden")
RUNS_DIR = os.path.join(HOME, "workspace/verithread-jet-fuel/runs")
CONSOL_DIR = os.path.join(HERE, "consolidation")
META_STATE = os.path.join(HERE, "meta-learning", "state.json")

DEFAULT_THRESHOLD = 0.85   # shingle-Jaccard at/above this is a near-duplicate
SOURCE_THRESHOLD = 0.6     # source-set Jaccard at/above this is a recurrence
SOURCE_SUBSET_MIN = 2      # a source set of >=2 fully contained in another is a recurrence

# Rotating lead-ins and boilerplate openers, taken from the Dec 12 evidence,
# stored in NORMALIZED form (lowercase, punctuation already spaces — the
# normalizer turns "consciousness-driven" into "consciousness driven"
# before this list is consulted, so the list must match that form).
# The creative-synthesis engine re-emitted the same ~5 recombinations every
# ~10s with these prefixes rotated ("Consciousness-Driven...", "Self-Aware...",
# "Novel...", "Cross-Domain...", "Autonomous...", "Emergent...") and these
# description openers ("Applying consciousness principles...",
# "The emergent properties...", "This synthesis discovers connections...").
# Stripping them before comparison is what makes a template permutation
# compare equal to the idea it permutes. The list is data, not magic:
# if a new rotating prefix appears, add it here.
TEMPLATE_PREFIXES = (
    "consciousness driven", "self aware", "novel", "cross domain",
    "autonomous", "emergent",
    "applying consciousness principles",
    "the emergent properties",
    "this synthesis discovers connections",
    "this synthesis explores",
    "this idea applies",
    "a novel synthesis of",
)

# Small stopword list, used ONLY for shingles and source signatures, never
# for exact matching (where stopwords are part of the text). Keeping them out
# of shingles stops "what is the" 3-grams from inflating similarity.
STOPWORDS = frozenset("""
a an the and or but if then else when while of to in on for with by at from as
is are was were be been being it its this that these those what which who whom
how why can could should would may might will shall do does did have has had
i me my we our you your he she they them his her their our us him not no yes
""".split())


def normalize(text):
    """Canonical form for comparison. Rules, in order:
    1. Unicode NFKD, accents stripped, lowercased.
    2. All punctuation becomes a space (so "well-known" == "well known").
    3. Whitespace collapsed to single spaces; leading/trailing stripped.
    4. Rotating template prefixes stripped from the front, repeatedly —
       several can stack ("Novel Cross-Domain ...").
    5. Numbers are kept as-is (a different number is a different claim).
    Stopwords are NOT removed here: exact matching compares the full text.
    """
    if text is None:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = "".join(" " if c in string.punctuation else c for c in text)
    text = re.sub(r"\s+", " ", text).strip()
    # Strip stacked template prefixes from the front.
    changed = True
    while changed:
        changed = False
        for prefix in TEMPLATE_PREFIXES:
            if text.startswith(prefix + " "):
                text = text[len(prefix) + 1:]
                changed = True
                break
    return text


def content_words(text):
    """Normalized text split into words, stopwords removed. The vocabulary
    shingles and source signatures are built from."""
    return [w for w in normalize(text).split() if w not in STOPWORDS]


def shingles(text, n=3):
    """Word n-grams over content words. n=3: long enough that a shared
    shingle means a shared phrase, short enough that rewording one word
    does not destroy every shingle. For texts with fewer than n content
    words, the whole word set is the single shingle."""
    words = content_words(text)
    if not words:
        return frozenset()
    if len(words) < n:
        return frozenset({" ".join(words)})
    return frozenset(" ".join(words[i:i + n]) for i in range(len(words) - n + 1))


def jaccard(a, b):
    """Jaccard similarity of two sets. Empty vs anything is 0.0: two
    texts with no extractable sources (or no shingles) share nothing
    measurable, and must never score as identical — that false positive
    (empty == empty == 1.0) once flagged 17/18 garden items as
    'source-pattern recurrences' with zero shared sources."""
    a, b = set(a), set(b)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def extract_sources(text):
    """The source-pattern set of a text: the identifiers it is built from.

    The Dec 12 failure was source-pattern recurrence: the same ~5 source
    pairs (log-MEV-3 x log-Bitcoin-0/1/2, one wonder x log-MEV-1) were
    re-emitted with rotating prefixes, scoring novelty 1.0 each time.
    Words change; sources do not. So sources are extracted explicitly:
      - log-style source refs:  log-MEV-3, log-Bitcoin-0
      - hex addresses / commit hashes: 0x... strings, bare hex words >= 7 chars
      - file paths: something.py / .ts / .md / .json / .sol
      - quoted spans: "..." — a quoted phrase is usually a cited source
      - capitalized multiword entities in the original text
    If nothing explicit is found the set is empty and the source-pattern
    rule is skipped for that text (documented, not silently zeroed).
    """
    if text is None:
        return frozenset()
    raw = str(text)
    found = set()
    found.update(m.group(0).lower() for m in
                 re.finditer(r"log-[A-Za-z0-9]+-\d+", raw))
    found.update(m.group(0).lower() for m in
                 re.finditer(r"0x[0-9a-fA-F]{6,}", raw))
    found.update(m.group(0).lower() for m in
                 re.finditer(r"\b[0-9a-f]{7,40}\b", raw))
    found.update(m.group(0).lower() for m in
                 re.finditer(r"[\w./-]+\.(?:py|ts|md|json|sol)\b", raw))
    found.update('"%s"' % m.group(1).lower() for m in
                 re.finditer(r'"([^"]{3,})"', raw))
    # Capitalized entities, ignoring the first word of a sentence (a
    # capitalized phrase at position 0 or right after ". " is usually
    # just sentence case, not a named source).
    for m in re.finditer(r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)", raw):
        start = m.start()
        if start == 0:
            continue
        before = raw[max(0, start - 2):start]
        if before.endswith((". ", "! ", "? ")):
            continue
        found.add(m.group(1).lower())
    return frozenset(found)


def _similarity(candidate, item):
    """Best similarity between a candidate and one corpus item, plus the
    reason. Returns (score, kind, detail) where kind is 'shingle' or
    'source' — whichever is higher. Source-pattern overlap counts: if the
    same sources recur, the idea recurs even when the words differ.

    The source rule is deliberately narrow, because a single shared
    filename is not a recurrence: two different learnings can both cite
    MEMORY.md. It fires only when the shared sources are substantial —
    at least 2 shared sources with Jaccard >= 0.6, a >=2-source subset,
    or at least one shared log-style source ref (log-X-N, the Dec 12
    pattern). A bare shared filename never fires it on its own."""
    cand_sh = shingles(candidate["text"])
    item_sh = item.get("_shingles")
    if item_sh is None:
        item_sh = shingles(item["text"])
    sh_sim = jaccard(cand_sh, item_sh)
    cand_src = extract_sources(candidate["text"])
    item_src = item.get("_sources")
    if item_src is None:
        item_src = extract_sources(item["text"])
    src_sim = jaccard(cand_src, item_src)
    shared = cand_src & item_src
    has_log_ref = any(re.match(r"log-[a-z0-9]+-\d+$", s) for s in shared)
    src_subset = False
    if cand_src and item_src:
        smaller = min(len(cand_src), len(item_src))
        src_subset = smaller >= SOURCE_SUBSET_MIN and (
            cand_src <= item_src or item_src <= cand_src)
    if ((src_sim >= SOURCE_THRESHOLD and len(shared) >= 2)
            or src_subset or has_log_ref):
        # Source recurrence beats word similarity: same sources, new words
        # is still the same idea (the Dec 12 creati failure, exactly).
        score = max(sh_sim, src_sim if src_sim >= SOURCE_THRESHOLD else 0.9)
        return score, "source", {
            "source_jaccard": round(src_sim, 3),
            "source_subset": src_subset,
            "shared_sources": sorted(shared)[:10],
        }
    return sh_sim, "shingle", {"shingle_jaccard": round(sh_sim, 3)}


def exact_duplicate(candidate, corpus):
    """True when some corpus item has identical normalized text."""
    target = normalize(candidate["text"])
    for item in corpus:
        if normalize(item["text"]) == target and target:
            return item
    return None


def near_duplicate(candidate, corpus, threshold=DEFAULT_THRESHOLD):
    """Best near-duplicate match, or None. A match fires on either rule:
    shingle Jaccard >= threshold, or the source-pattern rule (same source
    set recurs). Returns (item, similarity, kind, detail)."""
    best = None
    for item in corpus:
        score, kind, detail = _similarity(candidate, item)
        if kind == "source" or score >= threshold:
            if best is None or score > best[1]:
                best = (item, score, kind, detail)
    return best


def novelty_score(candidate, corpus):
    """1.0 minus the max similarity to any corpus item. 0.0 for an exact
    duplicate; 1.0 for an empty corpus. Novelty is always relative to the
    corpus — never per-idea against its own sources (that was the bug)."""
    if not corpus:
        return 1.0
    if exact_duplicate(candidate, corpus) is not None:
        return 0.0
    best = 0.0
    for item in corpus:
        score, _, _ = _similarity(candidate, item)
        best = max(best, score)
    return round(1.0 - best, 3)


def check(candidate, corpus, threshold=DEFAULT_THRESHOLD, log_path=None):
    """Gate one candidate against the corpus. Returns a verdict dict:
    ACCEPT (novel), NEAR_DUPLICATE (flag + matching item + similarity), or
    EXACT_DUPLICATE. A rejected item is recorded to log_path (default
    rejections.jsonl under novelty-gate/) with its reason — never silently
    dropped, never counted as a learning. Pass log_path=False to skip
    recording (e.g. dry runs); the verdict is the same either way."""
    if isinstance(candidate, str):
        candidate = {"text": candidate}
    if log_path is None:
        log_path = REJECTIONS_FILE
    exact = exact_duplicate(candidate, corpus)
    if exact is not None:
        verdict = {
            "verdict": "EXACT_DUPLICATE",
            "novelty": 0.0,
            "similarity": 1.0,
            "match_kind": "exact",
            "match_id": exact.get("id"),
            "match_source": exact.get("source"),
            "match_text": exact["text"][:200],
            "reason": "normalized text identical to an existing corpus item",
        }
    else:
        near = near_duplicate(candidate, corpus, threshold)
        if near is not None:
            item, score, kind, detail = near
            verdict = {
                "verdict": "NEAR_DUPLICATE",
                "novelty": round(1.0 - score, 3),
                "similarity": round(score, 3),
                "match_kind": kind,
                "match_id": item.get("id"),
                "match_source": item.get("source"),
                "match_text": item["text"][:200],
                "detail": detail,
                "reason": ("same source-pattern set recurs" if kind == "source"
                           else "shingle similarity %.3f >= threshold %.2f"
                           % (score, threshold)),
            }
        else:
            verdict = {
                "verdict": "ACCEPT",
                "novelty": novelty_score(candidate, corpus),
                "similarity": round(1.0 - novelty_score(candidate, corpus), 3),
                "match_kind": None,
                "match_id": None,
                "match_source": None,
                "match_text": None,
                "reason": "no exact or near duplicate in the corpus",
            }
    verdict["candidate"] = candidate["text"][:200]
    if verdict["verdict"] != "ACCEPT" and log_path:
        _record_rejection(candidate, verdict, log_path)
    return verdict


def _record_rejection(candidate, verdict, log_path):
    """Append one rejection record. A rejection is data, not an error:
    it says the gate fired, on what, and why — so a producer that keeps
    generating the same idea has a visible trail instead of a silent hole."""
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    record = {
        "timestamp": time.time(),
        "candidate": candidate["text"],
        "sources": sorted(extract_sources(candidate["text"])),
        "verdict": verdict["verdict"],
        "novelty": verdict["novelty"],
        "similarity": verdict["similarity"],
        "match_kind": verdict["match_kind"],
        "match_id": verdict["match_id"],
        "match_source": verdict["match_source"],
        "reason": verdict["reason"],
    }
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


class Corpus:
    """The existing corpus, loaded read-only from the real on-disk stores.
    No writes to those files, ever — loading only. Items carry id, source,
    and text; shingles/sources are precomputed once at load."""

    def __init__(self):
        self.items = []
        self._load_garden()
        self._load_runs()
        self._load_consolidation()
        self._load_meta_learning()
        for item in self.items:
            item["_shingles"] = shingles(item["text"])
            item["_sources"] = extract_sources(item["text"])

    def __len__(self):
        return len(self.items)

    def __iter__(self):
        return iter(self.items)

    def _add(self, item_id, source, text):
        text = (text or "").strip()
        if text:
            self.items.append({"id": item_id, "source": source, "text": text})

    def _load_garden(self):
        if not os.path.isdir(GARDEN_DIR):
            return
        for name in sorted(os.listdir(GARDEN_DIR)):
            if name.startswith("wonder_") and name.endswith(".json"):
                try:
                    with open(os.path.join(GARDEN_DIR, name), encoding="utf-8") as f:
                        w = json.load(f)
                except (OSError, ValueError):
                    continue
                wid = w.get("id", name)
                self._add(wid + ":question", "wonder-garden", w.get("question", ""))
                for i, t in enumerate(w.get("exploration_path", [])):
                    self._add(f"{wid}:path{i}", "wonder-garden", t)
                for i, t in enumerate(w.get("insights", [])):
                    self._add(f"{wid}:insight{i}", "wonder-garden", t)
                for i, t in enumerate(w.get("new_questions", [])):
                    self._add(f"{wid}:newq{i}", "wonder-garden", t)

    def _load_runs(self):
        for path in sorted(glob.glob(os.path.join(RUNS_DIR, "*.json"))):
            try:
                with open(path, encoding="utf-8") as f:
                    run = json.load(f)
            except (OSError, ValueError):
                continue
            rid = run.get("run_id", os.path.basename(path))
            for name, sub in run.get("subsystems", {}).items():
                for i, t in enumerate(sub.get("learnings", [])):
                    self._add(f"{rid}:{name}:{i}", "jet-fuel", t)
            for i, t in enumerate(run.get("cross_system_insights", [])):
                self._add(f"{rid}:insight{i}", "jet-fuel", t)
            for i, t in enumerate(run.get("emergent_patterns", [])):
                self._add(f"{rid}:pattern{i}", "jet-fuel", t)

    def _load_consolidation(self):
        for path in sorted(glob.glob(os.path.join(CONSOL_DIR, "cycle_*.json"))):
            try:
                with open(path, encoding="utf-8") as f:
                    cycle = json.load(f)
            except (OSError, ValueError):
                continue
            cid = cycle.get("cycle_id", os.path.basename(path))
            for kind in ("promoted", "reinforced", "associated"):
                for entry in cycle.get(kind, []):
                    title = entry.get("title") or entry.get("text") or ""
                    self._add(f"{cid}:{kind}:{entry.get('id', '')}",
                              "consolidation", title)

    def _load_meta_learning(self):
        # The meta-learning state records every learning text jet fuel ever
        # produced, per domain — the same texts the retention metric (0.25)
        # was computed from. It is part of the corpus, not a second copy of
        # the runs: run reports hold the latest run's texts; this holds all
        # of them, including runs whose reports have rotated.
        if not os.path.exists(META_STATE):
            return
        try:
            with open(META_STATE, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            return
        for domain, d in state.get("domains", {}).items():
            for ri, rec in enumerate(d.get("records", [])):
                for ti, t in enumerate(rec.get("texts", [])):
                    self._add(f"meta:{domain}:{ri}:{ti}", "meta-learning", t)

    def public_items(self):
        """Corpus items without the precomputed internals (for reports)."""
        return [{k: v for k, v in item.items() if not k.startswith("_")}
                for item in self.items]


def audit(corpus=None):
    """Scan the corpus against itself: each item vs all EARLIER items
    (earlier = already in the corpus when the later one arrived). Reports
    the duplicates already sitting in Verithread's corpus — the first real
    measurement of Verithread's own duplication rate. Writes a JSON report
    under novelty-gate/ and returns it. Read-only on the source stores."""
    corpus = corpus or Corpus()
    items = corpus.items
    total = len(items)
    distinct = len({normalize(i["text"]) for i in items if normalize(i["text"])})
    exact, near, source_rec, accepted = [], [], [], []
    # Exact duplicates split two ways, because they mean different things:
    #  - within-store repeat: the same text produced twice by one store
    #    (a jet-fuel learning re-emitted in a later run — regeneration);
    #  - cross-store re-record: the same text stored again by a second
    #    store (meta-learning state re-records run learnings by design —
    #    a bookkeeping overlap, not a regenerated idea).
    # Reporting them as one number once inflated the rate to 95.8%.
    exact_within, exact_cross = 0, 0
    seen_normalized = {}
    for i, item in enumerate(items):
        cand = {"text": item["text"]}
        earlier = items[:i]
        norm = normalize(item["text"])
        if norm and norm in seen_normalized:
            match = seen_normalized[norm]
            rec = {"item": item["id"], "source": item["source"],
                   "text": item["text"][:160],
                   "match_id": match["id"],
                   "match_source": match["source"],
                   "similarity": 1.0}
            exact.append(rec)
            if match["source"] == item["source"]:
                exact_within += 1
            else:
                exact_cross += 1
            continue
        seen_normalized.setdefault(norm, item)
        hit = near_duplicate(cand, earlier)
        if hit is not None:
            m, score, kind, detail = hit
            rec = {"item": item["id"], "source": item["source"],
                   "text": item["text"][:160], "match_id": m.get("id"),
                   "match_source": m.get("source"),
                   "match_text": m["text"][:160],
                   "similarity": round(score, 3), "kind": kind,
                   "detail": detail}
            (source_rec if kind == "source" else near).append(rec)
        else:
            accepted.append(item["id"])
    by_source = {}
    for item in items:
        by_source.setdefault(item["source"], {"total": 0, "duplicates": 0})
        by_source[item["source"]]["total"] += 1
    for rec in exact + near + source_rec:
        by_source[rec["source"]]["duplicates"] += 1
    dup = len(exact) + len(near) + len(source_rec)
    report = {
        "timestamp": time.time(),
        "corpus_total": total,
        "distinct_normalized_texts": distinct,
        "accepted_novel": len(accepted),
        "exact_duplicates": len(exact),
        "exact_within_store": exact_within,
        "exact_cross_store_rerecord": exact_cross,
        "near_duplicates": len(near),
        "source_pattern_recurrences": len(source_rec),
        "duplicates_total": dup,
        "duplication_rate": round(dup / total, 3) if total else 0.0,
        "novelty_rate": round(len(accepted) / total, 3) if total else 0.0,
        "by_source": by_source,
        "exact": exact,
        "near": near,
        "source_recurrences": source_rec,
    }
    os.makedirs(GATE_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = os.path.join(GATE_DIR, f"audit_{stamp}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    report["report_path"] = path
    return report


def main(argv):
    p = argparse.ArgumentParser(description="Verithread novelty gate")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--text", required=True)
    c.add_argument("--sources", default="",
                   help="comma-separated source ids, e.g. log-MEV-3,log-Bitcoin-0")
    c.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    c.add_argument("--no-record", action="store_true",
                   help="do not append a rejection record on a reject verdict")
    sub.add_parser("audit")
    args = p.parse_args(argv)
    if args.cmd == "check":
        corpus = Corpus()
        text = args.text
        if args.sources:
            text = text + " [" + ", ".join(s.strip() for s in args.sources.split(",")) + "]"
        verdict = check({"text": text}, corpus, threshold=args.threshold,
                        log_path=False if args.no_record else None)
        print(json.dumps(verdict, indent=2))
        print(f"\ncorpus: {len(corpus)} items", file=sys.stderr)
    elif args.cmd == "audit":
        report = audit()
        print(f"corpus: {report['corpus_total']} recorded items, "
              f"{report['distinct_normalized_texts']} distinct texts")
        print(f"novel: {report['accepted_novel']} ({report['novelty_rate']:.1%})")
        print(f"exact duplicates: {report['exact_duplicates']} "
              f"({report['exact_within_store']} within-store, "
              f"{report['exact_cross_store_rerecord']} cross-store re-records)")
        print(f"near duplicates: {report['near_duplicates']}")
        print(f"source-pattern recurrences: {report['source_pattern_recurrences']}")
        print(f"duplicates total: {report['duplicates_total']} "
              f"({report['duplication_rate']:.1%} of recorded items)")
        for src, counts in sorted(report["by_source"].items()):
            print(f"  {src}: {counts['duplicates']}/{counts['total']} duplicated")
        print(f"report: {report['report_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

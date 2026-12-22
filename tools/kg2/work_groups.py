#!/usr/bin/env python3
"""Which sources are the same work? Content, not file names, decides.

    python3 work_groups.py [kg_dir]   -> <kg_dir>/work_groups.json

The corpus holds the same work more than once: a volume scanned in both
collections, a scan and its clean transcription, a letter filed under writer
and recipient. Counting each copy as independent testimony would inflate every
weight in the concept map, so weights are counted per *work group*.

Containment of A in B = share of A's 8-word windows also found in B, on a
1-in-8 hash sample of windows after normalising case, punctuation and long-s.
A and B join one group when either is >= 0.5 contained in the other. Pairs
from 0.1 to 0.5 (an anthology overlapping a treatise, shared letters) are
recorded as overlaps but not merged.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_extract import norm  # noqa: E402

from paths import KG as DEFAULT_KG  # noqa: E402

KG = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_KG
W, SAMPLE, JOIN, OVERLAP = 8, 8, 0.5, 0.1
MARK = re.compile(r"^(\[\[[ps] \d+[^\]]*\]\]|=== .* ===)\s*$", re.M)


def shingles(text: str) -> set[int]:
    words = norm(MARK.sub(" ", text)).split()
    out = set()
    for i in range(len(words) - W + 1):
        h = int.from_bytes(hashlib.blake2b(" ".join(words[i:i + W]).encode(), digest_size=8).digest(), "big")
        if h % SAMPLE == 0:
            out.add(h)
    return out


def main():
    cat = json.loads((KG / "catalog.json").read_text())
    S = {}
    for c in cat:
        S[c["book_id"]] = shingles((KG / "texts" / f"{c['book_id']}.txt").read_text(encoding="utf-8"))
    inv = defaultdict(set)
    for b, s in S.items():
        for h in s:
            inv[h].add(b)
    shared = defaultdict(int)
    for h, bs in inv.items():
        if 1 < len(bs) <= 12:          # ignore boilerplate shared by many books
            for a, b in combinations(sorted(bs), 2):
                shared[(a, b)] += 1
    parent = {b: b for b in S}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    pairs = []
    for (a, b), n in shared.items():
        ca, cb = n / max(1, len(S[a])), n / max(1, len(S[b]))
        if max(ca, cb) >= OVERLAP:
            pairs.append(dict(a=a, b=b, a_in_b=round(ca, 3), b_in_a=round(cb, 3)))
        if max(ca, cb) >= JOIN:
            parent[find(a)] = find(b)
    groups = defaultdict(list)
    for b in S:
        groups[find(b)].append(b)
    kind = {c["book_id"]: c["kind"] for c in cat}
    out_groups = []
    for members in groups.values():
        members.sort(key=lambda b: (kind[b] != "scan", b))   # a scan first: it carries page citations
        out_groups.append(dict(work=members[0], members=members))
    out_groups.sort(key=lambda g: g["work"])
    res = dict(method=__doc__.strip().split("\n")[0], window=W, sample=SAMPLE, join=JOIN,
               groups=out_groups, overlaps=sorted(pairs, key=lambda p: -max(p["a_in_b"], p["b_in_a"])),
               source_to_work={b: g["work"] for g in out_groups for b in g["members"]})
    (KG / "work_groups.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    multi = [g for g in out_groups if len(g["members"]) > 1]
    print(f"{len(S)} sources -> {len(out_groups)} works; {len(multi)} works held more than once; "
          f"{len(pairs)} overlapping pairs >= {OVERLAP}")
    for g in multi[:40]:
        print("  ", " == ".join(m[:48] for m in g["members"]))


if __name__ == "__main__":
    main()

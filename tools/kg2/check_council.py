#!/usr/bin/env python3
"""Check a council worker's positions: one per thread, a valid grouping, an
argument, and quotations that really occur in the books they cite.

    python3 check_council.py <workdir>

Self-contained (standard library only): it runs in the worker's folder, where
corpus/ holds every book.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

DECISIONS = {"merge", "distinct", "mixed", "split"}
KINDS = {"virtue", "vice", "passion_affection", "faculty", "principle_law", "doctrine_position",
         "theological", "metaphysical", "epistemic", "social_political", "institution_practice",
         "gender_education", "aesthetic", "method_argument", "person_type", "other"}
RTYPES = {"is_a", "part_of", "defined_as", "causes", "prevents", "requires", "enables", "grounds",
          "motivates", "regulates", "perfects", "corrupts", "opposes", "contrasts_with",
          "compatible_with", "reduces_to", "analogous_to", "expresses", "aims_at", "exemplifies",
          "derived_from"}
SNAKE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
MARK = re.compile(r"^\[\[([ps]) (\d+)[^\]]*\]\]\s*$")
UNIT = re.compile(r"^\s*([ps])\s*(\d+)\s*$")


def flat(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace("ſ", "s").lower()
    return re.sub(r"[^a-z0-9]+", "", s)


_units: dict = {}


def units(wd: Path, sid: str):
    if sid not in _units:
        p = wd / "corpus" / f"{sid}.txt"
        if not p.exists():
            _units[sid] = None
        else:
            u, cur, buf = {}, None, []
            order = []
            for line in p.read_text(encoding="utf-8").split("\n"):
                m = MARK.match(line)
                if m:
                    if cur:
                        u[cur] = flat("\n".join(buf))
                    cur, buf = (m.group(1), int(m.group(2))), []
                    order.append(cur)
                elif line.startswith("=== END OF SOURCE"):
                    break
                elif cur:
                    buf.append(line)
            if cur:
                u[cur] = flat("\n".join(buf))
            _units[sid] = (u, order)
    return _units[sid]


def main():
    wd = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    task = json.loads((wd / "TASK.json").read_text())
    mode = task.get("mode", "propose")
    src = wd / ("THREADS.jsonl" if mode == "propose" else "DEBATE.jsonl")
    threads = {}
    for l in src.read_text(encoding="utf-8").split("\n"):
        if l.strip():
            t = json.loads(l)
            threads[t["id"]] = t
    inv = set()
    for line in (wd / "INVENTORY.md").read_text(encoding="utf-8").split("\n"):
        m = re.match(r"^([a-z0-9_]+) \|", line)
        if m:
            inv.add(m.group(1))
    errs, seen, quotes = [], {}, [0, 0]

    def err(w, m):
        errs.append(f"{w}: {m}")
    p = wd / "out" / "positions.jsonl"
    rows = []
    if not p.exists():
        errs.append("out/positions.jsonl missing")
    else:
        for i, l in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
            if l.strip():
                try:
                    rows.append((i, json.loads(l)))
                except json.JSONDecodeError as e:
                    errs.append(f"line {i}: not valid JSON ({e.msg})")
    for i, r in rows:
        tid = r.get("thread")
        w = f"line {i} ({tid})"
        if tid not in threads:
            err(w, "thread id not in your threads file"); continue
        if tid in seen:
            err(w, f"thread answered twice (also line {seen[tid]})")
        seen[tid] = i
        t = threads[tid]
        keys = set(t["keys"])
        members = {m["key"]: m for m in t["members"]}
        d = r.get("decision")
        if d not in DECISIONS:
            err(w, f"decision must be one of {sorted(DECISIONS)}")
        groups = r.get("groups") or []
        got = []
        gids = set()
        for g in groups:
            ks = g.get("keys") or []
            got += ks
            gid = g.get("id")
            if not isinstance(gid, str) or not SNAKE.match(gid):
                err(w, f"group id {gid!r} must be snake_case")
            elif gid not in ks and gid not in inv:
                err(w, f"group id {gid!r} must be one of the group's keys or a key from INVENTORY.md")
            gids.add(gid)
            if not str(g.get("label") or "").strip():
                err(w, f"group {gid}: missing label")
            if g.get("kind") not in KINDS:
                err(w, f"group {gid}: kind {g.get('kind')!r} not allowed")
        if sorted(got) != sorted(keys):
            err(w, f"groups must contain every thread key exactly once; thread keys are {sorted(keys)}")
        n = len(groups)
        if d == "merge" and n != 1:
            err(w, "merge means one group holding every key")
        if d == "distinct" and n != len(keys):
            err(w, "distinct means one group per key")
        if d == "mixed" and not (1 < n < len(keys)):
            err(w, "mixed means some keys merged and some kept apart")
        if d == "split" and not r.get("senses"):
            err(w, "split needs senses")
        for s in r.get("senses") or []:
            if s.get("key") not in keys:
                err(w, f"senses: key {s.get('key')!r} is not in this thread")
                continue
            svs = s.get("senses") or []
            if len(svs) < 2:
                err(w, f"senses of {s.get('key')}: give at least two")
            srcs = set(members[s["key"]]["sources"])
            for sv in svs:
                if not SNAKE.match(str(sv.get("id") or "")):
                    err(w, f"sense id {sv.get('id')!r} must be snake_case")
                if len(str(sv.get("gloss") or "").split()) < 4:
                    err(w, f"sense {sv.get('id')}: gloss of 4+ words")
                bad = [x for x in sv.get("sources") or [] if x not in srcs]
                if bad:
                    err(w, f"sense {sv.get('id')}: sources not among this key's sources: {bad[:3]}")
        for rel in r.get("relations") or []:
            if rel.get("type") not in RTYPES:
                err(w, f"relation type {rel.get('type')!r} not one of the 21")
            if rel.get("source") not in gids or rel.get("target") not in gids:
                err(w, "relations must join two of this position's group ids")
        if len(str(r.get("argument") or "").split()) < 30:
            err(w, "argument must reason from the books' usage (30+ words)")
        ev = r.get("evidence") or []
        if len(ev) < 2:
            err(w, "evidence: at least two quotations from the corpus")
        about = set()
        for e in ev:
            sid, q = e.get("source_id"), str(e.get("quote") or "")
            about.add(e.get("about"))
            if e.get("about") not in keys:
                err(w, f"evidence 'about' must be a thread key, got {e.get('about')!r}")
            us = units(wd, str(sid))
            if us is None:
                err(w, f"evidence source {sid!r}: no such file corpus/{sid}.txt"); continue
            m = UNIT.match(str(e.get("unit") or ""))
            if not m:
                err(w, f"evidence unit {e.get('unit')!r} must look like 'p 12' or 's 0042'"); continue
            u = (m.group(1), int(m.group(2)))
            umap, order = us
            if u not in umap:
                err(w, f"evidence unit {e.get('unit')} not in {sid}"); continue
            nw = len(q.split())
            if nw < 6 or nw > 50:
                err(w, f"quote has {nw} words; use 6-50"); continue
            fq = flat(q)
            j = order.index(u)
            hay = umap[u] + (umap[order[j + 1]] if j + 1 < len(order) else "")
            quotes[0] += 1
            if fq not in hay:
                where = next((f"{a} {b}" for (a, b), txt in umap.items() if fq in txt), None)
                err(w, f"quote not found in {sid} {e.get('unit')}" + (f" — it is in {where}" if where else "")
                    + f": \"{q[:80]}\"")
            else:
                quotes[1] += 1
        if len(keys) >= 2 and len(about & keys) < 2:
            err(w, "evidence must show the usage of at least two of the thread's keys")
        if mode == "debate":
            want = {pp.get("worker") for pp in t.get("positions") or []}
            rep = {x.get("to"): x for x in r.get("replies") or []}
            for wk in want:
                if len(str((rep.get(wk) or {}).get("reply") or "").split()) < 12:
                    err(w, f"replies: answer worker {wk}'s argument (12+ words)")
    missing = [t for t in threads if t not in seen]
    if missing:
        errs.append(f"{len(missing)} threads have no position, e.g. {missing[:6]}")
    print(f"{len(seen)}/{len(threads)} threads; quotes {quotes[1]}/{quotes[0]} found")
    for e in errs[:60]:
        print(" -", e)
    print("RESULT: PASS" if not errs else f"RESULT: FAIL ({len(errs)} errors)")
    sys.exit(0 if not errs else 1)


if __name__ == "__main__":
    main()

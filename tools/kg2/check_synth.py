#!/usr/bin/env python3
"""Check a synthesis worker's entries: one per batch concept, fields complete,
authors named in the entry actually attest the concept.

    python3 check_synth.py <workdir>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

DOMAINS = {"Moral Psychology", "Virtues and Vices", "Metaethics and Moral Epistemology",
           "Natural Theology and Religion", "Natural Law, Politics and Society", "Metaphysics and Mind",
           "Epistemology and Logic", "Aesthetics and Taste", "Women, Education and Marriage",
           "Persons, Types and Exemplars", "Method, Argument and Genre"}


def surname(a: str) -> str:
    return (a or "").split(",")[0].split()[-1].lower() if a else ""


def name_parts(a: str) -> set[str]:
    """Every word of a name ("Cockburn, Catharine Trotter" -> cockburn, catharine, trotter)."""
    import re
    return {w for w in re.findall(r"[a-z]+", (a or "").lower()) if len(w) >= 3}


def named(a: str, allowed: set[str]) -> bool:
    """An author the entry names is acceptable if any word of the name is a word of an
    attesting author's name: writers call Catharine Trotter Cockburn either."""
    return bool(name_parts(a) & allowed)


def main():
    wd = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    batch = {}
    for l in (wd / "BATCH.jsonl").read_text(encoding="utf-8").split("\n"):
        if l.strip():
            r = json.loads(l)
            batch[r["id"]] = r
    errs, seen = [], set()
    p = wd / "out" / "entries.jsonl"
    rows = []
    if not p.exists():
        errs.append("out/entries.jsonl missing")
    else:
        for i, l in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
            if not l.strip():
                continue
            try:
                rows.append((i, json.loads(l)))
            except json.JSONDecodeError as e:
                errs.append(f"line {i}: not valid JSON ({e.msg})")
    for i, r in rows:
        cid = r.get("id")
        w = f"line {i} ({cid})"
        if cid not in batch:
            errs.append(f"{w}: id not in BATCH.jsonl"); continue
        if cid in seen:
            errs.append(f"{w}: duplicate")
        seen.add(cid)
        b = batch[cid]
        allowed = set()
        for x in b.get("attestations") or []:
            allowed |= name_parts(x.get("author"))
        for rel in b.get("relations") or []:
            for x in rel.get("held_by", []) + rel.get("rejected_by", []):
                allowed |= name_parts(x)
        for x in b.get("comments") or []:
            allowed |= name_parts(x.get("author"))
        if len(str(r.get("definition") or "").split()) < 30:
            errs.append(f"{w}: definition must be 3-6 sentences (30+ words)")
        if len(str(r.get("debate") or "").split()) < 15 and len(b.get("attestations") or []) > 1:
            errs.append(f"{w}: debate must be 2-5 sentences naming authors")
        if r.get("domain") not in DOMAINS:
            errs.append(f"{w}: domain {r.get('domain')!r} not one of the eleven")
        if not str(r.get("subdomain") or "").strip():
            errs.append(f"{w}: missing subdomain")
        c = r.get("confidence")
        if not isinstance(c, (int, float)) or not 0 <= c <= 1:
            errs.append(f"{w}: confidence must be 0-1")
        bad = [a for a in r.get("key_authors") or [] if not named(a, allowed)]
        for s in r.get("senses") or []:
            bad += [a for a in s.get("authors") or [] if not named(a, allowed)]
        if bad:
            errs.append(f"{w}: authors not among this concept's attestations: {sorted(set(bad))[:5]}")
    missing = [k for k in batch if k not in seen]
    if missing:
        errs.append(f"{len(missing)} batch concepts have no entry, e.g. {missing[:8]}")
    print(f"{len(seen)}/{len(batch)} entries")
    for e in errs[:60]:
        print(" -", e)
    print("RESULT: PASS" if not errs else f"RESULT: FAIL ({len(errs)} errors)")
    sys.exit(0 if not errs else 1)


if __name__ == "__main__":
    main()

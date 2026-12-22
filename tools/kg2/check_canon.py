#!/usr/bin/env python3
"""Check a canonicaliser's decisions: every slice key decided once, targets real.

    python3 check_canon.py <workdir>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

KINDS = {"virtue", "vice", "passion_affection", "faculty", "principle_law", "doctrine_position",
         "theological", "metaphysical", "epistemic", "social_political", "institution_practice",
         "gender_education", "aesthetic", "method_argument", "person_type", "other"}


def main():
    wd = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    inv = set()
    for line in (wd / "INVENTORY.md").read_text(encoding="utf-8").split("\n"):
        m = re.match(r"^([a-z0-9_]+) \|", line)
        if m:
            inv.add(m.group(1))
    slice_rows = [json.loads(l) for l in (wd / "SLICE.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
    want = {r["key"]: r for r in slice_rows}
    errs, seen = [], {}
    p = wd / "out" / "decisions.jsonl"
    rows = []
    if not p.exists():
        errs.append("out/decisions.jsonl missing")
    else:
        for i, line in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError as e:
                errs.append(f"line {i}: not valid JSON ({e.msg})"); continue
            rows.append((i, r))
    for i, r in rows:
        k = r.get("key")
        w = f"line {i} ({k})"
        if k not in want:
            errs.append(f"{w}: not a key in SLICE.jsonl"); continue
        if k in seen:
            errs.append(f"{w}: decided twice (also line {seen[k]})")
        seen[k] = i
        s = r.get("same_as")
        if s is not None:
            if s not in inv:
                errs.append(f"{w}: same_as {s!r} is not a key in INVENTORY.md")
            elif s == k:
                errs.append(f"{w}: same_as points at itself; use null")
        if not r.get("label"):
            errs.append(f"{w}: missing label")
        if r.get("kind") not in KINDS:
            errs.append(f"{w}: kind {r.get('kind')!r} not allowed")
        srcs = set(want[k].get("sources") or [])
        for sv in r.get("senses") or []:
            if not re.match(r"^[a-z][a-z0-9_]*$", str(sv.get("id"))):
                errs.append(f"{w}: sense id {sv.get('id')!r} must be snake_case")
            bad = [x for x in sv.get("sources") or [] if x not in srcs]
            if bad:
                errs.append(f"{w}: sense {sv.get('id')} lists sources not under this key: {bad[:3]}")
    missing = [k for k in want if k not in seen]
    if missing:
        errs.append(f"{len(missing)} slice keys not decided, e.g. {missing[:10]}")
    print(f"{len(seen)}/{len(want)} keys decided, {sum(1 for _, r in rows if r.get('same_as'))} merged")
    for e in errs[:60]:
        print(" -", e)
    print("RESULT: PASS" if not errs else f"RESULT: FAIL ({len(errs)} errors)")
    sys.exit(0 if not errs else 1)


if __name__ == "__main__":
    main()

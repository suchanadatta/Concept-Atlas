#!/usr/bin/env python3
"""Canonicalisation wave: lay it out, then apply its decisions.

    python3 canon.py prep  <collected_dir> <wave_dir> [--slice 220]
    python3 canon.py apply <wave_dir> <canon.json> [--collected <collected_dir>]

prep: every distinct key (after light normalisation) goes in INVENTORY.md, the
reference each worker gets in full; the keys are cut into alphabetical slices,
each a task. A slice row carries the key's sources and up to four definitions
from different authors, so a worker can tell a synonym from a namesake.

apply: union-find over the same_as edges. A key's canonical id is the member
of its group with most sources. Components larger than MAX_GROUP are taken to
be chaining mistakes and are cut back to the edges pointing at their hub.
Sense splits become per-source overrides.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import live as live_providers  # noqa: E402
from merge import norm_key, jl  # noqa: E402

from paths import KG2, PROMPTS  # noqa: E402
MAX_GROUP = 25


def prep(col: Path, wave: Path, size: int, only: set | None = None):
    lc = jl(col / "concepts.jsonl")
    pool = {c["key"] for c in lc}
    K = defaultdict(lambda: dict(labels=Counter(), kinds=Counter(), forms=Counter(), sources=set(), defs=[]))
    authors = {}
    for c in lc:
        k = norm_key(c["key"], pool)
        r = K[k]
        r["labels"][c.get("label") or k] += 1
        r["kinds"][c.get("kind") or "other"] += 1
        for f in c.get("surface_forms") or []:
            r["forms"][f.lower()] += 1
        r["sources"].add(c["source_id"])
        r["defs"].append((c["source_id"], c.get("definition_in_source") or ""))
    keys = sorted(K)
    # merge / split / sense comments the reading workers left, by normalised key
    kc = defaultdict(list)
    for c in jl(col / "comments.jsonl"):
        t = str(c.get("target") or "")
        if t.startswith("concept:") and c.get("kind") in ("merge", "split", "sense", "definition"):
            kc[norm_key(t[8:], pool)].append({"source": c["source_id"], "kind": c.get("kind"),
                                              "comment": c.get("comment")})
    lines = ["# Concept key inventory", "", "key | label | kind | sources | surface forms", ""]
    for k in keys:
        r = K[k]
        lines.append(f"{k} | {r['labels'].most_common(1)[0][0]} | {r['kinds'].most_common(1)[0][0]} | "
                     f"{len(r['sources'])} | {', '.join(f for f, _ in r['forms'].most_common(6))}")
    inv = "\n".join(lines) + "\n"
    (wave / "work").mkdir(parents=True, exist_ok=True)
    (wave / "INVENTORY.md").write_text(inv, encoding="utf-8")
    tasks = []
    todo = [k for k in keys if only is None or k in only]
    for i in range(0, len(todo), size):
        sl = todo[i:i + size]
        name = f"slice-{i // size:03d}"
        wd = wave / "work" / name
        (wd / "out").mkdir(parents=True, exist_ok=True)
        shutil.copy2(wave / "INVENTORY.md", wd / "INVENTORY.md")
        shutil.copy2(PROMPTS / "canon.md", wd / "INSTRUCTIONS.md")
        shutil.copy2(KG2 / "check_canon.py", wd / "check.py")
        with open(wd / "SLICE.jsonl", "w", encoding="utf-8") as f:
            for k in sl:
                r = K[k]
                seen, defs = set(), []
                for sid, d in r["defs"]:
                    if sid in seen or not d:
                        continue
                    seen.add(sid); defs.append({"source": sid, "definition": d[:420]})
                    if len(defs) == 4:
                        break
                f.write(json.dumps(dict(key=k, label=r["labels"].most_common(1)[0][0],
                                        kind=r["kinds"].most_common(1)[0][0],
                                        n_sources=len(r["sources"]), sources=sorted(r["sources"]),
                                        surface_forms=[x for x, _ in r["forms"].most_common(10)],
                                        definitions=defs, comments=kc.get(k, [])[:8]),
                                   ensure_ascii=False) + "\n")
        msg = (f"Canonicalise slice {name}: {len(sl)} concept keys ({sl[0]} … {sl[-1]}). "
               f"The attached INSTRUCTIONS.md is your specification; INVENTORY.md (attached) lists every key "
               f"in the corpus; SLICE.jsonl (attached) holds the keys you decide. Write ./out/decisions.jsonl "
               f"with one line per slice key, run `python3 check.py .` until RESULT: PASS, then end with the VERDICT line.")
        tasks.append(f"@@dir={wd}@@ @@attach={wd}/INSTRUCTIONS.md@@ @@attach={wd}/INVENTORY.md@@ "
                     f"@@attach={wd}/SLICE.jsonl@@ {msg}")
    return keys, tasks


def apply(wave: Path, dest: Path):
    dec, nsrc = {}, {}
    for wd in sorted((wave / "work").iterdir()):
        for r in jl(wd / "SLICE.jsonl"):
            nsrc[r["key"]] = r["n_sources"]
        for r in jl(wd / "out" / "decisions.jsonl"):
            if r.get("key"):
                dec[r["key"]] = r
    parent = {k: k for k in nsrc}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    edges = [(k, r["same_as"]) for k, r in dec.items() if r.get("same_as") in parent]
    for a, b in edges:
        parent[find(a)] = find(b)
    comps = defaultdict(list)
    for k in parent:
        comps[find(k)].append(k)
    # cut oversized components back to their hub
    for root, mem in list(comps.items()):
        if len(mem) > MAX_GROUP:
            hub = max(mem, key=lambda k: nsrc.get(k, 0))
            for k in mem:
                parent[k] = k
            for a, b in edges:
                if a in mem and b == hub:
                    parent[a] = hub
    comps = defaultdict(list)
    for k in parent:
        comps[find(k)].append(k)
    by_key, concepts = {}, {}
    for mem in comps.values():
        g = max(mem, key=lambda k: (nsrc.get(k, 0), -len(k)))
        for k in mem:
            by_key[k] = g
        lab = Counter(dec[k]["label"] for k in mem if k in dec and dec[k].get("label"))
        kind = Counter(dec[k]["kind"] for k in mem if k in dec and dec[k].get("kind"))
        concepts[g] = dict(label=(dec.get(g) or {}).get("label") or (lab.most_common(1)[0][0] if lab else g),
                           kind=(dec.get(g) or {}).get("kind") or (kind.most_common(1)[0][0] if kind else None),
                           members=sorted(mem))
    by_source_key = {}
    for k, r in dec.items():
        for sv in r.get("senses") or []:
            if sv.get("id") and sv["id"] != by_key.get(k):
                for sid in sv.get("sources") or []:
                    by_source_key[f"{sid}||{k}"] = sv["id"]
                concepts.setdefault(sv["id"], dict(label=sv.get("gloss", sv["id"])[:60], kind=r.get("kind"),
                                                   members=[k], sense_of=by_key.get(k)))
    out = dict(by_key=by_key, by_source_key=by_source_key, concepts=concepts,
               stats=dict(keys=len(nsrc), decided=len(dec), canonical=len({*by_key.values()}),
                          merged=sum(1 for k, g in by_key.items() if k != g), sense_overrides=len(by_source_key)))
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["stats"], indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "apply"])
    ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--slice", type=int, default=220)
    ap.add_argument("--only", help="comma-separated keys to decide (inventory still lists all)")
    args = ap.parse_args()
    if args.cmd == "prep":
        wave = Path(args.b)
        only = set(args.only.split(",")) if args.only else None
        keys, tasks = prep(Path(args.a), wave, args.slice, only)
        provs = live_providers()
        plan = defaultdict(list)
        for i, t in enumerate(tasks):
            plan[provs[i % len(provs)]].append(t)
        for p, ts in plan.items():
            (wave / f"tasks-{p}.txt").write_text("\n".join(ts) + "\n", encoding="utf-8")
        print(f"{len(keys)} keys in {len(tasks)} slices over {len(plan)} keys; "
              f"inventory {(wave / 'INVENTORY.md').stat().st_size // 1024} KB")
    else:
        apply(Path(args.a), Path(args.b))


if __name__ == "__main__":
    main()

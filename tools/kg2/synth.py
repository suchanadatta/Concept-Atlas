#!/usr/bin/env python3
"""Synthesis wave: the map's own entry for every core concept.

    python3 synth.py prep  <map_dir> <wave_dir> [--batch 30] [--only-changed <delta_ids.json>]
    python3 synth.py apply <wave_dir> <meta.json>

prep: core concepts (attested by 2+ works, or weight >= 0.05) in batches; each
batch row carries up to 12 attestations (one per work, strongest first) and the
concept's 12 heaviest relations with who holds and who rejects them.
apply: collect entries into meta.json ({id: {definition, senses, debate,
domain, subdomain, parents, key_authors, confidence}}), which merge.py --meta
folds into the map.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import live as live_providers  # noqa: E402
from merge import jl  # noqa: E402

from paths import KG2, PROMPTS  # noqa: E402
PROVS = live_providers()


def prep(mp: Path, wave: Path, size: int, only: set | None):
    concepts = jl(mp / "concepts.jsonl")
    rels = jl(mp / "relations.jsonl")
    com = defaultdict(list)
    for c in jl(mp / "comments.jsonl"):
        if c["target"].startswith("concept:"):
            com[c["target"][8:]].append(c)
    by_c = defaultdict(list)
    for r in rels:
        by_c[r["source"]].append(r); by_c[r["target"]].append(r)
    core = [c for c in concepts if (c["n_works"] >= 2 or c["weight"] >= 0.05) and (only is None or c["id"] in only)]
    # keep related concepts together: sort by domain-ish kind, then weight
    core.sort(key=lambda c: (c["kind"] or "", -c["weight_raw"]))
    (wave / "work").mkdir(parents=True, exist_ok=True)
    plan = defaultdict(list)
    for bi in range(0, len(core), size):
        batch = core[bi:bi + size]
        wd = wave / "work" / f"batch-{bi // size:03d}"
        (wd / "out").mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROMPTS / "synth.md", wd / "INSTRUCTIONS.md")
        shutil.copy2(KG2 / "check_synth.py", wd / "check.py")
        with open(wd / "BATCH.jsonl", "w", encoding="utf-8") as f:
            for c in batch:
                atts, seen = [], set()
                for x in c["attestations"]:
                    if x["work"] in seen:
                        continue
                    seen.add(x["work"])
                    atts.append(dict(author=x.get("author"), year=x.get("year"), source=x["source_id"],
                                     position=x.get("position"), salience=x.get("salience"),
                                     definition=x.get("definition"),
                                     quote=(x.get("evidence") or [{}])[0].get("quote")))
                    if len(atts) == 12:
                        break
                rr = sorted(by_c[c["id"]], key=lambda r: -r["weight_raw"])[:12]
                f.write(json.dumps(dict(
                    id=c["id"], label=c["label"], kind=c["kind"], works=c["n_works"], years=c["years"],
                    aliases=c["aliases"][:12], attestations=atts,
                    comments=[dict(author=x.get("author"), kind=x.get("kind"), comment=x.get("comment"),
                                   quote=x.get("quote")) for x in com.get(c["id"], [])[:15]],
                    relations=[dict(source=r["source"], type=r["type"], target=r["target"], works=r["n_works"],
                                    consensus=r["consensus"], held_by=r["endorsed_by"][:8],
                                    rejected_by=r["rejected_by"][:8]) for r in rr]), ensure_ascii=False) + "\n")
        msg = (f"Write the concept-map entries for synthesis batch {wd.name} ({len(batch)} concepts). "
               f"INSTRUCTIONS.md (attached) is your specification; BATCH.jsonl (attached) holds the concepts and "
               f"their attestations. Write ./out/entries.jsonl, run `python3 check.py .` until RESULT: PASS, "
               f"then end with the VERDICT line.")
        plan[PROVS[(bi // size) % len(PROVS)]].append(
            f"@@dir={wd}@@ @@attach={wd}/INSTRUCTIONS.md@@ @@attach={wd}/BATCH.jsonl@@ {msg}")
    for p, ls in plan.items():
        (wave / f"tasks-{p}.txt").write_text("\n".join(ls) + "\n", encoding="utf-8")
    print(f"{len(core)} core concepts in {sum(len(v) for v in plan.values())} batches")


def apply(wave: Path, dest: Path):
    meta = json.loads(dest.read_text()) if dest.exists() else {}
    n = 0
    for wd in sorted((wave / "work").iterdir()):
        for r in jl(wd / "out" / "entries.jsonl"):
            if r.get("id"):
                meta[r["id"]] = {k: r.get(k) for k in ("label", "definition", "senses", "debate", "domain",
                                                        "subdomain", "parents", "key_authors", "confidence")}
                n += 1
    dest.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{n} entries applied; {len(meta)} concepts have map entries")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "apply"]); ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--batch", type=int, default=30); ap.add_argument("--only-changed")
    x = ap.parse_args()
    if x.cmd == "prep":
        only = set(json.loads(Path(x.only_changed).read_text())) if x.only_changed else None
        prep(Path(x.a), Path(x.b), x.batch, only)
    else:
        apply(Path(x.a), Path(x.b))


if __name__ == "__main__":
    main()

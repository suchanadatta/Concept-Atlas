#!/usr/bin/env python3
"""One file for the whole concept atlas: everything the system reads.

    python3 export_atlas.py <map_dir> <collected_dir> <out.json> [--round N] [--converged]

Writes <out.json> and <out.json>.zst. Sections:

  meta        format, build time, round, convergence, counts
  sources     every source: id, work group, author, group, year, kind, units,
              title, genre, summary, aims, structure, interlocutors
  works       work groups (the same text held more than once)
  authors     the author registry (sex, life dates, group, sources)
  concepts    id, label, kind, category, definition, senses, debate, aliases,
              weight, works, authors, groups, years, positions, attestations
              (each: source, salience, units, the work's own definition, evidence)
  relations   id, source, type, target, weight, consensus, endorsed_by,
              rejected_by, reported_views, groups, years, attestations
  claims      every thesis, with its argument, concepts, stance and evidence
  citations   who cites whom, where
  comments    what the reading workers said about concepts and relations
  coverage    per source, a gist and the concepts of every run of pages
  taxonomy    domain -> subdomain -> concept ids
  metrics     the merge's metrics, including the round-on-round delta
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from merge import jl, load_meta  # noqa: E402

from paths import KG, REPO  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("map"); ap.add_argument("collected"); ap.add_argument("out")
    ap.add_argument("--round", type=int); ap.add_argument("--converged", action="store_true")
    a = ap.parse_args()
    mp, col, out = Path(a.map), Path(a.collected), Path(a.out)
    meta = load_meta()
    cat = {c["book_id"]: c for c in json.loads((KG / "catalog.json").read_text())}
    wg = json.loads((KG / "work_groups.json").read_text())
    reg = json.loads((REPO / "concept_maps" / "graph-ui" / "data" / "authors.json").read_text())
    l2g = json.loads((mp / "local_to_global.json").read_text())

    sources = {}
    for s in jl(col / "sources.jsonl"):
        sid = s["source_id"]
        w = s.get("work") or {}
        rec = sources.setdefault(sid, dict(
            id=sid, **{k: meta.get(sid, {}).get(k) for k in ("work", "author", "author_key", "group", "year", "kind")},
            collection=cat.get(sid, {}).get("collection"), units=cat.get(sid, {}).get("units"),
            tokens=cat.get(sid, {}).get("tokens"), unit=cat.get(sid, {}).get("unit"),
            title=w.get("title"), genre=w.get("genre"), printed_year=w.get("year"),
            summary=w.get("summary"), aims=w.get("aims") or [], structure=w.get("structure") or [],
            interlocutors=w.get("interlocutors") or [], thin_source=w.get("thin_source"),
            parts=[], check_ok=True))
        rec["parts"].append(s.get("part"))
        rec["check_ok"] = rec["check_ok"] and bool(s.get("check_ok"))
        if s.get("part") and s.get("part") != "1/" + s["part"].split("/")[1]:
            # later parts of a split source add their summary and structure
            rec["summary"] = (rec["summary"] or "") + "\n\n" + (w.get("summary") or "")
            rec["structure"] += w.get("structure") or []
            rec["interlocutors"] += w.get("interlocutors") or []

    coverage = defaultdict(list)
    for c in jl(col / "coverage.jsonl"):
        sid = c["source_id"]
        coverage[sid].append(dict(units=c.get("units"), gist=c.get("gist"),
                                  concepts=sorted({l2g.get(f"{sid}||{k}", k) for k in c.get("concepts") or []})))

    concepts = jl(mp / "concepts.jsonl")
    tax = defaultdict(lambda: defaultdict(list))
    for c in concepts:
        cat_ = c.get("category") or [None, None]
        dom = cat_[0] if cat_ and cat_[0] else "Unclassified"
        sub = cat_[1] if len(cat_) > 1 and cat_[1] else "—"
        tax[dom][sub].append(c["id"])

    metrics = json.loads((mp / "metrics.json").read_text())
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    atlas = dict(
        meta=dict(format="bmoral-concept-atlas/2", built=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  round=a.round, converged=a.converged, code=head,
                  counts=dict(sources=len(sources), works=len(wg["groups"]), concepts=len(concepts),
                              relations=metrics.get("relations"), claims=metrics.get("claims"),
                              citations=metrics.get("citations"), comments=metrics.get("comments"))),
        sources=sorted(sources.values(), key=lambda s: s["id"]),
        works=wg["groups"],
        authors=reg["authors"],
        concepts=concepts,
        relations=jl(mp / "relations.jsonl"),
        claims=jl(mp / "claims.jsonl"),
        citations=jl(mp / "citations.jsonl"),
        comments=jl(mp / "comments.jsonl"),
        coverage=dict(coverage),
        taxonomy={d: dict(s) for d, s in sorted(tax.items())},
        metrics=metrics,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".part")
    tmp.write_text(json.dumps(atlas, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out)
    subprocess.run(["zstd", "-q", "-19", "-T0", "-f", str(out), "-o", str(out) + ".zst"], check=True)
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB ({Path(str(out) + '.zst').stat().st_size / 1e6:.1f} MB zst); "
          f"{json.dumps(atlas['meta']['counts'])}")


if __name__ == "__main__":
    main()

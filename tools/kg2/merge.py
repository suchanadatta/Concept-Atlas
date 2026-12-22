#!/usr/bin/env python3
"""Merge every source's verified extraction into one weighted concept map.

    python3 merge.py <collected_dir> <out_dir> [--canon canon.json] [--prev <prev_map_dir>]

<collected_dir> is collect.py's output. --canon maps local concept keys to
global ids ({"by_key": {key: gid}, "by_source_key": {"<source>||<key>": gid},
"concepts": {gid: {label, kind, ...}}}); without it a key is its own id after
light normalisation. --prev is the previous round's map, used to report how
much changed (the convergence measure).

Weights are counted per WORK, not per file: the same text scanned twice or
transcribed once more is one testimony (work_groups.json).

  concept.weight     sum over works of the best attestation, salience scaled by
                     how many units discuss it; also normalised to 0-1
  relation.weight    sum over works of strength x confidence (a reported view
                     counts half) — how much the period discusses the link
  relation.consensus (endorsing - rejecting) / (endorsing + rejecting), -1..1
                     — whether the works that discuss the link hold it

Writes concepts.jsonl, relations.jsonl, claims.jsonl, citations.jsonl,
authors.json, metrics.json (and delta.json when --prev is given).
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from paths import KG, REPO

SYMMETRIC = {"contrasts_with", "compatible_with", "opposes", "analogous_to"}
ARCHAIC = {"vertue": "virtue", "vertues": "virtue", "honour": "honor", "publick": "public",
           "oeconomy": "economy", "phantasy": "fancy", "musick": "music", "logick": "logic",
           "ethicks": "ethics", "politicks": "politics", "physick": "physic", "chearfulness": "cheerfulness"}


def jl(p: Path):
    """JSONL rows; a malformed line (a worker cut off mid-write) is skipped, not fatal."""
    if not p.exists():
        return []
    rows = []
    for l in p.read_text(encoding="utf-8").split("\n"):
        if l.strip():
            try:
                r = json.loads(l)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict):
                rows.append(r)
    return rows


def norm_key(k: str, pool: set[str]) -> str:
    parts = [ARCHAIC.get(t, t) for t in k.lower().strip("_").split("_") if t]
    parts = [t for t in parts if t not in ("the", "of") or len(parts) <= 2]
    key = "_".join(parts) or k
    # fold a plural onto its singular when the singular is in use elsewhere
    for a, b in (("ies", "y"), ("es", ""), ("s", "")):
        if key.endswith(a) and key[: -len(a)] + b in pool and not key.endswith("ss"):
            return key[: -len(a)] + b
    return key


def name_words(label: str) -> frozenset:
    """A label's words without case, order, articles or a plural s."""
    ws = set()
    for w in re.findall(r"[a-z]+", str(label).lower()):
        if w not in ("the", "a", "an", "of", "and"):
            ws.add(w[:-1] if w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 3 else w)
    return frozenset(ws)


def load_meta():
    cat = {c["book_id"]: c for c in json.loads((KG / "catalog.json").read_text())}
    wg = json.loads((KG / "work_groups.json").read_text())["source_to_work"]
    reg = json.loads((REPO / "concept_maps" / "graph-ui" / "data" / "authors.json").read_text())
    who = {b: a for a in reg["authors"] for b in a["book_ids"]}

    def group(sex):
        s = str(sex or "U").upper()
        return "women" if s.startswith("F") else "joint" if "&" in s else "men" if s.startswith("M") else "unattributed"
    meta = {}
    for b, c in cat.items():
        a = who.get(b, {})
        m = re.match(r"^[A-Za-z\-]+_(\d{4})", b)
        meta[b] = dict(work=wg.get(b, b), author=a.get("name"), author_key=a.get("key"),
                       group=group(a.get("sex")),
                       year=int(m.group(1)) if m else (a.get("first_year") if a.get("books") == 1 else None),
                       kind=c["kind"])
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("collected"); ap.add_argument("out")
    ap.add_argument("--canon"); ap.add_argument("--prev"); ap.add_argument("--meta")
    a = ap.parse_args()
    col, out = Path(a.collected), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = load_meta()
    canon = json.loads(Path(a.canon).read_text()) if a.canon else {}
    by_sk, by_k, cmeta = canon.get("by_source_key", {}), canon.get("by_key", {}), canon.get("concepts", {})
    sense_gloss = {k: v.get("label") for k, v in cmeta.items() if v.get("sense_of")}
    # synthesis entries (definition, senses, debate, domain) override canon labels
    if a.meta and Path(a.meta).exists():
        for k, v in json.loads(Path(a.meta).read_text()).items():
            m = dict(cmeta.get(k, {}))
            m.update({kk: vv for kk, vv in v.items() if vv})
            if v.get("domain"):
                m["category"] = [v["domain"], v.get("subdomain")]
            cmeta[k] = m

    lc = jl(col / "concepts.jsonl")
    pool = {c["key"] for c in lc}

    def gid(source_id, key):
        nk = norm_key(key, pool)
        return (by_sk.get(f"{source_id}||{key}") or by_sk.get(f"{source_id}||{nk}")
                or by_k.get(key) or by_k.get(nk) or nk)

    # ── concepts
    C = defaultdict(lambda: dict(att=[], labels=Counter(), kinds=Counter(), forms=Counter()))
    local2g = {}
    for c in lc:
        g = gid(c["source_id"], c["key"])
        local2g[(c["source_id"], c["key"])] = g
        m = meta.get(c["source_id"], {})
        rec = C[g]
        rec["labels"][c.get("label") or c["key"]] += 1
        rec["kinds"][c.get("kind") or "other"] += 1
        for f in c.get("surface_forms") or []:
            rec["forms"][f] += 1
        depth = min(1.0, 0.5 + len(c.get("units") or []) / 20)
        rec["att"].append(dict(source_id=c["source_id"], work=m.get("work", c["source_id"]),
                               author=m.get("author"), group=m.get("group"), year=m.get("year"),
                               salience=c.get("salience") or 0, position=c.get("author_position"),
                               n_units=len(c.get("units") or []), units=c.get("units") or [],
                               score=round((c.get("salience") or 0) * depth, 4),
                               definition=c.get("definition_in_source"),
                               senses=c.get("senses_in_source") or [],
                               evidence=(c.get("evidence") or [])[:3]))
    concepts = {}
    for g, r in C.items():
        best = {}
        for x in r["att"]:
            if x["score"] > best.get(x["work"], -1):
                best[x["work"]] = x["score"]
        works = set(best)
        cm = cmeta.get(g, {})
        concepts[g] = dict(
            id=g, label=cm.get("label") or r["labels"].most_common(1)[0][0],
            kind=cm.get("kind") or r["kinds"].most_common(1)[0][0],
            category=cm.get("category"), definition=cm.get("definition"),
            senses=cm.get("senses"), debate=cm.get("debate"), parents=cm.get("parents"),
            key_authors=cm.get("key_authors"),
            aliases=[f for f, _ in r["forms"].most_common(40)],
            weight_raw=round(sum(best.values()), 4),
            n_sources=len({x["source_id"] for x in r["att"]}), n_works=len(works),
            authors=sorted({x["author"] for x in r["att"] if x["author"]}),
            groups=dict(Counter(meta.get(x["source_id"], {}).get("group") for x in r["att"])),
            years=[min((x["year"] for x in r["att"] if x["year"]), default=None),
                   max((x["year"] for x in r["att"] if x["year"]), default=None)],
            positions=dict(Counter(x["position"] for x in r["att"])),
            attestations=sorted(r["att"], key=lambda x: -x["score"]))
    top = max((c["weight_raw"] for c in concepts.values()), default=1) or 1
    for c in concepts.values():
        c["weight"] = round(c["weight_raw"] / top, 4)
    # a sense the council split off keeps its parent's name in the readers' labels
    # and in synthesis ("Charity" twice); name the sense by what sets it apart
    for g, c in concepts.items():
        par = (cmeta.get(g) or {}).get("sense_of")
        par = by_k.get(par, par) if par else None
        if not par or par not in concepts or par == g:
            continue
        if name_words(c["label"]) != name_words(concepts[par]["label"]):
            continue
        q = [t for t in g.split("_") if t not in par.split("_") and t not in ("of", "the", "and")]
        if q and not all(t.isdigit() for t in q):
            c["label"] = f"{c['label']} ({' '.join(q)})"
        elif sense_gloss.get(g):
            c["label"] = f"{c['label']} ({' '.join(sense_gloss[g].split()[:5])})"

    # ── relations
    R = defaultdict(list)
    for r in jl(col / "relations.jsonl"):
        s = local2g.get((r["source_id"], r["source"]))
        t = local2g.get((r["source_id"], r["target"]))
        if not s or not t or s == t:
            continue
        typ = r["type"]
        if typ in SYMMETRIC and t < s:
            s, t = t, s
        m = meta.get(r["source_id"], {})
        reported = r.get("asserted_by", "author") != "author"
        v = (r.get("strength") or 0) * (r.get("confidence") or 0) * (0.5 if reported else 1.0)
        R[(s, typ, t)].append(dict(source_id=r["source_id"], work=m.get("work", r["source_id"]),
                                   author=m.get("author"), group=m.get("group"), year=m.get("year"),
                                   asserted_by=r.get("asserted_by"), position=r.get("author_position"),
                                   strength=r.get("strength"), confidence=r.get("confidence"),
                                   value=round(v, 4), explanation=r.get("explanation"),
                                   qualification=r.get("qualification"),
                                   evidence=(r.get("evidence") or [])[:2]))
    relations = []
    for (s, typ, t), att in R.items():
        best, endorse, reject = {}, {}, {}
        for x in att:
            w = x["work"]
            best[w] = max(best.get(w, 0), x["value"])
            if x["position"] == "rejects":
                reject[w] = max(reject.get(w, 0), x["value"] or 0.01)
            elif x["position"] in ("endorses", "qualifies") and x["asserted_by"] == "author":
                endorse[w] = max(endorse.get(w, 0), x["value"] * (0.6 if x["position"] == "qualifies" else 1))
        e, j = sum(endorse.values()), sum(reject.values())
        relations.append(dict(
            id=f"{s}|{typ}|{t}", source=s, type=typ, target=t, symmetric=typ in SYMMETRIC,
            weight_raw=round(sum(best.values()), 4), n_works=len(best),
            n_sources=len({x["source_id"] for x in att}),
            consensus=round((e - j) / (e + j), 3) if e + j else None,
            endorsed_by=sorted({x["author"] for x in att if x["work"] in endorse and x["author"]}),
            rejected_by=sorted({x["author"] for x in att if x["work"] in reject and x["author"]}),
            reported_views=sorted({x["asserted_by"].split(":", 1)[1] for x in att
                                   if str(x["asserted_by"]).startswith("reported:")}),
            groups=dict(Counter(x["group"] for x in att)),
            years=[min((x["year"] for x in att if x["year"]), default=None),
                   max((x["year"] for x in att if x["year"]), default=None)],
            attestations=sorted(att, key=lambda x: -x["value"])))
    rtop = max((r["weight_raw"] for r in relations), default=1) or 1
    for r in relations:
        r["weight"] = round(r["weight_raw"] / rtop, 4)
    relations.sort(key=lambda r: -r["weight_raw"])

    # ── claims and citations, keys mapped to global ids
    claims = []
    for c in jl(col / "claims.jsonl"):
        c["concepts"] = sorted({local2g.get((c["source_id"], k), k) for k in c.get("concepts") or []})
        c.update({k: meta.get(c["source_id"], {}).get(k) for k in ("work", "author", "group", "year")})
        claims.append(c)
    cites = jl(col / "citations.jsonl")
    # comments: worker-local keys in the target become map ids, so a comment on
    # one book's "love_of_self" reaches every book that attests self_love
    comments = []
    for c in jl(col / "comments.jsonl") + list(canon.get("comments", [])):
        c = dict(c)
        sid, t = c["source_id"], c["target"]
        if t.startswith("concept:"):
            k = t[8:]
            c["target"] = "concept:" + local2g.get((sid, k), gid(sid, k))
        elif t.startswith("relation:"):
            a_, typ, b_ = (t[9:].split("|") + ["", "", ""])[:3]
            ga, gb = local2g.get((sid, a_), gid(sid, a_)), local2g.get((sid, b_), gid(sid, b_))
            if typ in SYMMETRIC and gb < ga:
                ga, gb = gb, ga
            c["target"] = f"relation:{ga}|{typ}|{gb}"
        c.update({k: meta.get(sid, {}).get(k) for k in ("author", "work", "year")})
        c["id"] = "m" + __import__("hashlib").sha1(f"{sid}|{t}|{c.get('comment')}".encode()).hexdigest()[:10]
        comments.append(c)
    ncom = Counter(c["target"][8:] for c in comments if c["target"].startswith("concept:"))
    for g, c in concepts.items():
        c["n_comments"] = ncom.get(g, 0)
    for c in cites:
        c["from_author"] = meta.get(c["source_id"], {}).get("author")

    def dump(name, rows):
        with open(out / name, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    dump("concepts.jsonl", sorted(concepts.values(), key=lambda c: -c["weight_raw"]))
    dump("relations.jsonl", relations)
    dump("claims.jsonl", claims)
    dump("citations.jsonl", cites)
    dump("comments.jsonl", comments)
    for extra in ("responses.jsonl", "changes.jsonl"):
        if (col / extra).exists():
            (out / extra).write_text((col / extra).read_text(encoding="utf-8"), encoding="utf-8")
    (out / "local_to_global.json").write_text(json.dumps(
        {f"{s}||{k}": g for (s, k), g in local2g.items()}, ensure_ascii=False), encoding="utf-8")

    metrics = dict(concepts=len(concepts), relations=len(relations), claims=len(claims),
                   citations=len(cites), comments=len(comments),
                   works=len({m["work"] for m in meta.values()}),
                   concepts_multi_work=sum(c["n_works"] > 1 for c in concepts.values()),
                   relations_multi_work=sum(r["n_works"] > 1 for r in relations),
                   relation_types=dict(Counter(r["type"] for r in relations)),
                   contested_relations=sum(1 for r in relations if r["consensus"] is not None and r["consensus"] < 0.5
                                           and r["rejected_by"]))
    if a.prev:
        metrics["delta"] = delta(Path(a.prev), concepts, relations)
        (out / "delta.json").write_text(json.dumps(metrics["delta"], indent=1), encoding="utf-8")
    (out / "metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    print(json.dumps(metrics, indent=1))


def delta(prev_dir: Path, concepts: dict, relations: list):
    """How much the map moved since the previous round: the convergence measure."""
    pc = {c["id"]: c for c in jl(prev_dir / "concepts.jsonl")}
    pr = {r["id"]: r for r in jl(prev_dir / "relations.jsonl")}
    # only count what the map stands behind: items at least two works attest
    # (ignore the long tail of single mentions, which each re-read reshuffles).
    # This used to be "2+ works, or a normalised weight above 0.02 / 0.05", but
    # normalised weights are relative to the strongest item: when the top
    # relation rose from 14.3 to 34.0 (round 2), no single-work relation could
    # reach 0.05 any more, so the two rounds' "core" sets were defined
    # differently and 2,928 relations seemed to vanish that had only been
    # rescaled. Counting works is the same in every round.
    def core(d): return {k for k, v in d.items() if v["n_works"] >= 2}
    cn, cp = core(concepts), core(pc)
    rn, rp = core({r["id"]: r for r in relations}), core(pr)
    jac = lambda x, y: len(x & y) / len(x | y) if x | y else 1.0
    common = rn & rp
    rnow = {r["id"]: r for r in relations}
    # weight change on the previous round's scale (its top relation = 1), so a
    # stronger top relation does not read as every other weight moving
    ptop = max((r["weight_raw"] for r in pr.values()), default=1) or 1
    drift = (sum(abs(rnow[k]["weight_raw"] - pr[k]["weight_raw"]) for k in common) / len(common) / ptop
             if common else 0.0)
    return dict(concept_jaccard=round(jac(cn, cp), 4), relation_jaccard=round(jac(rn, rp), 4),
                concepts_added=len(cn - cp), concepts_removed=len(cp - cn),
                relations_added=len(rn - rp), relations_removed=len(rp - rn),
                relation_weight_drift=round(drift, 4), core_concepts=len(cn), core_relations=len(rn))


if __name__ == "__main__":
    main()

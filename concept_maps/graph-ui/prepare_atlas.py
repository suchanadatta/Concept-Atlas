#!/usr/bin/env python3
"""Build the Concept Atlas's data from the rebuilt concept map (atlas.json).

    python3 prepare_atlas.py [--atlas PATH] [--out DIR]

The atlas (format bmoral-concept-atlas/2, see tools/kg2/ATLAS_FORMAT.md) is one
50 MB document. The browser gets it in two layers:

  data/atlas-graph.json     what the map draws, loaded at start: every concept and
                            relation with the fields the graph, the filters, the
                            tooltips and search need; the categories; the queries
  data/atlas/c/<id>.json    one concept's whole entry, fetched when it is opened:
                            the map's definition, senses and debate; every source
                            that attests it, with its own definition and quotations;
                            its relations with each author's explanation; the
                            claims that use it; the readers' comments on it

Every quotation is given the reader's page (1-based, as the PDF viewer counts) and,
for scanned books, the box of the OCR blocks it was found in, so opening it shows the
passage marked on the page. Clean transcriptions have no pages: their quotations
open the text and scroll to the passage.

Default atlas: $BMORAL_ATLAS, else the final atlas of the reconstruction, else the
latest round's.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("BMORAL_REPO") or HERE.parents[1])
sys.path.insert(0, str(REPO / "tools" / "kg2"))
from check_extract import flat  # noqa: E402  letters-only matching, as the pipeline checked quotes

from paths import KG  # noqa: E402  $BMORAL_KG2, else <checkout>-kg2
PDF_DIRS = [REPO / "data" / "full_set_pdfs" / "pdf", REPO / "data" / "BMoral_pdf_collection"]
OCR_DIRS = [REPO / "outputs" / "full_set", REPO / "outputs" / "corpus"]
V1_QUERIES = REPO / "concept_maps" / "final" / "query_concept_map.json"
V1_GRAPH = REPO / "concept_maps" / "final" / "concept_graph.jsonl"

GROUP_ORDER = ["women", "men", "joint", "unattributed"]
SINGLE = "Single-work concepts"      # concepts one work attests: no synthesis, no domain
PALETTE = {
    "Virtues and Vices": "#7B68B5",
    "Moral Psychology": "#C15B5B",
    "Metaethics and Moral Epistemology": "#5E5AA8",
    "Natural Theology and Religion": "#D9A441",
    "Natural Law, Politics and Society": "#C86FA6",
    "Metaphysics and Mind": "#4E79A7",
    "Epistemology and Logic": "#5FA052",
    "Women, Education and Marriage": "#B9673F",
    "Aesthetics and Taste": "#6AAFA9",
    "Method, Argument and Genre": "#9C755F",
    "Persons, Types and Exemplars": "#76A0B7",
    SINGLE: "#A8A296",
}
FALLBACK = ["#B07AA1", "#76B7B2", "#EDC948", "#FF9DA7", "#79706E"]
DEFAULT_VISIBLE = 320                # concepts drawn at first; the slider reveals the rest
EV_PER_SOURCE = 3                    # quotations kept per attesting source in a detail file
REL_ATT_MAX = 8                      # attestations kept per relation in a detail file


def default_atlas() -> Path:
    if os.environ.get("BMORAL_ATLAS"):
        return Path(os.environ["BMORAL_ATLAS"])
    final = KG / "atlas" / "atlas.json"
    if final.exists():
        return final
    rounds = sorted(KG.glob("maps/r*/atlas.json"), key=lambda p: int(p.parent.name[1:]))
    return rounds[-1] if rounds else final


def load_atlas(path: Path) -> dict:
    if path.suffix == ".zst":
        raw = subprocess.run(["zstd", "-dcq", str(path)], check=True, capture_output=True).stdout
        return json.loads(raw)
    return json.loads(path.read_text(encoding="utf-8"))


def safe_name(cid: str) -> str:
    """Concept ids are snake_case already; guard the file name anyway."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", cid)


def short_title(t: str, n: int = 90) -> str:
    t = re.split(r"(?<=[a-z])\. |; |: ", (t or "").strip(), maxsplit=1)[0]
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def cap(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


# ---------------------------------------------------------------- books on disk
def pdf_index() -> dict:
    out = {}
    for d in PDF_DIRS:
        if d.exists():
            for p in d.rglob("*.pdf"):
                out.setdefault(p.stem, p)
    return out


def ocr_file(book_id: str):
    for d in OCR_DIRS:
        c = d / book_id / f"{book_id}.pages.jsonl"
        if c.exists():
            return c
    for d in OCR_DIRS:
        for c in d.rglob(f"{book_id}.pages.jsonl"):
            return c
    return None


class Pages:
    """The OCR blocks of the pages that quotations point at, read once per book."""

    def __init__(self):
        self.want = defaultdict(set)      # book_id -> {page_index}
        self.pages = {}                   # (book_id, page_index) -> (blocks, book_page_numbers)

    def need(self, book_id, idx):
        self.want[book_id].add(idx)

    def load(self):
        for bid, idxs in self.want.items():
            f = ocr_file(bid)
            if not f:
                continue
            with open(f, encoding="utf-8") as fh:
                for i, line in enumerate(fh):
                    if i in idxs:
                        d = json.loads(line)
                        blocks = [(flat(b.get("text") or ""), b.get("bbox_pts"))
                                  for b in d.get("blocks") or [] if (b.get("text") or "").strip()]
                        bp = [x for x in (d.get("book_page_numbers") or []) if x is not None]
                        self.pages[(bid, d.get("page_index", i))] = (blocks, bp)

    def locate(self, bid, idx, quote):
        """The box around the blocks a quotation runs through, or None."""
        pg = self.pages.get((bid, idx))
        if not pg:
            return None
        blocks = pg[0]
        q = flat(quote)
        if len(q) < 8:
            return None
        head, tail = q[:40], q[-40:]
        first = next((i for i, (t, _) in enumerate(blocks) if head in t), None)
        if first is None:          # a quotation that starts across a block break
            first = next((i for i, (t, _) in enumerate(blocks) if q[:20] in t or t[-20:] in q[:60] and len(t) > 20), None)
        if first is None:
            return None
        last = first
        if tail not in blocks[first][0]:
            for j in range(first + 1, min(first + 6, len(blocks))):
                if tail in blocks[j][0] or blocks[j][0][:30] in q:
                    last = j
                if tail in blocks[j][0]:
                    break
        boxes = [b for _, b in blocks[first:last + 1] if b]
        if not boxes:
            return None
        return [round(min(b[0] for b in boxes), 2), round(min(b[1] for b in boxes), 2),
                round(max(b[2] for b in boxes), 2), round(max(b[3] for b in boxes), 2)]

    def printed(self, bid, idx):
        pg = self.pages.get((bid, idx))
        return pg[1] if pg else []


UNIT_RE = re.compile(r"^\s*([ps])\s*0*(\d+)\s*$")


def parse_unit(u):
    m = UNIT_RE.match(str(u or ""))
    return (m.group(1), int(m.group(2))) if m else (None, None)


# ---------------------------------------------------------------- build
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--atlas", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=HERE / "data")
    a = ap.parse_args()
    path = a.atlas or default_atlas()
    print(f"atlas: {path}")
    A = load_atlas(path)
    meta = A["meta"]
    assert str(meta.get("format", "")).startswith("bmoral-concept-atlas/"), meta.get("format")

    src = {s["id"]: dict(s) for s in A["sources"]}
    # a clean transcription carries no date; the scan of the same work does
    for w in A.get("works") or []:
        yrs = [src[m].get("year") for m in w.get("members") or [] if m in src and src[m].get("year")]
        for m in w.get("members") or []:
            if m in src and not src[m].get("year") and yrs:
                src[m]["year"] = min(yrs)
    year_of = {sid: s.get("year") for sid, s in src.items()}
    pdfs = pdf_index()
    has_pdf = {sid: (sid in pdfs) for sid in src}
    concepts = A["concepts"]
    cby = {c["id"]: c for c in concepts}

    # reader pages and OCR boxes for every quotation a detail file will carry
    pages = Pages()

    def keep_evidence(att):
        return (att.get("evidence") or [])[:EV_PER_SOURCE]

    for c in concepts:
        for at in c.get("attestations") or []:
            for ev in keep_evidence(at):
                kind, n = parse_unit(ev.get("unit"))
                if kind == "p" and src.get(at["source_id"], {}).get("kind") == "scan":
                    pages.need(at["source_id"], n)
    for r in A["relations"]:
        for at in (r.get("attestations") or [])[:REL_ATT_MAX]:
            for ev in (at.get("evidence") or [])[:1]:
                kind, n = parse_unit(ev.get("unit"))
                if kind == "p":
                    pages.need(at["source_id"], n)
    for cl in A.get("claims") or []:
        for ev in (cl.get("evidence") or [])[:1]:
            kind, n = parse_unit(ev.get("unit"))
            if kind == "p":
                pages.need(cl["source_id"], n)
    pages.load()
    print(f"OCR pages read: {len(pages.pages)} across {len(pages.want)} books")

    located = Counter()

    def ev_row(sid, ev, author=None, year=None, group=None):
        """One quotation in the shape the reader and the evidence cards take."""
        s = src.get(sid, {})
        kind, n = parse_unit(ev.get("unit"))
        row = {
            "book_id": sid, "author": author or s.get("author") or "", "year": year or year_of.get(sid),
            "group": group or s.get("group") or "unattributed",
            "title": short_title(s.get("title") or ""), "unit": ev.get("unit"),
            "text": cap(ev.get("quote"), 600), "note": ev.get("note") or "",
            "has_pdf": bool(has_pdf.get(sid)) and kind == "p",
            "txt_url": f"/book/txt/{sid}",
        }
        if kind == "p":
            row["page"] = n + 1
            bp = pages.printed(sid, n)
            if bp:
                row["printed"] = f"{bp[0]}–{bp[-1]}" if len(bp) > 1 else str(bp[0])
            box = pages.locate(sid, n, ev.get("quote") or "")
            located[box is not None] += 1
            if box:
                row["bbox_pts"] = box
            if row["has_pdf"]:
                row["pdf_url"] = f"/book/pdf/{sid}"
        else:
            row["page"] = None
            row["section"] = n
        return row

    # -------- light graph
    maxraw = max((c.get("weight_raw") or 0) for c in concepts) or 1.0

    def importance(c):
        return round(math.log1p(max(0.0, c.get("weight_raw") or 0)) / math.log1p(maxraw), 4)

    rels = [r for r in A["relations"] if r["source"] in cby and r["target"] in cby and r["source"] != r["target"]]
    rmax = max((r.get("weight_raw") or 0) for r in rels) or 1.0
    deg = Counter()
    for r in rels:
        deg[r["source"]] += 1
        deg[r["target"]] += 1

    nodes = []
    for c in concepts:
        core = bool(c.get("definition"))
        cat = c.get("category") or []
        if core and cat and cat[0] != "Unclassified":
            top, sub = cat[0], (cat[1] if len(cat) > 1 else "")
        else:
            top, sub = SINGLE, (c.get("kind") or "").replace("_", " ")
        atts = c.get("attestations") or []
        definition = c.get("definition") or ""
        def_from = None
        if not definition and atts:
            at = max(atts, key=lambda x: x.get("salience") or 0)
            definition = at.get("definition") or ""
            def_from = f"{at.get('author') or ''}{', ' + str(at.get('year')) if at.get('year') else ''}"
        label_l = (c.get("label") or "").lower()
        aliases = [x for x in (c.get("aliases") or []) if x and x.lower() != label_l][:10]
        n = {
            "id": c["id"], "label": c.get("label") or c["id"], "kind": c.get("kind"),
            "category": [top, sub] if sub else [top], "top": top, "sub": sub,
            "importance": importance(c), "books": c.get("n_works") or 0,
            "sources": c.get("n_sources") or 0,
            "evidence": sum(len(at.get("evidence") or []) for at in atts),
            "aliases": aliases, "definition": cap(definition, 420 if core else 300),
            "groups": [g for g in GROUP_ORDER if (c.get("groups") or {}).get(g)],
            "years": c.get("years") or [], "core": core,
            "key_authors": (c.get("key_authors") or [])[:5],
            "degree": deg.get(c["id"], 0),
        }
        if def_from:
            n["def_from"] = def_from
        nodes.append(n)
    edges = []
    for r in rels:
        edges.append({
            "s": r["source"], "t": r["target"], "r": r["type"],
            "w": round(math.log1p(max(0.0, r.get("weight_raw") or 0)) / math.log1p(rmax), 4),
            "c": None if r.get("consensus") is None else round(r["consensus"], 2),
            "n": r.get("n_works") or 0,
        })

    top_counts = Counter(n["top"] for n in nodes)
    colors, extra = {}, iter(FALLBACK)
    for t in top_counts:
        colors[t] = PALETTE.get(t) or next(extra, "#79706E")
    order = sorted((t for t in top_counts if t != SINGLE), key=lambda t: -top_counts[t])
    if SINGLE in top_counts:
        order.append(SINGLE)
    categories = [{"name": t, "count": top_counts[t], "color": colors[t]} for t in order]
    imps = sorted((n["importance"] for n in nodes if n["core"]), reverse=True)
    default_min = imps[min(DEFAULT_VISIBLE, len(imps)) - 1] if imps else 0.0

    # -------- queries: the v1 questions, answered from the new map
    queries = build_queries(A, cby, ev_row)

    tree = {d: {s: ids for s, ids in subs.items()} for d, subs in (A.get("taxonomy") or {}).items()
            if d != "Unclassified"}
    graph = {
        "meta": {
            "title": "Concept Atlas — British Moral Philosophy",
            "format": "atlas-graph/2",
            "atlas_format": meta.get("format"),
            "generated": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
            "built": meta.get("built"), "round": meta.get("round"), "converged": meta.get("converged"),
            "source": str(path),
            "nodes": len(nodes), "edges": len(edges), "queries": len(queries),
            "core": sum(n["core"] for n in nodes),
            "sources": len(A["sources"]), "works": len(A.get("works") or []),
            "claims": len(A.get("claims") or []),
            "default_min_importance": default_min,
            "default_off": [SINGLE],
            "detail_dir": "data/atlas/c/",
        },
        "categories": categories, "colors": colors, "nodes": nodes, "edges": edges,
        "queries": queries, "tree": tree,
        "relation_types": sorted(Counter(e["r"] for e in edges).items(), key=lambda kv: -kv[1]),
    }

    # -------- detail files
    claims_by = defaultdict(list)
    for cl in A.get("claims") or []:
        for cid in cl.get("concepts") or []:
            claims_by[cid].append(cl)
    comments_by = defaultdict(list)
    for cm in A.get("comments") or []:
        t = str(cm.get("target") or "")
        if t.startswith("concept:"):
            comments_by[t[8:]].append(cm)
    rel_by = defaultdict(list)
    for r in rels:
        rel_by[r["source"]].append(r)
        rel_by[r["target"]].append(r)

    cdir = a.out / "atlas" / "c"
    cdir.mkdir(parents=True, exist_ok=True)
    for old in cdir.glob("*.json"):
        old.unlink()
    for c in concepts:
        atts = sorted(c.get("attestations") or [], key=lambda x: (-(x.get("salience") or 0), x.get("year") or 0))
        att_out, ev_flat = [], []
        for at in atts:
            evs = [ev_row(at["source_id"], ev, at.get("author"), at.get("year"), at.get("group"))
                   for ev in keep_evidence(at)]
            for e in evs:
                e["position"] = at.get("position")
            ev_flat.extend(evs)
            s = src.get(at["source_id"], {})
            att_out.append({
                "source_id": at["source_id"], "work": at.get("work"), "author": at.get("author"),
                "group": at.get("group"), "year": at.get("year") or year_of.get(at["source_id"]),
                "title": short_title(s.get("title") or ""),
                "salience": at.get("salience"), "position": at.get("position"),
                "n_units": at.get("n_units") or len(at.get("units") or []),
                "definition": at.get("definition") or "", "senses": at.get("senses") or [],
                "evidence": evs,
            })
        rel_out = []
        for r in sorted(rel_by[c["id"]], key=lambda r: -(r.get("weight_raw") or 0)):
            other = r["target"] if r["source"] == c["id"] else r["source"]
            ra = []
            for at in (r.get("attestations") or [])[:REL_ATT_MAX]:
                ev = (at.get("evidence") or [])[:1]
                ra.append({
                    "author": at.get("author"), "year": at.get("year") or year_of.get(at.get("source_id")),
                    "group": at.get("group"), "source_id": at.get("source_id"), "asserted_by": at.get("asserted_by"),
                    "position": at.get("position"), "explanation": at.get("explanation") or "",
                    "qualification": at.get("qualification") or "",
                    "evidence": [ev_row(at["source_id"], e, at.get("author"), at.get("year"), at.get("group")) for e in ev],
                })
            rel_out.append({
                "id": r["id"], "source": r["source"], "target": r["target"], "type": r["type"],
                "other": other, "dir": "out" if r["source"] == c["id"] else "in",
                "symmetric": bool(r.get("symmetric")),
                "w": round(math.log1p(max(0.0, r.get("weight_raw") or 0)) / math.log1p(rmax), 4),
                "consensus": r.get("consensus"), "n_works": r.get("n_works"),
                "endorsed_by": r.get("endorsed_by") or [], "rejected_by": r.get("rejected_by") or [],
                "reported_views": r.get("reported_views") or [], "attestations": ra,
            })
        cls = sorted(claims_by[c["id"]], key=lambda x: -(x.get("importance") or 0))[:24]
        cl_out = [{
            "id": x["id"], "text": x.get("text"), "argument": x.get("argument") or "",
            "author": x.get("author"), "year": x.get("year") or year_of.get(x.get("source_id")), "group": x.get("group"),
            "source_id": x.get("source_id"), "asserted_by": x.get("asserted_by"),
            "author_position": x.get("author_position"), "importance": x.get("importance"),
            "evidence": [ev_row(x["source_id"], e, x.get("author"), x.get("year"), x.get("group"))
                         for e in (x.get("evidence") or [])[:1]],
        } for x in cls]
        cm_out = [{k: cm.get(k) for k in ("kind", "comment", "author", "year", "unit", "quote", "source_id")}
                  for cm in comments_by[c["id"]][:30]]
        d = {
            "id": c["id"], "label": c.get("label"), "kind": c.get("kind"), "category": c.get("category"),
            "definition": c.get("definition") or "", "senses": c.get("senses") or [], "debate": c.get("debate") or "",
            "parents": c.get("parents") or [], "key_authors": c.get("key_authors") or [],
            "aliases": c.get("aliases") or [], "n_sources": c.get("n_sources"), "n_works": c.get("n_works"),
            "authors": c.get("authors") or [], "groups": c.get("groups") or {}, "years": c.get("years") or [],
            "positions": c.get("positions") or {}, "n_comments": c.get("n_comments") or 0,
            "attestations": att_out, "evidence": ev_flat, "relations": rel_out,
            "claims": cl_out, "n_claims": len(claims_by[c["id"]]), "comments": cm_out,
        }
        (cdir / f"{safe_name(c['id'])}.json").write_text(
            json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # what the servers need without opening 4,800 detail files: the sources
    # attesting each concept (the search server joins passages to concepts
    # through them) and every name a concept goes by (the chat resolves
    # "wedding" to marriage through them)
    index = {
        "concepts": {c["id"]: sorted({at["source_id"] for at in c.get("attestations") or []})
                     for c in concepts},
        "aliases": {c["id"]: [x for x in (c.get("aliases") or []) if x] for c in concepts if c.get("aliases")},
    }
    (a.out / "atlas" / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # written last: the servers reload when this file changes
    out = a.out / "atlas-graph.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(graph, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out)
    size = out.stat().st_size
    print(f"OK concepts={len(nodes)} (core {graph['meta']['core']}) relations={len(edges)} "
          f"queries={len(queries)} -> {out} ({size / 1024:.0f} KB); {len(concepts)} detail files in {cdir}")
    print(f"quotations placed on their OCR page: {located[True]} of {located[True] + located[False]}")
    print(f"drawn at first: concepts with importance >= {default_min} "
          f"({sum(n['importance'] >= default_min and n['top'] != SINGLE for n in nodes)})")

    # integrity
    ids = {n["id"] for n in nodes}
    assert len(ids) == len(nodes), "duplicate node ids"
    assert all(e["s"] in ids and e["t"] in ids for e in edges), "dangling edges"
    for q in queries:
        assert set(q["perspectives"]) == set(["all"] + GROUP_ORDER), q["id"]
        assert all(c["id"] in ids for c in q["concepts"]), q["id"]
    print("integrity: PASS")


def build_queries(A, cby, ev_row):
    """The v1 atlas's curated questions, answered from the new map.

    Each question keeps its text; its concepts are found again in the new map (by id,
    by label, by any surface form) with the v1 relevance, the concept the question
    names leads, and the perspectives are counted from the new attestations, by the
    group of the writer, so a question can still be read through the women's and the
    men's books separately."""
    if not V1_QUERIES.exists():
        return []
    qmap = json.loads(V1_QUERIES.read_text(encoding="utf-8"))
    v1_label = {}
    if V1_GRAPH.exists():
        for line in open(V1_GRAPH, encoding="utf-8"):
            r = json.loads(line)
            if r.get("type") == "node":
                v1_label[r["id"]] = r.get("label") or r["id"]
    by_form = defaultdict(set)
    for c in cby.values():
        for f in [c.get("label") or ""] + (c.get("aliases") or []):
            if f:
                by_form[f.lower().strip()].add(c["id"])

    def find(cid, label=None):
        if cid in cby:
            return cid
        cands = by_form.get((label or cid.replace("_", " ")).lower(), set())
        return max(cands, key=lambda x: cby[x].get("weight_raw") or 0) if cands else None

    out = []
    for qid, q in qmap.items():
        text = q.get("query_text", qid)
        rel = {}
        lead = find(text.lower().replace("-", "_").replace(" ", "_"), text)
        if lead:
            rel[lead] = 1.0
        for c in q.get("concepts", []):
            nid = find(c["concept_id"], v1_label.get(c["concept_id"]))
            if nid:
                rel[nid] = max(rel.get(nid, 0), round(float(c.get("relevance", 0)), 3))
        concepts = [{"id": k, "rel": v} for k, v in sorted(rel.items(), key=lambda kv: -kv[1])]
        rows = []           # (rel, concept id, attestation, evidence)
        for k, v in rel.items():
            for at in cby[k].get("attestations") or []:
                for ev in (at.get("evidence") or [])[:EV_PER_SOURCE]:
                    rows.append((v, k, at, ev))
        perspectives, samples = {}, {}
        for g in ["all"] + GROUP_ORDER:
            sub = [x for x in rows if g == "all" or (x[2].get("group") or "unattributed") == g]
            per = defaultdict(list)
            for x in sub:
                per[x[1]].append(x)
            grows = [{"id": k, "rel": rel[k], "n": len(xs), "books": len({x[2].get("work") for x in xs})}
                     for k, xs in per.items()]
            grows.sort(key=lambda x: (-x["n"], -x["rel"]))
            perspectives[g] = {"rows": len(sub), "books": len({x[2].get("work") for x in sub}), "concepts": grows}
            samples[g] = sample(sub, g, cby, ev_row)
        out.append({"id": qid, "text": text, "concepts": concepts,
                    "perspectives": perspectives, "samples": samples})
    out.sort(key=lambda q: q["id"])
    return out


def sample(sub, g, cby, ev_row):
    if g == "all":
        res = []
        for gg in GROUP_ORDER:
            res.extend(sample([x for x in sub if (x[2].get("group") or "unattributed") == gg], gg, cby, ev_row)[:2])
        return res
    picked, seen = [], set()
    for v, k, at, ev in sorted(sub, key=lambda x: (-x[0], -(x[2].get("salience") or 0), -len(x[3].get("quote") or ""))):
        if at.get("work") in seen:
            continue
        seen.add(at.get("work"))
        r = ev_row(at["source_id"], ev, at.get("author"), at.get("year"), at.get("group"))
        r.update({"concept_id": k, "concept": cby[k].get("label") or k, "rel": v})
        picked.append(r)
        if len(picked) >= 3:
            break
    return picked


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""The rebuilt concept map, as the site's servers read it.

`concept_maps/graph-ui/prepare_atlas.py` turns the atlas (one JSON file, format
bmoral-concept-atlas/2) into what the browser loads:

  data/atlas-graph.json       every concept and relation, compact
  data/atlas/c/<id>.json      one concept in full: attestations, quotations
                              placed on their page, relations with who holds
                              them, claims, readers' notes
  data/atlas/index.json       concept -> the sources attesting it

The chat's concept tools and the search server read the same files through
this module, so the map a reader browses and the map the chat cites are one
map. Everything reloads when atlas-graph.json changes on disk, so a rebuild
reaches running services without a restart.

Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("BMORAL_ATLAS_DATA", REPO / "concept_maps" / "graph-ui" / "data"))
GRAPH = DATA / "atlas-graph.json"
DETAIL = DATA / "atlas" / "c"
INDEX = DATA / "atlas" / "index.json"

_lock = threading.Lock()
_state: dict = {}
_detail: "OrderedDict[str, dict]" = OrderedDict()
DETAIL_CACHE = 64

STOP = set("""a an and are as at be by for from has have how in into is it its of on or that the
their them they this to was were what when which who whom why with without do does did not
no nor than then there these those so such can could should would may might must one ones
about between against our your his her he she we you i""".split())


def safe_name(cid: str) -> str:
    """The detail file's name for a concept id (prepare_atlas.safe_name)."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", cid)


def available() -> bool:
    return GRAPH.exists()


def _tokens(s: str) -> list[str]:
    return [t for t in re.findall(r"[a-z][a-z']+", (s or "").lower()) if t not in STOP]


def _stem(t: str) -> str:
    for suf in ("ousness", "iveness", "fulness", "ness", "ities", "ity", "ings", "ing", "ions",
                "ion", "ments", "ment", "ies", "es", "s"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[: -len(suf)]
    return t


def _load() -> dict:
    g = json.loads(GRAPH.read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in g["nodes"]}
    out, inn = defaultdict(list), defaultdict(list)
    for e in g["edges"]:
        out[e["s"]].append(e)
        inn[e["t"]].append(e)
    names = {}
    for n in g["nodes"]:
        for nm in [n["id"], n["id"].replace("_", " "), n.get("label") or ""] + list(n.get("aliases") or []):
            k = " ".join(_tokens(nm)) or (nm or "").lower().strip()
            if k and (k not in names or nodes[names[k]]["importance"] < n["importance"]):
                names[k] = n["id"]
    # word -> concepts, for lexical lookup when the embedding service is down
    words = defaultdict(dict)
    for n in g["nodes"]:
        fields = ((n.get("label") or "", 3.0), (" ".join(n.get("aliases") or []), 2.0),
                  (n["id"].replace("_", " "), 2.0), (n.get("definition") or "", 0.6))
        for text, w in fields:
            for t in set(_stem(t) for t in _tokens(text)):
                words[t][n["id"]] = max(words[t].get(n["id"], 0.0), w)
    books, all_aliases = {}, {}
    if INDEX.exists():
        ix = json.loads(INDEX.read_text(encoding="utf-8"))
        books, all_aliases = ix.get("concepts", {}), ix.get("aliases", {})
    for cid, al in all_aliases.items():
        if cid not in nodes:
            continue
        for nm in al:
            k = " ".join(_tokens(nm)) or nm.lower().strip()
            if k and (k not in names or nodes[names[k]]["importance"] < nodes[cid]["importance"]):
                names[k] = cid
        for t in set(_stem(t) for t in _tokens(" ".join(al))):
            words[t][cid] = max(words[t].get(cid, 0.0), 2.0)
    by_book = defaultdict(list)
    for cid, bs in books.items():
        for b in bs:
            by_book[b].append(cid)
    return {"mtime": GRAPH.stat().st_mtime, "meta": g.get("meta", {}), "nodes": nodes,
            "edges": g["edges"], "out": out, "inn": inn, "names": names, "words": words,
            "books": books, "by_book": dict(by_book), "aliases": all_aliases,
            "relation_types": g.get("relation_types")}


def graph() -> dict:
    """The whole map; reloaded when the file on disk changes."""
    if not GRAPH.exists():
        raise FileNotFoundError(f"{GRAPH} is missing: run prepare_atlas.py")
    m = GRAPH.stat().st_mtime
    if _state.get("mtime") != m:
        with _lock:
            if _state.get("mtime") != m:
                g = _load()
                _state.clear()
                _state.update(g)
                _detail.clear()
    return _state


def detail(cid: str) -> dict | None:
    """One concept's full record, or None."""
    g = graph()
    if cid not in g["nodes"]:
        return None
    if cid in _detail:
        _detail.move_to_end(cid)
        return _detail[cid]
    p = DETAIL / f"{safe_name(cid)}.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    with _lock:
        _detail[cid] = d
        while len(_detail) > DETAIL_CACHE:
            _detail.popitem(last=False)
    return d


def resolve(name: str) -> str | None:
    """A concept id for an id, label or alias, written any which way."""
    g = graph()
    if not name:
        return None
    if name in g["nodes"]:
        return name
    k = " ".join(_tokens(name)) or name.lower().strip()
    if k in g["names"]:
        return g["names"][k]
    k2 = re.sub(r"[\s-]+", "_", name.strip().lower())
    if k2 in g["nodes"]:
        return k2
    hits = lexical(name, 1)
    return hits[0][0] if hits and hits[0][1] >= 0.5 else None


def lexical(query: str, top_k: int = 10, core_only: bool = False) -> list[tuple[str, float]]:
    """Concepts ranked by word overlap with label, aliases and definition.

    The fallback when the embedding service is not running: weaker than the
    semantic search ("what makes an action right?" finds nothing), but a named
    idea ("felicity", "the moral sense") still lands.
    """
    g = graph()
    q = [_stem(t) for t in _tokens(query)]
    if not q:
        return []
    score = defaultdict(float)
    for t in q:
        for cid, w in g["words"].get(t, {}).items():
            score[cid] += w
    out = []
    for cid, s in score.items():
        n = g["nodes"][cid]
        if core_only and not n.get("core"):
            continue
        # cover the query, then prefer the concepts the corpus discusses most
        out.append((cid, s / (3.0 * len(q)) * (0.75 + 0.25 * (n.get("importance") or 0))))
    out.sort(key=lambda x: -x[1])
    return [(c, round(s, 4)) for c, s in out[:top_k]]


def neighbours(cid: str) -> list[dict]:
    """A concept's relations, strongest first, each read from this concept's side."""
    g = graph()
    rows = []
    for e in g["out"].get(cid, []):
        rows.append({"other": e["t"], "type": e["r"], "dir": "out", "w": e["w"], "consensus": e.get("c"),
                     "n_works": e.get("n")})
    for e in g["inn"].get(cid, []):
        rows.append({"other": e["s"], "type": e["r"], "dir": "in", "w": e["w"], "consensus": e.get("c"),
                     "n_works": e.get("n")})
    rows.sort(key=lambda r: -r["w"])
    return rows


INVERSE = {   # the same wording as the concept panel (atlas-detail.js ATLAS_INVERSE)
    "causes": "caused by", "requires": "required by", "enables": "enabled by", "grounds": "grounded in",
    "motivates": "motivated by", "regulates": "regulated by", "perfects": "perfected by",
    "corrupts": "corrupted by", "prevents": "prevented by", "is_a": "has as a kind",
    "part_of": "has as a part", "defined_as": "defines", "reduces_to": "what reduces to it",
    "derived_from": "source of", "exemplifies": "exemplified by", "expresses": "expressed by",
    "aims_at": "aimed at by",
}


def phrase(rel_type: str, direction: str) -> str:
    """How a relation reads from one end: 'causes' / 'caused by'."""
    if direction == "in" and rel_type in INVERSE:
        return INVERSE[rel_type]
    return rel_type.replace("_", " ")


def books_of(cid: str) -> list[str]:
    return list(graph()["books"].get(cid, []))


def concepts_of_book(book_id: str) -> list[str]:
    return list(graph()["by_book"].get(book_id, []))


def importance(cid: str) -> float:
    n = graph()["nodes"].get(cid)
    return float(n.get("importance") or 0) if n else 0.0


def strength(w: float) -> float:
    """Relation weight on the old 0..1 'strength' scale the tools report."""
    return round(max(0.0, min(1.0, float(w or 0))), 3)


if __name__ == "__main__":
    import sys
    g = graph()
    print(f"{len(g['nodes'])} concepts, {len(g['edges'])} relations, {len(g['books'])} with sources; "
          f"round {g['meta'].get('round')}")
    for q in sys.argv[1:]:
        print(q, "->", resolve(q), lexical(q, 5))

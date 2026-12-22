#!/usr/bin/env python3
"""Jasper semantic search server v2 — retrieval-optimized index.

Improvements over v1 (each measured by tools/eval_retrieval.py):
  * v2 index (models/jasper_index_v2/): noise-filtered (chrome zones,
    publisher furniture, bare folios dropped), tiny-fragment-merged,
    title-prefixed passages ("[An Essay on the Origin of Evil] …") so
    book-level queries match directly.
  * query-side: strip question chrome before embedding (matches the
    passage style; "What is X?" embeds closer to "[Title] X" passages).
  * hybrid rerank unchanged: 0.6·cosine + 0.4·archaic lexical.

Endpoints (same contract as v1):
  POST /semantic   {"query", "top_k"}       -> scored passages
  POST /bm25       {"query", "top_k"}       -> BM25 ranking
  POST /concepts   {"query", "top_k", "mode"} -> semantic concept-map search
  POST /semantic_graph {"query", n_docs, min_sim} -> embedding-induced passage network
  POST /compare    {"items": [...]} -> side-by-side of 2-4 concepts or ideas
  POST /query_graph {"query", n_concepts, n_docs} -> concept+book network
  GET  /healthz

Run:
  python tools/jasper_search_server_v2.py [--port 8790] [--device cuda]
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
MODEL_PATH = REPO / "models" / "Jasper-Token-Compression-600M"
IDX_DIR = REPO / "models" / "jasper_index_v2"

ARCH = {
    "virtue": ["vertue", "virtuous", "vertuous"],
    "virtuous": ["vertuous"],
    "heaven": ["heauen"],
    "heavens": ["heauens"],
    "evil": ["euil"],
    "use": ["vse"],
    "used": ["vsed"],
    "us": ["vs"],
    "upon": ["vpon"],
    "give": ["giue"],
    "given": ["giuen"],
    "over": ["ouer"],
    "self": ["felf"],
    "love": ["loue"],
    "loved": ["loued"],
    "serve": ["ferue", "serue"],
    "service": ["feruice", "seruice"],
    "saviour": ["sauyour"],
}

_state = {}


# ---------------------------------------------------------------- index
def load_index():
    emb = np.load(IDX_DIR / "embeddings.npy").astype(np.float32)
    meta = [json.loads(l) for l in open(IDX_DIR / "meta.jsonl", encoding="utf-8")]
    assert len(meta) == emb.shape[0], f"meta {len(meta)} != emb {emb.shape[0]}"
    for m in meta:
        # v2 meta carries `raw_text` (original chunk) + `prefix` (title/zone
        # used at embed time). Display/search uses raw_text.
        if "raw_text" not in m:
            m["raw_text"] = m.get("text") or m.get("prefix") or ""
        m["text"] = m["raw_text"]
        m["text_l"] = m["text"].lower()
    cemb = None
    cids = []
    cpath = REPO / "models" / "jasper_index" / "concepts.npy"
    if cpath.exists():
        cemb = np.load(cpath).astype(np.float32)
        cids = json.loads(
            (REPO / "models" / "jasper_index" / "concepts_meta.json").read_text()
        )
    return emb, meta, cemb, cids


def load_model(device: str):
    import torch
    from sentence_transformers import SentenceTransformer

    dtype = torch.bfloat16 if device == "cuda" else torch.float32
    return SentenceTransformer(
        str(MODEL_PATH),
        model_kwargs={
            "torch_dtype": dtype,
            "attn_implementation": "sdpa",
            "trust_remote_code": True,
        },
        trust_remote_code=True,
        device=device,
    )


def work_key(book_id: str) -> str:
    """Normalize a book_id to the WORK level (editions/parts collapse).

    'Watts Philosophical Essays 1733 (part 2)', 'WATTS_1733_...-essays' and
    'Watts ... 1742 3rd ed (part 1)' all map to 'watts philosophical essays'
    so the per-work cap (3) limits cross-edition crowding in results.
    """
    b = re.sub(r"[\(\)]", " ", (book_id or "").lower())
    b = re.sub(r"[_\-]+", " ", b)
    b = re.sub(
        r"\b(3rd|2nd|1st|4th|new|ed(ition)?s?|part\s*\d*|vol\.?\s*\d*|copy of)\b",
        " ",
        b,
    )
    # ALL 4-digit years (ranges like 1731 1732 leave both, fine for identity)
    b = re.sub(r"\b(1[4-9]\d\d|20\d\d)\b", " ", b)
    b = re.sub(r"\s+", " ", b).strip()
    return b[:45]


def variants_for(word: str):
    vs = {word}
    if "s" in word:
        vs.add(word.replace("s", "f"))
    if "f" in word:
        vs.add(word.replace("f", "s"))
    if word in ARCH:
        vs.update(ARCH[word])
    return vs


# Function words carry no retrieval signal but used to saturate the lexical
# score to 1.00 for every candidate ("self-love AND benevolence" scored the
# same as "self-love benevolence"), so the hybrid blend lost all lexical
# discrimination. They are dropped from the lexical/graph term lists.
LEX_STOP = frozenset(
    """the a an and or but nor for yet so of in on at to from by with about as
    into over after before between under above is are was were be been being am
    do does did have has had having will would shall should may might must can
    could that this these those there their it its his her him she he they them
    we you your our not no all any some such which who whom whose what when
    where why how than then thus also more most much many very upon whether if
    either neither both each other others another same own one two say said
    let make made take taken come came go went thing things way ways""".split()
) - frozenset(
    # words that are function words in general English but load-bearing terms
    # here: "the will", "the good", "right"/"end" as moral vocabulary
    "will good right end".split()
)


def query_terms(q: str, *, keep_stop: bool = False):
    """Content words of a query, longest-first (>=3 chars, stopwords dropped)."""
    ws = [w for w in re.split(r"\W+", (q or "").lower()) if len(w) > 2]
    if not keep_stop:
        content = [w for w in ws if w not in LEX_STOP]
        if content:
            ws = content
    seen, out = set(), []
    for w in ws:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def lexical_overlap(query_terms_, text_l, idf=None):
    """IDF-weighted coverage + phrase-proximity bonus, in [0, 1].

    Coverage alone saturated at 1.0 whenever every query word appeared
    anywhere in a 400-char chunk. Weighting each term by its rarity and
    adding a bonus when the matches sit close together separates a passage
    that merely mentions the words from one that is actually about them.
    """
    if not query_terms_ or not text_l:
        return 0.0
    tot_w, hit_w, positions = 0.0, 0.0, []
    for vs in query_terms_:
        head = next(iter(vs)) if not isinstance(vs, (list, tuple)) else vs[0]
        w = (idf or {}).get(head, 1.0)
        tot_w += w
        best = -1
        for v in vs:
            i = text_l.find(v)
            if i >= 0 and (best < 0 or i < best):
                best = i
        if best >= 0:
            hit_w += w
            positions.append(best)
    if tot_w <= 0:
        return 0.0
    cover = hit_w / tot_w
    prox = 0.0
    if len(positions) > 1:
        span = max(positions) - min(positions)
        # all terms inside ~140 chars (a sentence or two) -> full bonus
        prox = max(0.0, 1.0 - span / 400.0)
    return min(1.0, 0.82 * cover + 0.18 * prox * cover)


QUESTION_CHROME = re.compile(
    r"^(the user seeks (information|passages) (on|about|which)[^.]*\.|"
    r"documents should (focus|include|analyse)[^.]*\.|"
    r"relevant (documents|passages|texts) should[^.]*\.|"
    r"what is|what are|who is|which|how does|why does|"
    r"please (find|show|search)[\s,]*)",
    re.I,
)


def clean_query(q: str) -> str:
    """Strip research-query chrome so the embedding matches passage style."""
    q = QUESTION_CHROME.sub("", q.strip())
    return re.sub(r"\s+", " ", q).strip() or q


# ------------------------------------------------------- query embedding cache
# On CPU a Jasper encode costs ~10s. One user query hits the model up to three
# times (passages, then a mode switch, then the query graph), so the same
# vector was recomputed for a 30s round trip. Caching by cleaned query makes
# every repeat instant and is what makes CPU mode usable at all.
_QCACHE: "OrderedDict[str, np.ndarray]" = None  # set in main()
_QCACHE_MAX = 256
_QSTATS = {"hits": 0, "misses": 0}


def embed_query(q: str) -> np.ndarray:
    global _QCACHE
    if _QCACHE is None:
        from collections import OrderedDict

        _QCACHE = OrderedDict()
    key = clean_query(q)
    hit = _QCACHE.get(key)
    if hit is not None:
        _QCACHE.move_to_end(key)
        _QSTATS["hits"] += 1
        return hit
    _QSTATS["misses"] += 1
    vec = (
        _state["model"]
        .encode(
            [key],
            prompt_name="query",
            normalize_embeddings=True,
            compression_ratio=0.3333,
            convert_to_numpy=True,
        )[0]
        .astype(np.float32)
    )
    _QCACHE[key] = vec
    while len(_QCACHE) > _QCACHE_MAX:
        _QCACHE.popitem(last=False)
    return vec


def clear_query_cache():
    """Vectors are device-independent (numpy), but a device switch may change
    dtype/precision, so drop the cache to keep scores self-consistent."""
    if _QCACHE is not None:
        _QCACHE.clear()


# ------------------------------------------------------------------- citations
_ROMAN = re.compile(r"^(?:[ivxlcdm]+)$", re.I)
_STOPCAP = {"and", "of", "the", "or", "on", "in", "to", "a", "an", "with", "de"}


def _titlecase(s: str) -> str:
    out = []
    for i, w in enumerate(s.split()):
        lw = w.lower()
        if len(w) > 1 and w.isupper() and _ROMAN.match(w):
            out.append(w.upper())  # genuine roman numeral (vol. III)
        elif i and lw in _STOPCAP:
            out.append(lw)
        elif w.isupper():
            out.append(lw[:1].upper() + lw[1:])  # CLARKE -> Clarke
        else:
            out.append(w[:1].upper() + w[1:] if w else w)
    return " ".join(out)


def parse_book_id(book_id: str) -> dict:
    """Turn a raw book_id into display fields.

    Two shapes exist in the corpus:
      OCR  'CLARKE_1706_1708_A-Discourse-concerning-the-...'  (AUTHOR_YEAR_REPRINT_Title)
      TXT  'Turnbull The Principles of Moral and Christian Philosophy vol. 1'

    Returns {author, year, title, volume, cite} — 'cite' is the one-line
    human form the UI shows instead of the raw id.
    """
    raw = (book_id or "").strip()
    if not raw:
        return {"author": "", "year": None, "title": "", "volume": "", "cite": ""}
    author = year = None
    volume = ""
    parts = raw.split("_")
    # OCR shape: first segment is an ALL-CAPS author token, second a 4-digit year
    _AUTHOR_SEG = r"[A-Z][A-Za-z\-]*(-and-[A-Z][A-Za-z\-]*)?"
    if len(parts) >= 2 and re.fullmatch(_AUTHOR_SEG, parts[0]) and (
        parts[0].isupper() or re.fullmatch(r"\d{4}(-\d{4})?", parts[1])
    ):
        author = parts[0].replace("-and-", " & ").replace("-", " ")
        author = " & ".join(_titlecase(a) for a in author.split(" & "))
        if author.lower() == "anon":
            author = "Anonymous"
        rest = parts[1:]
        if re.fullmatch(r"\d{4}(-\d{4})?", rest[0]):
            year = rest[0].split("-")[0]
            rest = rest[1:]
        # optional reprint/edition year ('0' means none)
        if rest and re.fullmatch(r"\d{1,4}", rest[0]):
            rest = rest[1:]
        # trailing volume marker '_0' / '_2'
        while rest and re.fullmatch(r"\d{1,2}", rest[-1]):
            v = rest.pop()
            if v != "0":
                volume = f"vol. {v}"
        title = _titlecase(" ".join(rest).replace("-", " ").replace("_", " "))
    else:
        # TXT shape: 'Author Rest of the title...'
        m = re.match(r"([A-Z][a-zA-Z'\-]+)\s+(.*)", raw)
        if m:
            author, title = m.group(1), m.group(2)
        else:
            title = raw
        title = title.replace("_", " ")
        ym = re.search(r"\b(1[4-9]\d\d|20\d\d)\b", title)
        if ym:
            year = ym.group(1)
        vm = re.search(r"\b(vol\.?\s*\d+|part\s*\d+)\b", title, re.I)
        if vm:
            volume = vm.group(1)
            title = (title[: vm.start()] + title[vm.end() :]).strip(" ,")
        if year:
            title = title.replace(year, " ")  # year moves to the (1733) suffix
    title = re.sub(r"\(\s*\)|\[\s*\]", " ", title or "")  # empties left by extraction
    title = re.sub(r"\s+", " ", title).strip(" ,.-")
    if not title and author:  # e.g. 'Whartonia vol. 2' -> the name IS the work
        title, author = author, ""
    cite = title
    if author:
        cite = f"{author}, {title}" if title else author
    if volume:
        cite += f", {volume}"
    if year:
        cite += f" ({year})"
    return {
        "author": author or "",
        "year": year,
        "title": title,
        "volume": volume,
        "cite": cite,
    }


_CITE_CACHE = {}


def cite_for(book_id: str) -> dict:
    c = _CITE_CACHE.get(book_id)
    if c is None:
        c = parse_book_id(book_id)
        _CITE_CACHE[book_id] = c
    return c


# --------------------------------------------------------------------- snippets
_OCR_NOISE = [
    (re.compile(r"\$[^$]{0,60}\$"), " "),          # $ \parallel^{4 2}$ math fragments
    (re.compile(r"\\[a-zA-Z]+\s*"), " "),          # stray \circ, \parallel
    (re.compile(r"\{|\}|\^"), " "),
    (re.compile(r"_([A-Za-z][^_]{0,40})_"), r"\1"),  # _emphasis_ markers
    (re.compile(r"\s+([,.;:!?])"), r"\1"),
    (re.compile(r"[ \t]{2,}"), " "),
]


def clean_display(t: str) -> str:
    """Strip OCR/markup artifacts that are meaningless to a reader."""
    for rx, rep in _OCR_NOISE:
        t = rx.sub(rep, t)
    return t.strip()


def make_snippet(text: str, words, width: int = 340) -> str:
    """A readable window around the densest cluster of query terms.

    The old version cut a fixed [-100, +200] slice around the *first* match,
    which routinely began and ended mid-word ('...at the grea'). This centres
    on the best-covered region and snaps both edges to word boundaries.
    """
    t = clean_display(re.sub(r"[ \t]*\n[ \t]*", " ", text or ""))
    if not t:
        return ""
    tl = t.lower()
    hits = []
    for w in words or []:
        start = 0
        while len(hits) < 200:
            i = tl.find(w, start)
            if i < 0:
                break
            hits.append(i)
            start = i + max(1, len(w))
    if not hits:
        cut = t[:width]
        return (cut.rsplit(" ", 1)[0] if len(t) > width else cut).rstrip(" ,;") + (
            "…" if len(t) > width else ""
        )
    hits.sort()
    # window with the most distinct hits inside `width`
    best_i, best_n = hits[0], 0
    for i, h in enumerate(hits):
        n = sum(1 for x in hits[i:] if x - h <= width)
        if n > best_n:
            best_n, best_i = n, h
    lo = max(0, best_i - width // 3)
    hi = min(len(t), lo + width)
    if lo > 0:
        sp = t.find(" ", lo)
        lo = sp + 1 if 0 <= sp < lo + 30 else lo
    if hi < len(t):
        sp = t.rfind(" ", lo, hi)
        hi = sp if sp > lo + 40 else hi
    out = t[lo:hi].strip()
    return ("…" if lo > 0 else "") + out + ("…" if hi < len(t) else "")


# ----------------------------------------------------------------------- facets
def build_facets(results):
    """Author / period / source counts for the result-list facet rail."""
    authors, periods, works = {}, {}, {}
    for r in results:
        c = r.get("_cite") or cite_for(r.get("book_id", ""))
        a = c["author"] or "unattributed"
        authors[a] = authors.get(a, 0) + 1
        wk = c["title"][:60] or r.get("book_id", "")
        works[wk] = works.get(wk, 0) + 1
        y = c["year"]
        if y:
            d = f"{int(y) // 10 * 10}s"
            periods[d] = periods.get(d, 0) + 1
    top = lambda d, n: [  # noqa: E731
        {"value": k, "count": v} for k, v in sorted(d.items(), key=lambda x: (-x[1], x[0]))[:n]
    ]
    return {
        "authors": top(authors, 24),
        "periods": sorted(
            ({"value": k, "count": v} for k, v in periods.items()),
            key=lambda x: x["value"],
        ),
        "works": top(works, 24),
    }


# ---------------------------------------------------------------- bm25
def build_bm25_index():
    """Postings-list BM25.

    The previous build kept the full token list of every passage and rescored
    all 90,975 of them per query in Python. It also never ran: `s, dl, norm =
    0.0, len(toks), k1 * (... dl ...)` reads `dl` while the tuple is still
    being evaluated, so every /bm25 call raised UnboundLocalError. Postings
    fix both — scoring now touches only the passages that contain a query
    term, and doc lengths are computed once at build time.
    """
    meta = _state["meta"]
    postings: dict[str, dict[int, int]] = {}
    doclen = np.zeros(len(meta), dtype=np.int32)
    for i, m in enumerate(meta):
        tf: dict[str, int] = {}
        n = 0
        for w in re.split(r"\W+", m["text_l"]):
            if len(w) < 2:
                continue
            forms = [w]
            # long-s OCR confusion: "vertue"/"felf" ↔ "vertue"/"self"
            if "s" in w and "f" not in w:
                forms.append(w.replace("s", "f"))
            if "f" in w and "s" not in w:
                forms.append(w.replace("f", "s"))
            for t in forms:
                tf[t] = tf.get(t, 0) + 1
                n += 1
        doclen[i] = n
        for t, c in tf.items():
            postings.setdefault(t, {})[i] = c
    N = len(meta)
    # freeze each posting list into parallel numpy arrays for vectorised scoring
    frozen = {
        t: (
            np.fromiter(d.keys(), dtype=np.int32, count=len(d)),
            np.fromiter(d.values(), dtype=np.float32, count=len(d)),
        )
        for t, d in postings.items()
    }
    df = {t: len(d) for t, d in postings.items()}
    _state.update(
        bm25_post=frozen,
        bm25_df=df,
        bm25_N=N,
        bm25_doclen=doclen.astype(np.float32),
        bm25_avgdl=float(doclen.mean()) if N else 1.0,
    )
    # idf for the hybrid lexical score: rare words (benevolence) should count
    # far more than common ones (nature), which flat coverage ignored.
    idf = {}
    for t, n_t in df.items():
        idf[t] = max(0.05, math.log((N - n_t + 0.5) / (n_t + 0.5) + 1.0))
    hi = max(idf.values()) if idf else 1.0
    _state["idf"] = {t: v / hi for t, v in idf.items()}
    print(f"BM25 index: {N:,} docs, vocab {len(df):,}; idf table built")


def bm25_search(query: str, top_k: int = 40, k1: float = 1.5, b: float = 0.75):
    if not query.strip() or "bm25_post" not in _state:
        return {"query": query, "n": 0, "results": []}
    t0 = time.time()
    meta = _state["meta"]
    post, df = _state["bm25_post"], _state["bm25_df"]
    N, avgdl, doclen = _state["bm25_N"], _state["bm25_avgdl"], _state["bm25_doclen"]
    words = query_terms(query)
    qterms = []
    for w in words:
        for v in variants_for(w):
            if v not in qterms:
                qterms.append(v)
    scores = np.zeros(N, dtype=np.float32)
    hit_any = False
    norm = k1 * (1 - b + b * doclen / max(avgdl, 1e-6))
    for qt in qterms:
        pl = post.get(qt)
        if pl is None:
            continue
        hit_any = True
        ids, tfs = pl
        n_t = df[qt]
        w_idf = math.log(1 + (N - n_t + 0.5) / (n_t + 0.5))
        scores[ids] += w_idf * (tfs * (k1 + 1)) / (tfs + norm[ids])
    if not hit_any:
        return {"query": query, "n": 0, "mode": "bm25", "results": []}
    pool = min(N, max(top_k * 20, 400))
    cand = np.argpartition(-scores, pool - 1)[:pool]
    cand = cand[np.argsort(-scores[cand])]
    per_work, results = {}, []
    seen = set()
    for i in cand:
        sc = float(scores[i])
        if sc <= 0:
            break
        m = meta[i]
        wk = work_key(m["book_id"])
        if per_work.get(wk, 0) >= 3:
            continue
        dup = re.sub(r"\s+", " ", m["text"][:120]).strip().lower()
        if dup in seen:
            continue
        seen.add(dup)
        per_work[wk] = per_work.get(wk, 0) + 1
        c = cite_for(m["book_id"])
        results.append(
            {
                "book_id": m["book_id"],
                "page": m["page"],
                "printed_page": m.get("printed_page"),
                "source": m.get("source"),
                "author": c["author"],
                "year": c["year"],
                "title": c["title"],
                "volume": c["volume"],
                "cite": c["cite"],
                "score": round(sc, 4),
                "snippet": make_snippet(m["text"], words),
                "bbox_pts": m.get("bbox_pts"),
                "count": 1,
            }
        )
        if len(results) >= top_k:
            break
    return {
        "query": query,
        "n": len(results),
        "mode": "bm25",
        "terms": words,
        "facets": build_facets(results),
        "took_ms": round((time.time() - t0) * 1000),
        "results": results,
    }


# ---------------------------------------------------------------- graph
def build_query_graph(query: str, n_concepts: int = 8, n_docs: int = 24):
    if not query.strip():
        return {
            "query": "",
            "concepts": [],
            "docs": [],
            "c2c": [],
            "c2d": [],
            "d2d": [],
        }
    qv = embed_query(query)

    concepts, matched_ids = [], set()
    cemb, cids, cnodes = (
        _state.get("cemb"),
        _state.get("cids") or [],
        _state.get("cnodes") or {},
    )
    if cemb is not None and len(cids):
        csims = cemb @ qv
        for ci in np.argsort(-csims)[: max(n_concepts * 3, 24)]:
            cid = cids[ci]
            node = cnodes.get(cid)
            if not node:
                continue
            concepts.append(
                {
                    "id": cid,
                    "label": node.get("label", cid),
                    "score": round(float(csims[ci]), 4),
                    "category": node.get("category", []),
                    "definition": (node.get("definition") or "")[:200],
                }
            )
            matched_ids.add(cid)
            if len(concepts) >= n_concepts:
                break
    cedges_all = _state.get("cedges") or []
    nbr = {}
    for e in cedges_all:
        if e["s"] in matched_ids and e["t"] not in matched_ids:
            nbr[e["t"]] = nbr.get(e["t"], 0) + e["w"]
        if e["t"] in matched_ids and e["s"] not in matched_ids:
            nbr[e["s"]] = nbr.get(e["s"], 0) + e["w"]
    for cid, sc in sorted(nbr.items(), key=lambda x: -x[1])[:n_concepts]:
        node = cnodes.get(cid)
        if not node:
            continue
        concepts.append(
            {
                "id": cid,
                "label": node.get("label", cid),
                "score": round(float(sc) / 3.0, 4),
                "category": node.get("category", []),
                "definition": (node.get("definition") or "")[:200],
                "match": "bridge",
            }
        )
        matched_ids.add(cid)

    emb, meta = _state["emb"], _state["meta"]
    sims = emb @ qv
    pool = min(max(n_docs * 6, 120), 600)
    cand = np.argpartition(-sims, pool - 1)[:pool]
    words = [w for w in re.split(r"\W+", query.lower()) if len(w) > 2]
    terms = [variants_for(w) for w in words]
    scored = []
    for ci in cand:
        m = meta[ci]
        lex = lexical_overlap(terms, m["text_l"]) if terms else 0.0
        scored.append((0.6 * float(sims[ci]) + 0.4 * lex, float(sims[ci]), ci))
    scored.sort(key=lambda x: -x[0])
    per_book, docs = {}, []
    for score, sem, ci in scored:
        m = meta[ci]
        bid = m["book_id"]
        if per_book.get(bid, 0) >= 3:
            continue
        per_book[bid] = per_book.get(bid, 0) + 1
        docs.append(
            {
                "book_id": bid,
                "page": m["page"],
                "printed_page": m.get("printed_page"),
                "score": round(score, 4),
                "semantic": round(sem, 4),
                "snippet": (m["text"][:160] + "…")
                if len(m["text"]) > 160
                else m["text"],
                "bbox_pts": m.get("bbox_pts"),
            }
        )
        if len(docs) >= n_docs:
            break

    c2c = [
        {"s": e["s"], "t": e["t"], "r": e["r"], "w": e["w"]}
        for e in (_state.get("cedges") or [])
        if e["s"] in matched_ids and e["t"] in matched_ids
    ]
    c2b = _state.get("c2b") or {}
    c2d, seen = [], set()
    for c in concepts:
        for d in docs:
            if (
                d["book_id"] in c2b.get(c["id"], set())
                and (c["id"], d["book_id"]) not in seen
            ):
                seen.add((c["id"], d["book_id"]))
                c2d.append({"concept": c["id"], "book": d["book_id"], "w": 0.6})
    d2d, by_book = [], {}
    for i, d in enumerate(docs):
        by_book.setdefault(d["book_id"], []).append(i)
    for idxs in by_book.values():
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                d2d.append({"a": idxs[i], "b": idxs[j], "w": 0.3})
    return {
        "query": query,
        "concepts": concepts,
        "docs": docs,
        "c2c": c2c,
        "c2d": c2d,
        "d2d": d2d,
    }


def _empty_graph(query: str, gate: str, reason: str, **ev):
    """A graph with no graph in it, and the reason why.

    An empty network is the honest answer for a query this corpus does not
    treat, so it carries as much explanation as a populated one: the caller
    renders the reason instead of an empty canvas the reader must interpret."""
    return {
        "query": query, "gate": gate, "reason": reason,
        "evidence": ev, "concepts": [], "docs": [],
        "c2c": [], "c2d": [], "d2d": [],
    }


# The gate, calibrated rather than guessed. See evaluation/analysis/b1_ood.py and
# b1b_gate.py: 60 in-corpus queries sampled from the collection itself, 25
# off-topic ones, and 25 that are moral philosophy the corpus does not contain
# because it had not been written yet (Kant, utilitarianism, the trolley
# problem). Measured over that set, the two failures are different and need
# different signals:
#
#   * Dense similarity separates off-topic almost perfectly (AUC 0.989 on mean
#     cosine over the top 10) and is close to useless for absent-but-adjacent
#     (0.541 — a coin).
#   * Lexical overlap is what knows the corpus never says "categorical
#     imperative" (AUC 0.851).
#
# So it is two stages answering two questions: is this about us, and do we
# actually have it. Thresholds are the measured operating points, chosen under
# a floor of 95% recall on answerable queries, because refusing a reader who
# asked a good question is a worse failure than occasionally answering one the
# corpus cannot support. At these values: off-topic caught 100%, answerable
# served 96.7%, absent-but-adjacent caught 68%.
SEM_FLOOR_OFFTOPIC = 0.456   # mean cosine over top-k, below this: not our subject
LEX_FLOOR_ATTESTED = 0.42    # best lexical overlap, below this: not attested here
DOC_FLOOR_REFUSE = 0.30      # nothing matched at all


def concept_graph(query: str, n_docs: int = 24, n_concepts: int = 12):
    """A concept graph reachable only *through* the documents.

    /query_graph matches concepts straight from the query embedding and looks
    at documents only afterwards, so a query this corpus does not treat
    ("Pokémon") still returns a confident-looking constellation of its nearest
    recorded ideas. That answers "which recorded ideas are nearest in vector
    space", which is not the question anyone asked.

    The order here is reversed and enforced:

      1. the query is tested for any footing in the corpus at all — if none of
         its content words (or archaic variants) occur anywhere in the index it
         is refused with that list, before any retrieval runs;
      2. documents are retrieved with the same hybrid ranking the search page
         shows, so the graph is always about passages the reader can open;
      3. a concept is admitted only when a book that actually matched also
         attests it, through the concept map's own evidence index.

    So every concept node is evidence for something the corpus says about the
    query, and a query the corpus does not cover returns nothing rather than
    something plausible-looking. The gate and its evidence travel with the
    result so the UI can show them rather than presenting a bare canvas.
    """
    q = (query or "").strip()
    if not q:
        return _empty_graph(q, "refused", "give a query")

    # 1 — footing: has this corpus ever used these words?
    terms = query_terms(q)
    idf = _state.get("idf") or {}
    known, unknown = [], []
    for t in terms:
        if any(v in idf for v in variants_for(t)):
            known.append(t)
        else:
            unknown.append(t)
    if terms and not known:
        return _empty_graph(
            q, "refused",
            "none of these words occur anywhere in the 197 sources, so there is "
            "nothing for a concept map to be built from.",
            unknown_terms=unknown, known_terms=[])
    if not terms:
        return _empty_graph(
            q, "refused",
            "that is all function words — it names no topic to search for.")

    # 2 — documents first
    docs = (semantic_search(q, max(int(n_docs), 8), mode="hybrid").get("results") or [])
    if not docs:
        return _empty_graph(q, "refused", "no passage matched this query.",
                            known_terms=known, unknown_terms=unknown)
    top_score = float(docs[0].get("score") or 0.0)
    evidence = {
        "top_score": round(top_score, 4),
        "top_lexical": docs[0].get("lexical"),
        "top_semantic": docs[0].get("semantic"),
        "known_terms": known, "unknown_terms": unknown, "n_docs": len(docs),
    }
    # The two signals, over the retrieved set rather than the single best hit:
    # one passage can score well by accident, ten cannot.
    sems = [float(d.get("semantic") or 0.0) for d in docs]
    lexs = [float(d.get("lexical") or 0.0) for d in docs]
    mean_sem = sum(sems) / len(sems)
    max_lex = max(lexs) if lexs else 0.0
    evidence.update({"mean_semantic": round(mean_sem, 4), "max_lexical": round(max_lex, 4)})

    if top_score < DOC_FLOOR_REFUSE:
        return _empty_graph(
            q, "refused",
            "the best passage for this query scores %.2f — too far below "
            "anything the corpus treats to build a concept map from." % top_score,
            **evidence)
    if mean_sem < SEM_FLOOR_OFFTOPIC:
        return _empty_graph(
            q, "off-topic",
            "this corpus is British moral philosophy printed between 1650 and "
            "1823. Nothing in it is close to this query, so a concept map "
            "would be invented rather than drawn.",
            **evidence)
    if max_lex < LEX_FLOOR_ATTESTED:
        # Its subject, but not its vocabulary: the query is the kind of thing
        # these books are about and yet none of them says it. Usually that
        # means the idea postdates the collection.
        gate = "unattested"
    else:
        gate = "ok"

    # 3 — concepts, and only where those documents attest them
    b2c = _state.get("b2c") or {}
    cnodes = _state.get("cnodes") or {}
    mass, books_for = {}, {}
    for d in docs:
        bid = d.get("book_id")
        sc = float(d.get("score") or 0.0)
        for cid in b2c.get(bid, ()):
            mass[cid] = mass.get(cid, 0.0) + sc
            books_for.setdefault(cid, set()).add(bid)
    concepts, ids = [], set()
    for cid, m in sorted(mass.items(), key=lambda kv: -kv[1])[:max(1, int(n_concepts))]:
        n = cnodes.get(cid)
        if not n:
            continue
        ids.add(cid)
        concepts.append({
            "id": cid,
            "label": n.get("label", cid),
            "score": round(float(m), 4),
            "category": n.get("category", []),
            "definition": (n.get("definition") or "")[:200],
            "books": len(books_for.get(cid, ())),
        })
    if not concepts:
        return _empty_graph(
            q, "refused",
            "the passages this query matched are not attested by any concept in "
            "the map, so there is no concept graph for it.",
            **evidence)

    c2c = [
        {"s": e["s"], "t": e["t"], "r": e["r"], "w": e["w"]}
        for e in (_state.get("cedges") or [])
        if e["s"] in ids and e["t"] in ids
    ]
    c2d, seen = [], set()
    for c in concepts:
        for d in docs:
            if d.get("book_id") in books_for.get(c["id"], ()) and (
                    c["id"], d.get("book_id")) not in seen:
                seen.add((c["id"], d.get("book_id")))
                c2d.append({"concept": c["id"], "book": d.get("book_id"), "w": 0.6})
    d2d, by_book = [], {}
    for i, d in enumerate(docs):
        by_book.setdefault(d.get("book_id"), []).append(i)
    for idxs in by_book.values():
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                d2d.append({"a": idxs[i], "b": idxs[j], "w": 0.3})
    return {
        "query": q, "gate": gate,
        "reason": ("the corpus is about this, but no book in it uses these "
                   "words — often the idea is later than the collection. "
                   "What follows is the nearest thing it does discuss.")
                  if gate == "unattested" else "",
        "evidence": evidence,
        "concepts": concepts, "docs": docs,
        "c2c": c2c, "c2d": c2d, "d2d": d2d,
    }


# --------------------------------------------------------- semantic graph
# Similarity bands for passage-to-passage edges. The concept graph's relations
# ("supports", "opposes") are editorial judgements from the concept map; a
# graph built straight from the embeddings cannot claim those, so its edges say
# only how close two passages sit in the embedding space — which is the honest
# relation an embedding actually encodes.
SEM_BANDS = [
    (0.93, "near_identical", "near-identical wording (reprint or close borrowing)"),
    (0.86, "closely_allied", "closely allied — same argument, different words"),
    (0.79, "related", "related — same theme"),
    (0.72, "loosely_related", "loosely related"),
]


def sem_band(w: float):
    for thr, name, desc in SEM_BANDS:
        if w >= thr:
            return name, desc
    return None, None


def _cluster_label(members, meta, idf, k=3):
    """Name a cluster by the terms that distinguish it from ordinary prose.

    Plain term frequency labels every cluster "god / man / thing"; weighting by
    the corpus idf already built for BM25 surfaces what the cluster is *about*.
    """
    tf = {}
    for ci in members:
        seen = set()
        for w in re.split(r"\W+", meta[ci]["text_l"]):
            if len(w) < 4 or w in LEX_STOP or w in seen:
                continue
            seen.add(w)
            tf[w] = tf.get(w, 0) + 1
    if not tf:
        return "passages"
    scored = sorted(
        tf.items(), key=lambda kv: -(kv[1] * idf.get(kv[0], 0.5) ** 2)
    )
    return " · ".join(w for w, _ in scored[:k])


def semantic_graph(
    query: str,
    n_docs: int = 40,
    min_sim: float = 0.72,
    max_deg: int = 6,
    n_concepts: int = 10,
):
    """A graph induced from the passage embeddings themselves.

    The concept graph can only show ideas someone curated into the concept map.
    A query about something the map does not cover ("hypochondriack distemper",
    "coffee-house wit") returns an empty concept network even when the corpus
    has plenty to say. This builds the network from the retrieved passages
    instead: nodes are passages, edges are embedding similarity above a band
    threshold, and clusters are the connected components of that graph, each
    labelled by its idf-weighted distinctive terms.

    Each node also carries its nearest concepts, which is what lets the UI
    overlay this graph on the curated one.
    """
    query = (query or "").strip()
    if not query:
        return {"query": "", "nodes": [], "edges": [], "clusters": []}
    t0 = time.time()
    qv = embed_query(query)
    emb, meta = _state["emb"], _state["meta"]
    sims = emb @ qv
    pool = min(max(n_docs * 8, 200), 900)
    cand = np.argpartition(-sims, pool - 1)[:pool]
    words = query_terms(query)
    terms = [sorted(variants_for(w), key=lambda v: (v != w, v)) for w in words]
    idf = _state.get("idf") or {}
    scored = sorted(
        (
            (0.6 * float(sims[ci]) + 0.4 * lexical_overlap(terms, meta[ci]["text_l"], idf),
             float(sims[ci]), ci)
            for ci in cand
        ),
        key=lambda x: -x[0],
    )
    # same diversity rules as the result list, so the graph shows the same
    # corpus the user is reading
    per_work, picked, seen = {}, [], set()
    for sc, sem, ci in scored:
        m = meta[ci]
        wk = work_key(m["book_id"])
        if per_work.get(wk, 0) >= 3:
            continue
        core = re.sub(r"\s+", " ", m["text"][200:300]).strip().lower()
        dup = core if len(core) > 40 else re.sub(r"\s+", " ", m["text"][:100]).strip().lower()
        if dup in seen:
            continue
        seen.add(dup)
        per_work[wk] = per_work.get(wk, 0) + 1
        picked.append((sc, sem, int(ci)))
        if len(picked) >= n_docs:
            break
    if not picked:
        return {"query": query, "nodes": [], "edges": [], "clusters": []}

    idxs = [ci for _, _, ci in picked]
    sub = emb[idxs]                      # (n, d), rows already unit-normalised
    sim = sub @ sub.T
    n = len(idxs)

    # kNN edges: each node keeps its strongest `max_deg` neighbours above the
    # band floor. A full threshold graph on 40 nodes is a hairball.
    edges, seen_pair = [], set()
    for i in range(n):
        order = np.argsort(-sim[i])
        kept = 0
        for j in order:
            j = int(j)
            if j == i or kept >= max_deg:
                continue
            w = float(sim[i, j])
            if w < min_sim:
                break
            key = (min(i, j), max(i, j))
            if key in seen_pair:
                continue
            seen_pair.add(key)
            rel, _ = sem_band(w)
            edges.append({"s": i, "t": j, "w": round(w, 4), "rel": rel or "loosely_related"})
            kept += 1

    # Communities by weighted label propagation. Connected components put
    # every node in one blob — above the band floor the retrieved set is
    # almost always connected, since they all answer the same query. Label
    # propagation splits it where the *internal* similarity is strongest,
    # which is what a reader means by "these passages go together".
    adj: dict[int, list[tuple[int, float]]] = {i: [] for i in range(n)}
    for e in edges:
        adj[e["s"]].append((e["t"], e["w"]))
        adj[e["t"]].append((e["s"], e["w"]))
    lab = list(range(n))
    order_nodes = sorted(range(n), key=lambda i: -len(adj[i]))
    for _ in range(12):
        changed = False
        for i in order_nodes:
            if not adj[i]:
                continue
            tally: dict[int, float] = {}
            for j, w in adj[i]:
                # emphasise strong links so a chain of weak ones can't merge
                # two genuinely different themes
                tally[lab[j]] = tally.get(lab[j], 0.0) + (w - min_sim + 0.02) ** 2
            best = max(tally.items(), key=lambda kv: (kv[1], -kv[0]))[0]
            if best != lab[i]:
                lab[i] = best
                changed = True
        if not changed:
            break
    comp: dict[int, list[int]] = {}
    for i in range(n):
        comp.setdefault(lab[i], []).append(i)
    order = sorted(comp.values(), key=lambda m: -len(m))
    cluster_of = {}
    clusters = []
    PALETTE = ["#8A3B32", "#4E79A7", "#5FA052", "#D9A441", "#7B68B5",
               "#2E7D74", "#C0663A", "#948B7B"]
    for ci, members in enumerate(order):
        for m in members:
            cluster_of[m] = ci
        clusters.append(
            {
                "id": ci,
                "n": len(members),
                "color": PALETTE[ci % len(PALETTE)],
                "label": _cluster_label([idxs[m] for m in members], meta, idf),
            }
        )

    # nearest concepts per passage — the join that makes the overlay possible
    cemb, cids = _state.get("cemb"), _state.get("cids") or []
    cnodes = _state.get("cnodes") or {}
    node_concepts = [[] for _ in range(n)]
    concept_pool = {}
    c2p = []
    if cemb is not None and len(cids):
        csim = sub @ cemb.T               # (n_passages, n_concepts)
        for i in range(n):
            for j in np.argsort(-csim[i])[:3]:
                w = float(csim[i, int(j)])
                if w < 0.40:
                    break
                cid = cids[int(j)]
                node = cnodes.get(cid)
                if not node:
                    continue
                node_concepts[i].append({"id": cid, "label": node.get("label", cid), "w": round(w, 3)})
                c2p.append({"concept": cid, "passage": i, "w": round(w, 3)})
                if cid not in concept_pool:
                    concept_pool[cid] = {
                        "id": cid,
                        "label": node.get("label", cid),
                        "category": node.get("category") or [],
                        "definition": (node.get("definition") or "")[:220],
                        "score": round(float(cemb[int(j)] @ qv), 4),
                    }
    concepts = sorted(concept_pool.values(), key=lambda c: -c["score"])[:n_concepts]
    keep_c = {c["id"] for c in concepts}
    c2p = [e for e in c2p if e["concept"] in keep_c]
    for i in range(n):
        node_concepts[i] = [c for c in node_concepts[i] if c["id"] in keep_c]

    nodes = []
    for i, (sc, sem, ci) in enumerate(picked):
        m = meta[ci]
        c = cite_for(m["book_id"])
        nodes.append(
            {
                "i": i,
                "book_id": m["book_id"],
                "cite": c["cite"],
                "author": c["author"],
                "year": c["year"],
                "title": c["title"],
                "page": m["page"],
                "printed_page": m.get("printed_page"),
                "source": m.get("source"),
                "bbox_pts": m.get("bbox_pts"),
                "text": m["text"][:400],
                "snippet": make_snippet(m["text"], words),
                "score": round(sc, 4),
                "semantic": round(sem, 4),
                "cluster": cluster_of.get(i, 0),
                "concepts": node_concepts[i],
            }
        )

    return {
        "query": query,
        "mode": "semantic_graph",
        "n": n,
        "nodes": nodes,
        "edges": edges,
        "clusters": clusters,
        "concepts": concepts,
        "c2p": c2p,
        "bands": [{"min": t, "rel": r, "desc": d} for t, r, d in SEM_BANDS],
        "took_ms": round((time.time() - t0) * 1000),
    }


# ------------------------------------------------------------------- compare
def _item_vector(item: str):
    """A comparison item is either a concept id from the map or free text.

    Free text is what makes the comparison work for ideas the map never
    recorded — the whole point of comparing "semantic concepts" rather than
    only curated ones.
    """
    cids = _state.get("cids") or []
    cemb = _state.get("cemb")
    cnodes = _state.get("cnodes") or {}
    if cemb is not None and item in cids:
        i = cids.index(item)
        node = cnodes.get(item) or {}
        return cemb[i], {
            "id": item,
            "kind": "concept",
            "label": node.get("label", item),
            "definition": node.get("definition") or "",
            "category": node.get("category") or [],
            "aliases": node.get("aliases") or [],
            "importance": node.get("importance"),
            "books": len((_state.get("c2b") or {}).get(item, ())),
        }
    return embed_query(item), {
        "id": item,
        "kind": "text",
        "label": item,
        "definition": "",
        "category": [],
        "aliases": [],
        "importance": None,
        "books": 0,
    }


def compare_items(items, top_k: int = 6, n_shared: int = 5):
    """Compare 2-4 concepts (or free-text ideas) across the whole corpus.

    Three things a reader actually wants when holding two ideas side by side:
      * what the curated map says about each, and about the pair;
      * how close they sit in the embedding space, which is the corpus's own
        answer rather than an editor's;
      * the passages each one owns, and the passages they share — the latter
        being where the two ideas are actually argued together.
    """
    items = [i for i in (items or []) if str(i).strip()][:4]
    if len(items) < 2:
        return {"error": "give at least two items", "items": []}
    t0 = time.time()
    vecs, metas = [], []
    for it in items:
        v, m = _item_vector(it)
        vecs.append(np.asarray(v, dtype=np.float32))
        metas.append(m)
    V = np.vstack(vecs)
    # stored vectors are bf16-rounded, so their norms sit a little off 1 and
    # a raw dot product gave a "similarity" of 1.0064 with itself
    V = V / np.clip(np.linalg.norm(V, axis=1, keepdims=True), 1e-6, None)
    sim = np.clip(V @ V.T, -1.0, 1.0).astype(float)

    emb, meta = _state["emb"], _state["meta"]
    all_scores = emb @ V.T                      # (n_passages, n_items)

    per_item, seen_global = [], set()
    for k in range(len(items)):
        col = all_scores[:, k]
        pool = np.argpartition(-col, 240)[:240]
        pool = pool[np.argsort(-col[pool])]
        per_work, rows = {}, []
        for ci in pool:
            m = meta[int(ci)]
            wk = work_key(m["book_id"])
            if per_work.get(wk, 0) >= 2:
                continue
            dup = re.sub(r"\s+", " ", m["text"][:110]).strip().lower()
            if dup in seen_global:
                continue
            per_work[wk] = per_work.get(wk, 0) + 1
            seen_global.add(dup)
            c = cite_for(m["book_id"])
            rows.append(
                {
                    "book_id": m["book_id"],
                    "cite": c["cite"],
                    "author": c["author"],
                    "year": c["year"],
                    "page": m["page"],
                    "source": m.get("source"),
                    "bbox_pts": m.get("bbox_pts"),
                    "snippet": make_snippet(m["text"], query_terms(metas[k]["label"])),
                    "score": round(float(col[int(ci)]), 4),
                }
            )
            if len(rows) >= top_k:
                break
        per_item.append(rows)

    # Shared ground: passages that score well for EVERY item. Ranking by the
    # minimum across items (not the mean) is what makes this "both", since a
    # passage that is superb for one and irrelevant to the other still loses.
    mins = all_scores.min(axis=1)
    pool = np.argpartition(-mins, 200)[:200]
    pool = pool[np.argsort(-mins[pool])]
    shared, per_work, seen = [], {}, set()
    for ci in pool:
        m = meta[int(ci)]
        wk = work_key(m["book_id"])
        if per_work.get(wk, 0) >= 1:
            continue
        dup = re.sub(r"\s+", " ", m["text"][:110]).strip().lower()
        if dup in seen:
            continue
        per_work[wk] = 1
        seen.add(dup)
        c = cite_for(m["book_id"])
        shared.append(
            {
                "book_id": m["book_id"],
                "cite": c["cite"],
                "author": c["author"],
                "year": c["year"],
                "page": m["page"],
                "source": m.get("source"),
                "bbox_pts": m.get("bbox_pts"),
                "snippet": make_snippet(m["text"], query_terms(" ".join(x["label"] for x in metas))),
                "min_score": round(float(mins[int(ci)]), 4),
                "scores": [round(float(all_scores[int(ci), k]), 4) for k in range(len(items))],
            }
        )
        if len(shared) >= n_shared:
            break

    # relations the map records, both for each item and between the pair
    cedges = _state.get("cedges") or []
    cnodes = _state.get("cnodes") or {}
    ids = {m["id"] for m in metas if m["kind"] == "concept"}
    between, own = [], {m["id"]: [] for m in metas}
    for e in cedges:
        if e["s"] in ids and e["t"] in ids:
            between.append(
                {"s": e["s"], "t": e["t"], "relation": e["r"], "strength": round(float(e.get("w") or 0.5), 3)}
            )
        for a, b in ((e["s"], e["t"]), (e["t"], e["s"])):
            if a in ids and b not in ids and cnodes.get(b):
                own[a].append(
                    {"id": b, "label": cnodes[b].get("label", b), "relation": e["r"],
                     "strength": round(float(e.get("w") or 0.5), 3)}
                )
    for k in own:
        best = {}
        for r in own[k]:
            kk = (r["id"], r["relation"])
            if kk not in best or r["strength"] > best[kk]["strength"]:
                best[kk] = r
        own[k] = sorted(best.values(), key=lambda r: -r["strength"])[:8]
    seen_b = set()
    dedup_between = []
    for r in sorted(between, key=lambda r: -r["strength"]):
        kk = tuple(sorted((r["s"], r["t"]))) + (r["relation"],)
        if kk in seen_b:
            continue
        seen_b.add(kk)
        dedup_between.append(r)

    for k, m in enumerate(metas):
        m["relations"] = own.get(m["id"], [])
        m["passages"] = per_item[k]

    return {
        "items": metas,
        "similarity": [[round(float(sim[a][b]), 4) for b in range(len(items))] for a in range(len(items))],
        "between": dedup_between[:12],
        "shared": shared,
        "took_ms": round((time.time() - t0) * 1000),
    }


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/healthz"):
            self._json(
                200,
                {
                    "status": "ok",
                    "index": _state["n"],
                    "dim": int(_state["emb"].shape[1]),
                    "books": _state.get("n_books", 0),
                    "concepts": len(_state.get("cids") or []),
                    "device": _state.get("device", "cpu"),
                    "cache": {
                        "size": len(_QCACHE or ()),
                        "hits": _QSTATS["hits"],
                        "misses": _QSTATS["misses"],
                    },
                },
            )
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
        except Exception as e:
            self._json(400, {"error": str(e)})
            return
        try:
            if self.path == "/query_graph":
                self._json(
                    200,
                    build_query_graph(
                        req.get("query", ""),
                        int(req.get("n_concepts", 8)),
                        int(req.get("n_docs", 24)),
                    ),
                )
            elif self.path == "/bm25":
                self._json(
                    200, bm25_search(req.get("query", ""), int(req.get("top_k", 40)))
                )
            elif self.path == "/semantic":
                self._json(
                    200,
                    semantic_search(
                        req.get("query", ""),
                        int(req.get("top_k", 20)),
                        mode=req.get("mode", "hybrid"),
                    ),
                )
            elif self.path == "/compare":
                self._json(
                    200,
                    compare_items(
                        req.get("items", []),
                        int(req.get("top_k", 6)),
                        int(req.get("n_shared", 5)),
                    ),
                )
            elif self.path == "/concept_graph":
                self._json(
                    200,
                    concept_graph(
                        req.get("query", ""),
                        int(req.get("n_docs", 24)),
                        int(req.get("n_concepts", 12)),
                    ),
                )
            elif self.path == "/semantic_graph":
                self._json(
                    200,
                    semantic_graph(
                        req.get("query", ""),
                        int(req.get("n_docs", 40)),
                        float(req.get("min_sim", 0.72)),
                        int(req.get("max_deg", 6)),
                        int(req.get("n_concepts", 10)),
                    ),
                )
            elif self.path == "/concepts":
                self._json(
                    200,
                    concept_search(
                        req.get("query", ""),
                        int(req.get("top_k", 20)),
                        mode=req.get("mode", "hybrid"),
                    ),
                )
            elif self.path == "/device":
                self._json(200, handle_device_request(req))
            else:
                self._json(404, {"error": "not found"})
        except Exception as e:
            self._json(500, {"error": str(e)})

    def log_message(self, fmt, *args):  # noqa: A002
        import sys

        sys.stderr.write("[jasper-v2] " + (fmt % args) + "\n")


def handle_device_request(req: dict) -> dict:
    """POST /device {"action": "get"|"switch", "device": "cpu"|"cuda"}

    get:    -> {"device": current, "available": {cpu: true, cuda: bool}}
    switch: moves the model to the requested device IN-PROCESS (no restart),
            reports the new device + load time.
    """
    import torch

    action = req.get("action", "get")
    cuda_ok = torch.cuda.is_available()
    if action == "get":
        return {
            "device": _state.get("device", "cpu"),
            "available": {"cpu": True, "cuda": cuda_ok},
        }
    if action == "switch":
        target = req.get("device", "cpu")
        if target == "cuda" and not cuda_ok:
            return {"error": "cuda not available", "device": _state.get("device")}
        if target not in ("cpu", "cuda"):
            return {"error": f"unknown device {target}"}
        current = _state.get("device")
        if current == target:
            return {"device": target, "changed": False}
        t0 = time.time()
        model = _state["model"]
        try:
            # sentence-transformers: move submodules then the ST wrapper
            model._target_device = torch.device(target)
            for module in model.modules():
                try:
                    module.to(target)
                except Exception:
                    pass
            # free the old device's cache when leaving cuda
            if current == "cuda":
                torch.cuda.empty_cache()
            _state["device"] = target
            clear_query_cache()
            return {
                "device": target,
                "changed": True,
                "took_ms": round((time.time() - t0) * 1000),
            }
        except Exception as e:
            return {"error": str(e), "device": _state.get("device")}
    return {"error": f"unknown action {action}"}


def semantic_search(query: str, top_k: int, mode: str = "hybrid"):
    """mode: 'hybrid' (0.6·cosine + 0.4·lexical) or 'semantic' (pure cosine).

    Pure semantic keeps the full cosine ranking untouched — the embedding
    space IS the ranking — with the same work-cap + near-dup diversity
    filters so one book doesn't crowd the top-k.
    """
    query = (query or "").strip()
    if not query:
        return {"query": "", "n": 0, "results": [], "mode": mode}
    t0 = time.time()
    qv = embed_query(query)
    emb, meta = _state["emb"], _state["meta"]
    sims = emb @ qv
    pool = min(max(top_k * 8, 160), 800)
    cand = np.argpartition(-sims, pool - 1)[:pool]
    words = query_terms(query)
    terms = [sorted(variants_for(w), key=lambda v: (v != w, v)) for w in words]
    idf = _state.get("idf") or {}
    scored = []
    for ci in cand:
        m = meta[ci]
        lex = lexical_overlap(terms, m["text_l"], idf) if terms else 0.0
        if mode == "semantic":
            score = float(sims[ci])  # pure cosine — the index IS the ranking
        else:
            score = 0.6 * float(sims[ci]) + 0.4 * lex
        scored.append((score, float(sims[ci]), lex, ci))
    scored.sort(key=lambda x: -x[0])
    per_work, results = {}, []  # per-WORK cap: editions collapse together
    seen_snippets = set()
    for score, sem, lex, ci in scored:
        m = meta[ci]
        wk = work_key(m["book_id"])
        if per_work.get(wk, 0) >= 3:
            continue
        # near-dup key: normalized 100-char window from the passage core
        core = re.sub(r"\s+", " ", m["text"][200:300]).strip().lower()
        dup_key = (
            core
            if len(core) > 40
            else re.sub(r"\s+", " ", m["text"][:100]).strip().lower()
        )
        if dup_key in seen_snippets:
            continue
        seen_snippets.add(dup_key)
        per_work[wk] = per_work.get(wk, 0) + 1
        c = cite_for(m["book_id"])
        results.append(
            {
                "book_id": m["book_id"],
                "page": m["page"],
                "printed_page": m.get("printed_page"),
                "block_id": m.get("block_id"),
                "zone": m.get("zone"),
                "bbox_pts": m.get("bbox_pts"),
                "source": m.get("source"),
                "author": c["author"],
                "year": c["year"],
                "title": c["title"],
                "volume": c["volume"],
                "cite": c["cite"],
                "text": m["text"][:400],
                "snippet": make_snippet(m["text"], words),
                "score": round(score, 4),
                "semantic": round(sem, 4),
                "lexical": round(lex, 3),
                "_cite": c,
            }
        )
        if len(results) >= top_k:
            break
    facets = build_facets(results)
    for r in results:
        r.pop("_cite", None)
    return {
        "query": query,
        "n": len(results),
        "mode": mode,
        "terms": words,
        "facets": facets,
        "device": _state.get("device", "cpu"),
        "cached": _QSTATS["hits"],
        "took_ms": round((time.time() - t0) * 1000),
        "results": results,
    }


def concept_search(query: str, top_k: int = 20, mode: str = "hybrid"):
    """Rank the concept map itself against the query.

    The concept vectors were already loaded but never exposed: concept
    lookup in the UI was pure string matching, so a question like "what makes
    an action right?" matched no concept at all. This ranks every concept by
    cosine on its embedding, optionally blended with a label/alias lexical
    score, and returns the graph node payload the UI needs to render cards.
    """
    query = (query or "").strip()
    cemb, cids = _state.get("cemb"), _state.get("cids") or []
    cnodes = _state.get("cnodes") or {}
    if not query or cemb is None or not len(cids):
        return {"query": query, "n": 0, "results": [], "mode": mode}
    t0 = time.time()
    qv = embed_query(query)
    csims = cemb @ qv
    words = query_terms(query)
    c2b = _state.get("c2b") or {}
    out = []
    for i in np.argsort(-csims)[: max(top_k * 3, 40)]:
        cid = cids[i]
        node = cnodes.get(cid)
        if not node:
            continue
        sem = float(csims[i])
        label_l = (node.get("label") or cid).lower()
        # every name the concept goes by (the graph file keeps ten), so
        # "wedding" reaches marriage
        alias_l = " ".join((_state.get("calias") or {}).get(cid) or node.get("aliases") or []).lower()
        hay = f"{label_l} {cid.replace('_', ' ')} {alias_l}"
        if words:
            hay_words = set(re.split(r"\W+", hay))
            hit = 0
            for w in words:
                if w in hay_words or any(hw.startswith(w) for hw in hay_words):
                    hit += 1
            lex = hit / len(words)
            if label_l == query.lower():
                lex = 1.0
        else:
            lex = 0.0
        score = sem if mode == "semantic" else 0.7 * sem + 0.3 * lex
        # among near-equal matches, the concept many works discuss before the
        # one a single book coined (importance is 0..1, log of its weight)
        score += 0.08 * float(node.get("importance") or 0)
        out.append(
            {
                "id": cid,
                "label": node.get("label", cid),
                "definition": node.get("definition") or "",
                "aliases": node.get("aliases") or [],
                "category": node.get("category") or [],
                "importance": node.get("importance"),
                "books": len(c2b.get(cid, ())),
                "book_ids": sorted(c2b.get(cid, ()))[:12],
                "score": round(score, 4),
                "semantic": round(sem, 4),
                "lexical": round(lex, 3),
            }
        )
    out.sort(key=lambda x: -x["score"])
    # Relations were the missing half: a concept card listed a definition but
    # nothing about how the concept sits in the map, which is the whole point
    # of having a map. Attach each concept's edges, marking the ones whose
    # other end is also a hit for this query.
    keep = {c["id"] for c in out[:top_k]}
    rel_by: dict[str, list] = {}
    for e in _state.get("cedges") or []:
        for a, b, direction in ((e["s"], e["t"], "out"), (e["t"], e["s"], "in")):
            if a not in keep:
                continue
            other = cnodes.get(b)
            if not other:
                continue
            rel_by.setdefault(a, []).append(
                {
                    "id": b,
                    "label": other.get("label", b),
                    "relation": e["r"],
                    "strength": round(float(e.get("w") or 0.5), 3),
                    "dir": direction,
                    "in_results": b in keep,
                }
            )
    # Symmetric relations ("contrasts_with") are stored from both ends, so the
    # same fact arrived twice as an in- and an out-edge; keep the strongest.
    for c in out[:top_k]:
        best: dict[tuple, dict] = {}
        for r in rel_by.get(c["id"], []):
            k = (r["id"], r["relation"])
            if k not in best or r["strength"] > best[k]["strength"]:
                best[k] = r
        rels = sorted(
            best.values(), key=lambda r: (-r["in_results"], -r["strength"])
        )
        c["relations"] = rels[:14]
        c["n_relations"] = len(rels)
    return {
        "query": query,
        "n": min(top_k, len(out)),
        "mode": mode,
        "took_ms": round((time.time() - t0) * 1000),
        "results": out[:top_k],
    }


# ------------------------------------------------------------ concept map
# The map passages are joined to: the rebuilt one (tools/atlas_map.py reads
# what prepare_atlas.py builds for the browser) when it is built, the retired
# v1 map otherwise. Concept vectors embed "label. definition" on the document
# side, as build_concept_vectors.py always did, and are cached by text, so a
# new round re-embeds only the concepts whose wording changed.
CONCEPT_CACHE = REPO / "models" / "jasper_index" / "atlas_concepts_cache.npz"


def concept_doc(node: dict) -> str:
    return f"{node.get('label') or node.get('id')}. {(node.get('definition') or '')[:800]}"


def concept_vectors(cnodes: dict, model, batch_size: int = 32):
    """(matrix, ids) for every concept, embedding only what the cache lacks."""
    import hashlib

    ids = list(cnodes)
    texts = {cid: concept_doc(cnodes[cid]) for cid in ids}
    h = {cid: hashlib.sha1(texts[cid].encode()).hexdigest() for cid in ids}
    cache = {}
    if CONCEPT_CACHE.exists():
        z = np.load(CONCEPT_CACHE, allow_pickle=False)
        cache = dict(zip(z["h"].tolist(), z["v"]))
    todo = [cid for cid in ids if h[cid] not in cache]
    if todo:
        print(f"embedding {len(todo)} concepts ({len(ids) - len(todo)} cached)", flush=True)
        V = model.encode([texts[c] for c in todo], normalize_embeddings=True,
                         compression_ratio=0.3333, batch_size=batch_size,
                         convert_to_numpy=True, show_progress_bar=False)
        for cid, v in zip(todo, V):
            cache[h[cid]] = v.astype(np.float16)
        keep = set(h.values())          # drop vectors no concept uses any more
        cache = {k: v for k, v in cache.items() if k in keep}
        tmp = CONCEPT_CACHE.with_name(CONCEPT_CACHE.stem + ".tmp.npz")
        np.savez(tmp, h=np.array(list(cache)), v=np.stack(list(cache.values())))
        tmp.replace(CONCEPT_CACHE)
    return np.stack([cache[h[c]].astype(np.float32) for c in ids]), ids


def _concept_map_v1() -> dict:
    graph_path = REPO / "concept_maps" / "final" / "concept_graph.jsonl"
    inv_path = REPO / "concept_maps" / "final" / "inverted_index.jsonl"
    if not graph_path.exists():
        return {}
    cnodes, cedges = {}, []
    for line in open(graph_path, encoding="utf-8"):
        d = json.loads(line)
        if d.get("type") == "node":
            cnodes[d["id"]] = d
        else:
            cedges.append({"s": d["source"], "t": d["target"], "r": d["relation"],
                           "w": d.get("strength", 0.5)})
    c2b = {}
    if inv_path.exists():
        for line in open(inv_path, encoding="utf-8"):
            d = json.loads(line)
            c2b.setdefault(d["concept_id"], set()).add(d["book_id"])
    return {"cnodes": cnodes, "cedges": cedges, "c2b": c2b, "cmap": "v1 (retired)", "cmap_mtime": None}


def load_concept_map(model=None) -> dict:
    """Everything the concept endpoints read, ready to drop into _state."""
    try:
        import atlas_map
    except Exception:
        atlas_map = None
    if atlas_map and atlas_map.available():
        g = atlas_map.graph()
        cnodes = g["nodes"]
        cedges = g["edges"]          # s, t, r, w (+ c consensus, n works)
        c2b = {cid: set(b) for cid, b in g["books"].items()}
        out = {"cnodes": cnodes, "cedges": cedges, "c2b": c2b, "calias": g.get("aliases") or {},
               "cmap": f"rebuilt atlas, round {g['meta'].get('round')}", "cmap_mtime": g["mtime"]}
        if model is not None:
            out["cemb"], out["cids"] = concept_vectors(cnodes, model)
    else:
        out = _concept_map_v1()
    # the reverse join, which is what the document-gated concept graph needs:
    # from a matched book to the concepts its evidence attests
    b2c = {}
    for cid, books in (out.get("c2b") or {}).items():
        for b in books:
            b2c.setdefault(b, []).append(cid)
    out["b2c"] = b2c
    return out


def watch_concept_map(every: int = 60):
    """Pick up a rebuilt map (a new review round) without a restart.

    The new map and its vectors are built aside and swapped in whole; requests
    keep the old map until then.
    """
    import threading

    def loop():
        try:
            import atlas_map
        except Exception:
            return
        while True:
            time.sleep(every)
            try:
                if not atlas_map.available():
                    continue
                m = atlas_map.GRAPH.stat().st_mtime
                if m == _state.get("cmap_mtime"):
                    continue
                time.sleep(5)            # let the builder finish writing
                new = load_concept_map(_state.get("model"))
                _state.update(new)
                print(f"concept map reloaded: {len(new['cnodes'])} concepts, "
                      f"{len(new['cedges'])} relations ({new['cmap']})", flush=True)
            except Exception as e:     # keep serving the map already loaded
                print(f"concept map reload failed: {e}", flush=True)

    threading.Thread(target=loop, daemon=True, name="concept-map-watch").start()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--device", default=None)
    args = ap.parse_args()

    import torch

    device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")

    print("loading v2 index…")
    emb, meta, cemb, cids = load_index()
    print(
        f"index: {emb.shape[0]:,} passages, dim {emb.shape[1]}"
    )

    print(f"loading Jasper on {device}…")
    _state["model"] = load_model(device)
    _state["device"] = device
    _state.update(
        emb=emb,
        meta=meta,
        n=emb.shape[0],
        cemb=cemb,
        cids=cids,
        n_books=len({m["book_id"] for m in meta}),
    )

    cm = load_concept_map(_state["model"])
    _state.update(cm)
    print(f"concept map: {len(cm.get('cnodes') or {})} nodes, {len(cm.get('cedges') or [])} edges"
          f" ({cm.get('cmap')}); {len(_state.get('cids') or [])} concept vectors")
    watch_concept_map()
    build_bm25_index()

    class DualStackServer(ThreadingHTTPServer):
        address_family = __import__("socket").AF_INET6

        def server_bind(self):
            import socket as _s

            # IPV6_V6ONLY is platform-specific; use the numeric fallback (26)
            v6only = getattr(_s, "IPV6_V6ONLY", 26)
            self.socket.setsockopt(_s.IPPROTO_IPV6, v6only, 0)
            super().server_bind()

    try:
        srv = DualStackServer(("::", args.port), Handler)
    except OSError:
        srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    srv.daemon_threads = True
    print(f"Jasper v2 on http://0.0.0.0:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()

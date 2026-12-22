#!/usr/bin/env python3
"""One plain-text reading file per source, for the concept-map workers.

Every source in the corpus gets a file a worker can read from top to bottom,
with markers it must cite:

  scanned volume   [[p 37 | book pp. 72-73]]   page_index from the OCR (0-based
                   sheet index, what the reader and the evidence table use),
                   then the printed/estimated book page numbers on that sheet
  clean-text ed.   [[s 0012]]                  a section of ~2,500 characters,
                   cut at a paragraph boundary

Writes <out>/texts/<book_id>.txt and <out>/catalog.json (id, author, title,
collection, chars, estimated tokens, number of citation units). Lines are
wrapped at paragraph boundaries and never exceed 1,800 characters, because
opencode's read tool truncates longer lines.
"""
from __future__ import annotations

import glob
import json
import re
import sys
import textwrap
from pathlib import Path

from paths import KG, REPO  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else KG
MAXLINE = 1800
SECTION = 2500


def wrap(text: str) -> list[str]:
    lines = []
    for para in text.split("\n"):
        para = para.rstrip()
        if not para:
            lines.append("")
            continue
        if len(para) <= MAXLINE:
            lines.append(para)
        else:
            lines.extend(textwrap.wrap(para, MAXLINE, break_long_words=True, break_on_hyphens=False))
    return lines


def est_tokens(chars: int) -> int:
    # measured on this corpus with a BPE tokenizer: archaic English with long-s
    # OCR noise runs ~3.4 characters per token; round up to be safe
    return int(chars / 3.3)


def main():
    reg = json.loads((REPO / "concept_maps" / "graph-ui" / "data" / "authors.json").read_text())
    who = {b: a for a in reg["authors"] for b in a["book_ids"]}
    texts = OUT / "texts"
    texts.mkdir(parents=True, exist_ok=True)
    cat = []
    scans = [("corpus", p) for p in sorted(glob.glob(str(REPO / "outputs/corpus/**/*.pages.jsonl"), recursive=True))]
    scans += [("full_set", p) for p in sorted(glob.glob(str(REPO / "outputs/full_set/*/*.pages.jsonl")))]
    for coll, pj in scans:
        pages = [json.loads(l) for l in open(pj, encoding="utf-8")]
        bid = pages[0]["book_id"]
        a = who.get(bid, {})
        out = [f"=== SOURCE {bid} | author: {a.get('name')} | collection: {coll} (scanned, OCR) | "
               f"{len(pages)} sheets ===", ""]
        units = 0
        for d in pages:
            bp = [x for x in (d.get("book_page_numbers") or []) if x is not None]
            bp_s = (f" | book pp. {bp[0]}-{bp[-1]}" if len(bp) > 1 else f" | book p. {bp[0]}") if bp else ""
            out.append(f"[[p {d['page_index']}{bp_s}]]")
            t = (d.get("text") or "").strip()
            out.extend(wrap(t) if t else ["(no text on this sheet)"])
            out.append("")
            units += 1
        body = "\n".join(out) + f"\n=== END OF SOURCE {bid} ===\n"
        (texts / f"{bid}.txt").write_text(body, encoding="utf-8")
        cat.append(dict(book_id=bid, collection=coll, kind="scan", author=a.get("name"),
                        author_key=a.get("key"), sex=a.get("sex"), chars=len(body),
                        tokens=est_tokens(len(body)), units=units, unit="page"))
    for t in sorted((REPO / "data" / "txt_books").glob("*.txt")):
        bid = t.stem
        a = who.get(bid, {})
        raw = t.read_text(encoding="utf-8")
        paras = re.split(r"\n\s*\n", raw)
        out = [f"=== SOURCE {bid} | author: {a.get('name')} | collection: txt_books (clean transcription) ===", ""]
        sec, buf, size = 0, [], 0
        def flush():
            nonlocal sec, buf, size
            if not buf:
                return
            out.append(f"[[s {sec:04d}]]")
            for p in buf:
                out.extend(wrap(p.strip("\n")))
                out.append("")
            sec += 1; buf = []; size = 0
        for p in paras:
            buf.append(p); size += len(p)
            if size >= SECTION:
                flush()
        flush()
        body = "\n".join(out) + f"\n=== END OF SOURCE {bid} ===\n"
        (texts / f"{bid}.txt").write_text(body, encoding="utf-8")
        cat.append(dict(book_id=bid, collection="txt_books", kind="text", author=a.get("name"),
                        author_key=a.get("key"), sex=a.get("sex"), chars=len(body),
                        tokens=est_tokens(len(body)), units=sec, unit="section"))
    (OUT / "catalog.json").write_text(json.dumps(cat, ensure_ascii=False, indent=1), encoding="utf-8")
    toks = sorted((c["tokens"] for c in cat), reverse=True)
    print(f"{len(cat)} sources, {sum(toks):,} est. tokens; largest {toks[:5]}; "
          f">700k: {sum(t > 700_000 for t in toks)}  >400k: {sum(t > 400_000 for t in toks)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Assemble the BMoral corpus as a Hugging Face dataset repository.

Everything needed to never run the OCR again goes in, compressed as far as it
will go without losing a bit that matters:

  catalog/       one row per source (197), author registry, PDF manifest
  text/          page text of the 129 scanned volumes, block geometry, the 68
                 clean-text editions — Parquet, zstd level 22
  ocr/           the exact OCR outputs (.pages.jsonl, .json, _model.json, .md,
                 figure crops), byte for byte, in xz -9e archives
  ocr_layout_vis/ the 27,698 layout visualisations, re-encoded with jpegtran
                 (optimised Huffman + progressive): pixel-identical, ~20% smaller
  pdf/           every source PDF, byte-exact, zstd --ultra -22 --long=27
  concept_map_v1/ the first agent-built map (202 concepts): tables + the
                 whole tree of agent artefacts (raw, merged, verified, reports)
  atlas/         the final concept atlas (round 6 of the rebuild): the whole
                 atlas.json, Parquet tables, SKOS/JSON-LD, every round's record
  embeddings/    the Jasper passage and concept indexes
  analysis/      the paper's computed data and figures
  prompts/       every prompt the agents were given: templates, agent
                 definitions, the messages of each wave, the filled-in instructions
  engine/        the code repository at the commit the dataset was built from
  provenance/    plans, pipeline logs, code snapshot, the models that were used
  MANIFEST.parquet  every original file: path, bytes, sha256, where it went

Stages are idempotent: each skips work whose output already exists, so a run
that was interrupted resumes. Usage:

    python tools/build_hf_dataset.py [stage ...]      # default: all stages
    python tools/build_hf_dataset.py verify-vis       # decode-compare every image

The staging folder is $BMORAL_HF_STAGE (default: <checkout>-hf beside the repository).
Deliberately excluded: data/atlas_chat (user accounts, password hashes, users'
own API keys and private chats), test OCR runs, .rigor-trash, and public model
weights (recorded by id in provenance/models.json instead).
"""
from __future__ import annotations

import glob
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STAGE = Path(os.environ.get("BMORAL_HF_STAGE") or REPO.parent / f"{REPO.name}-hf")
WORKERS = int(os.environ.get("BMORAL_HF_WORKERS", "12"))
SHARD_BYTES = int(os.environ.get("BMORAL_HF_SHARD", str(4 * 1024**3)))  # 4 GiB tar shards

CM = REPO / "concept_maps"
V1 = REPO / "concept_maps"   # the retired v1 concept map
OUT = REPO / "outputs"
DATA = REPO / "data"
KG2 = Path(os.environ.get("BMORAL_KG2") or REPO.parent / f"{REPO.name}-kg2")   # the concept-atlas rebuild


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sha256_file(p: Path, bufsize=8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def run(cmd, **kw):
    log("$", cmd if isinstance(cmd, str) else " ".join(map(str, cmd)))
    subprocess.run(cmd, check=True, **kw)


def tar_xz(dest: Path, root: Path, members: list[str]):
    """Deterministic tar (sorted, no owner, fixed mtime) piped into xz -9e."""
    if dest.exists():
        log("skip (exists)", dest.relative_to(STAGE))
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    lst = tmp.with_suffix(".list")
    lst.write_text("\0".join(sorted(members)) + "\0", encoding="utf-8")
    run(f"tar -C {sh(root)} --null -T {sh(lst)} --sort=name --owner=0 --group=0 "
        f"--numeric-owner --mtime='2026-12-12 00:00:00' -cf - "
        f"| xz -9e -T{WORKERS} > {sh(tmp)}", shell=True)
    lst.unlink()
    tmp.rename(dest)
    log("wrote", dest.relative_to(STAGE), f"{dest.stat().st_size/1e6:.1f} MB")


def sh(p) -> str:
    return "'" + str(p).replace("'", "'\\''") + "'"


def write_parquet(df, dest: Path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    dest.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(table, dest, compression="zstd", compression_level=22,
                   row_group_size=4096, use_dictionary=True)
    log("wrote", dest.relative_to(STAGE), f"{len(df)} rows", f"{dest.stat().st_size/1e6:.2f} MB")


# ───────────────────────────────────────────────────────────── sources ──

def scanned_volumes():
    """The 129 OCR'd volumes: (collection, book_dir, pages_jsonl)."""
    out = []
    for p in sorted(glob.glob(str(OUT / "corpus" / "**" / "*.pages.jsonl"), recursive=True)):
        out.append(("corpus", Path(p).parent, Path(p)))
    for p in sorted(glob.glob(str(OUT / "full_set" / "*" / "*.pages.jsonl"))):
        out.append(("full_set", Path(p).parent, Path(p)))
    return out


def pdf_repo_path(src: str) -> str:
    """Absolute source PDF path → its path inside the dataset."""
    s = Path(src)
    rel = s.relative_to(DATA)
    if rel.parts[0] == "BMoral_pdf_collection":
        return str(Path("pdf/corpus", *rel.parts[1:])) + ".zst"
    if rel.parts[0] == "full_set_pdfs":
        return str(Path("pdf/full_set", *rel.parts[2:])) + ".zst"   # drop the inner pdf/
    raise ValueError(f"unexpected PDF location {src}")


def all_pdfs():
    """(original, repo_path) for every unique PDF; HQ variants kept separately."""
    pairs, seen = [], {}
    for p in sorted((DATA / "BMoral_pdf_collection").rglob("*.pdf")):
        pairs.append((p, pdf_repo_path(str(p))))
    for p in sorted((DATA / "full_set_pdfs").rglob("*.pdf")):
        pairs.append((p, pdf_repo_path(str(p))))
    # data/drive_pdfs is an earlier partial download of the full set. 27 of its
    # files are byte-identical to full_set_pdfs; 10 are the same scans (same
    # pages, same pixel dimensions) saved at a higher JPEG quality. Keep those.
    hashes = {}
    for p, _ in pairs:
        if p.parent.name == "pdf" and "full_set_pdfs" in str(p):
            hashes[p.name] = p
    for p in sorted((DATA / "drive_pdfs" / "collection" / "pdf").glob("*.pdf")):
        twin = hashes.get(p.name)
        if twin is not None and p.stat().st_size == twin.stat().st_size and sha256_file(p) == sha256_file(twin):
            continue
        pairs.append((p, f"pdf/full_set_hq_variants/{p.name}.zst"))
    return pairs


# ───────────────────────────────────────────────────────────── stages ──

def stage_catalog():
    import pandas as pd
    dest = STAGE / "catalog" / "books.parquet"
    if dest.exists():
        log("skip catalog"); return
    reg = json.loads((CM / "graph-ui" / "data" / "authors.json").read_text(encoding="utf-8"))
    by_book = {}
    for a in reg["authors"]:
        for b in a["book_ids"]:
            by_book[b] = a

    def group(sex):
        s = str(sex or "U").upper()
        return "women" if s.startswith("F") else "joint" if "&" in s else "men" if s.startswith("M") else "unattributed"

    rows = []
    for coll, bdir, pj in scanned_volumes():
        n_pages = n_words = n_chars = 0
        first = None
        with open(pj, encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                first = first or d
                n_pages += 1
                n_chars += len(d.get("text") or "")
                n_words += sum(len(b.get("words") or []) for b in d.get("blocks") or [])
        bid = first["book_id"]
        a = by_book.get(bid, {})
        m = re.match(r"^[A-Za-z\-]+_(\d{4})", bid)
        rows.append(dict(
            book_id=bid, collection=coll, kind="scan",
            title=first.get("book_title") or bid,
            author_key=a.get("key"), author=a.get("name"), author_sex=a.get("sex"),
            author_group=group(a.get("sex")), author_born=a.get("born"), author_died=a.get("died"),
            year=int(m.group(1)) if m else (a.get("first_year") if a.get("books") == 1 else None),
            pages=n_pages, ocr_words=n_words, text_chars=n_chars,
            sheet_mode=first.get("book_sheet_mode"),
            pdf=pdf_repo_path(first["source"]),
            ocr_archive=f"ocr/{coll}.tar.xz",
            ocr_member=str(pj.relative_to(OUT / coll)),
        ))
    for t in sorted((DATA / "txt_books").glob("*.txt")):
        bid = t.stem
        a = by_book.get(bid, {})
        head = t.read_text(encoding="utf-8", errors="replace")
        title = re.search(r"^Title:\s*(.+)$", head[:2000], re.M)
        m = re.match(r"^[A-Za-z\-]+_(\d{4})", bid)
        rows.append(dict(
            book_id=bid, collection="txt_books", kind="text",
            title=title.group(1).strip() if title else bid,
            author_key=a.get("key"), author=a.get("name"), author_sex=a.get("sex"),
            author_group=group(a.get("sex")), author_born=a.get("born"), author_died=a.get("died"),
            year=int(m.group(1)) if m else None,
            pages=None, ocr_words=None, text_chars=len(head),
            sheet_mode=None, pdf=None, ocr_archive=None, ocr_member=None,
        ))
    df = pd.DataFrame(rows)
    write_parquet(df, dest)
    shutil.copy2(DATA / "authors.csv", STAGE / "catalog" / "authors.csv")
    shutil.copy2(DATA / "MANIFEST.csv", STAGE / "catalog" / "pdf_collection_manifest.csv")
    (STAGE / "catalog" / "author_registry.json").write_text(
        json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    log("catalog:", df.groupby("collection").size().to_dict())


def stage_text():
    import pandas as pd
    pages_dest = STAGE / "text" / "pages.parquet"
    blocks_dest = STAGE / "text" / "blocks.parquet"
    if not pages_dest.exists() or not blocks_dest.exists():
        prow, brow = [], []
        for coll, bdir, pj in scanned_volumes():
            with open(pj, encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    blocks = d.get("blocks") or []
                    sp = d.get("sheet_pages") or []
                    prow.append(dict(
                        book_id=d["book_id"], collection=coll,
                        page_index=d.get("page_index"), page_number=d.get("page_number"),
                        total_pages=d.get("total_pages"),
                        book_page_numbers=[int(x) for x in (d.get("book_page_numbers") or []) if x is not None],
                        printed_page_numbers=[str(s.get("printed_page_number")) for s in sp
                                              if s.get("printed_page_number") is not None],
                        sheet_layout=d.get("sheet_layout"),
                        header=json.dumps(d.get("header"), ensure_ascii=False) if d.get("header") else None,
                        footer=json.dumps(d.get("footer"), ensure_ascii=False) if d.get("footer") else None,
                        text=d.get("text") or "",
                        n_blocks=len(blocks),
                        n_words=sum(len(b.get("words") or []) for b in blocks),
                        page_width_pts=(d.get("page_rect_pts") or {}).get("x1"),
                        page_height_pts=(d.get("page_rect_pts") or {}).get("y1"),
                    ))
                    for b in blocks:
                        brow.append(dict(
                            book_id=d["book_id"], page_index=d.get("page_index"),
                            block_id=b.get("id"), label=b.get("label"), zone=b.get("zone"),
                            sheet_half=b.get("sheet_half"),
                            bbox_pts=[float(x) for x in (b.get("bbox_pts") or [])],
                            text=b.get("text") or "",
                            n_words=len(b.get("words") or []),
                            word_coverage=b.get("word_coverage"),
                        ))
        write_parquet(pd.DataFrame(prow), pages_dest)
        write_parquet(pd.DataFrame(brow), blocks_dest)
    txt_dest = STAGE / "text" / "txt_books.parquet"
    if not txt_dest.exists():
        rows = []
        for t in sorted((DATA / "txt_books").glob("*.txt")):
            s = t.read_text(encoding="utf-8")
            rows.append(dict(book_id=t.stem, filename=t.name, text=s, chars=len(s)))
        write_parquet(pd.DataFrame(rows), txt_dest)


def stage_ocr():
    """Byte-exact OCR outputs; layout_vis images go to their own stage."""
    for coll in ("corpus", "full_set"):
        root = OUT / coll
        members = [str(p.relative_to(root)) for p in root.rglob("*")
                   if p.is_file() and "layout_vis" not in p.parts]
        tar_xz(STAGE / "ocr" / f"{coll}.tar.xz", root, members)


def _reencode(args):
    src, dst = args
    dst = Path(dst)
    if dst.exists() and dst.stat().st_size > 0:
        return 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part")
    with open(tmp, "wb") as f:
        subprocess.run(["jpegtran", "-copy", "all", "-optimize", "-progressive", str(src)],
                       stdout=f, check=True)
    # never keep a re-encode that came out larger
    if tmp.stat().st_size >= Path(src).stat().st_size:
        shutil.copy2(src, tmp)
    tmp.rename(dst)
    return 1


def vis_files():
    out = []
    for coll in ("corpus", "full_set"):
        root = OUT / coll
        for p in sorted(root.rglob("*.jpg")):
            if "layout_vis" in p.parts:
                out.append((coll, p, p.relative_to(root)))
    return out


def stage_vis():
    work = STAGE / "_work" / "layout_vis"
    files = vis_files()
    log(f"layout_vis: {len(files)} images")
    jobs = [(str(p), str(work / coll / rel)) for coll, p, rel in files]
    with ProcessPoolExecutor(WORKERS) as ex:
        n = sum(ex.map(_reencode, jobs, chunksize=64))
    log(f"re-encoded {n} new images")
    # shard into plain tars (JPEG does not compress further); one tar per
    # collection-part, books kept whole within a shard
    for coll in ("corpus", "full_set"):
        croot = work / coll
        books = {}
        for p in sorted(croot.rglob("*.jpg")):
            key = p.relative_to(croot).parts[0]
            books.setdefault(key, []).append(p)
        shard, size, idx = [], 0, 0
        def flush():
            nonlocal shard, size, idx
            if not shard:
                return
            dest = STAGE / "ocr_layout_vis" / f"{coll}-{idx:02d}.tar"
            if not dest.exists():
                lst = STAGE / "_work" / f"{coll}-{idx:02d}.list"
                lst.write_text("\0".join(str(p.relative_to(croot)) for p in shard) + "\0", encoding="utf-8")
                dest.parent.mkdir(parents=True, exist_ok=True)
                run(f"tar -C {sh(croot)} --null -T {sh(lst)} --sort=name --owner=0 --group=0 "
                    f"--numeric-owner --mtime='2026-12-12 00:00:00' -cf {sh(dest)}.part && "
                    f"mv {sh(dest)}.part {sh(dest)}", shell=True)
            idx += 1; shard = []; size = 0
        for key in sorted(books):
            bsize = sum(p.stat().st_size for p in books[key])
            if shard and size + bsize > SHARD_BYTES:
                flush()
            shard.extend(books[key]); size += bsize
        flush()


def _cmp_pixels(args):
    from PIL import Image
    import numpy as np
    a, b = args
    x = np.asarray(Image.open(a)); y = np.asarray(Image.open(b))
    return a if (x.shape != y.shape or not (x == y).all()) else None


def stage_verify_vis():
    work = STAGE / "_work" / "layout_vis"
    pairs = [(str(p), str(work / coll / rel)) for coll, p, rel in vis_files()]
    with ProcessPoolExecutor(WORKERS) as ex:
        bad = [r for r in ex.map(_cmp_pixels, pairs, chunksize=32) if r]
    log(f"verify-vis: {len(pairs) - len(bad)}/{len(pairs)} pixel-identical")
    (STAGE / "_work" / "verify_vis.json").write_text(json.dumps(
        {"checked": len(pairs), "identical": len(pairs) - len(bad), "mismatch": bad}, indent=1))
    if bad:
        sys.exit(f"{len(bad)} images differ after re-encoding")


def _zst(args):
    src, dst = args
    dst = Path(dst)
    if dst.exists():
        return 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(dst) + ".part"
    subprocess.run(["zstd", "-q", "--ultra", "-22", "--long=27", "-T1", "-f", str(src), "-o", tmp], check=True)
    os.rename(tmp, dst)
    return 1


def stage_pdf():
    pairs = all_pdfs()
    log(f"pdf: {len(pairs)} files")
    jobs = [(str(p), str(STAGE / rp)) for p, rp in pairs]
    jobs.sort(key=lambda j: -Path(j[0]).stat().st_size)    # biggest first
    with ThreadPoolExecutor(WORKERS) as ex:
        n = sum(ex.map(_zst, jobs))
    log(f"compressed {n} new PDFs")


def stage_conceptmap():
    import pandas as pd
    d = STAGE / "concept_map_v1"
    d.mkdir(parents=True, exist_ok=True)
    nodes, edges = [], []
    with open(V1 / "final" / "concept_graph.jsonl", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            (nodes if r.get("type") == "node" else edges).append(r)
    if not (d / "concepts.parquet").exists():
        cn = pd.DataFrame([dict(
            concept_id=r["id"], label=r.get("label"), category=r.get("category") or [],
            importance=r.get("importance"), book_count=r.get("book_count"),
            evidence_count=r.get("evidence_count"), aliases=r.get("aliases") or [],
            definition=r.get("definition"),
            extra=json.dumps({k: v for k, v in r.items() if k not in (
                "type", "id", "label", "category", "importance", "book_count",
                "evidence_count", "aliases", "definition")}, ensure_ascii=False),
        ) for r in nodes])
        write_parquet(cn, d / "concepts.parquet")
        keys = sorted({k for r in edges for k in r})
        log("edge keys:", keys)
        write_parquet(pd.DataFrame([{k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                                     for k, v in r.items()} for r in edges]), d / "relations.parquet")
        ev = [json.loads(l) for l in open(V1 / "final" / "inverted_index.jsonl", encoding="utf-8")]
        for e in ev:
            e["bbox_pts"] = json.dumps(e.get("bbox_pts")) if e.get("bbox_pts") is not None else None
        write_parquet(pd.DataFrame(ev), d / "evidence.parquet")
        q = json.loads((V1 / "final" / "query_concept_map.json").read_text(encoding="utf-8"))
        write_parquet(pd.DataFrame([dict(query_id=k, query_text=v.get("query_text"),
                                         payload=json.dumps(v, ensure_ascii=False)) for k, v in q.items()]),
                      d / "queries.parquet")
        shutil.copy2(V1 / "final" / "category_tree.json", d / "category_tree.json")
    # every agent artefact behind the map, minus the UI code (which is in git)
    members = [str(p.relative_to(REPO)) for p in V1.rglob("*") if p.is_file()]
    gd = CM / "graph-ui" / "data"
    members += [str((gd / n).relative_to(REPO)) for n in ("graph-data.json", "authors.json")]
    tar_xz(d / "agent_artifacts.tar.xz", REPO, members)


def _atlas_rows(rows: list[dict]) -> list[dict]:
    """Make atlas records Parquet-safe without losing anything.

    Per column: lists of strings stay native lists; any other list or dict is
    stored as JSON text; scalars that mix strings with numbers become strings.
    """
    cols = sorted({k for r in rows for k in r})
    kind = {}
    for c in cols:
        vals = [r[c] for r in rows if r.get(c) is not None]
        if any(isinstance(v, dict) for v in vals) or any(
                isinstance(v, list) and not all(isinstance(x, str) for x in v) for v in vals):
            kind[c] = "json"
        elif any(isinstance(v, list) for v in vals):
            kind[c] = "json" if not all(isinstance(v, list) for v in vals) else "strlist"
        elif any(isinstance(v, str) for v in vals) and any(not isinstance(v, str) for v in vals):
            kind[c] = "str"
        else:
            kind[c] = "plain"
    out = []
    for r in rows:
        o = {}
        for c in cols:
            v = r.get(c)
            if v is None:
                o[c] = None
            elif kind[c] == "json":
                o[c] = json.dumps(v, ensure_ascii=False)
            elif kind[c] == "str":
                o[c] = str(v)
            else:
                o[c] = v
        out.append(o)
    return out


def stage_atlas():
    """The final concept atlas (round 6 of the rebuild over all 197 sources).

    atlas.json whole (zstd), the same content as browsable Parquet tables, the
    SKOS / Web Annotation exports, and the atlas and council record of every round.
    """
    import pandas as pd
    d = STAGE / "atlas"
    d.mkdir(parents=True, exist_ok=True)
    src = KG2 / "atlas" / "atlas.json"
    if not (d / "atlas.json.zst").exists():
        run(["zstd", "-q", "-T0", "--ultra", "-22", "--long=27", "-o", str(d / "atlas.json.zst"), str(src)])
    for n in ("concept-atlas.skos.jsonld.gz", "concept-atlas.evidence.jsonld.gz"):
        if not (d / n).exists():
            shutil.copy2(KG2 / "atlas" / n, d / n)
    for r in sorted((KG2 / "maps").glob("r[0-9]*")):
        for name, dest in (("atlas.json", d / "rounds" / f"{r.name}.json.zst"),
                           ("council.jsonl", d / "council" / f"{r.name}.jsonl.zst")):
            if (r / name).exists() and not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                run(["zstd", "-q", "-T0", "--ultra", "-22", "--long=27", "-o", str(dest), str(r / name)])
    if (d / "concepts.parquet").exists():
        log("skip atlas tables"); return
    a = json.loads(src.read_text(encoding="utf-8"))

    def counts(groups):
        g = groups or {}
        return {f"sources_{k}": g.get(k, 0) for k in ("women", "men", "joint", "unattributed")}

    def span(years):
        y = years or [None, None]
        return {"year_first": y[0], "year_last": y[-1]}

    concepts, c_att = [], []
    for c in a["concepts"]:
        concepts.append({**{k: v for k, v in c.items() if k not in ("attestations", "groups", "years")},
                         **counts(c.get("groups")), **span(c.get("years")),
                         "n_attestations": len(c.get("attestations") or [])})
        c_att += [{"concept_id": c["id"], **t} for t in c.get("attestations") or []]
    relations, r_att = [], []
    for r in a["relations"]:
        relations.append({**{k: v for k, v in r.items() if k not in ("attestations", "groups", "years")},
                          **counts(r.get("groups")), **span(r.get("years")),
                          "n_attestations": len(r.get("attestations") or [])})
        r_att += [{"relation_id": r["id"], "source": r["source"], "type": r["type"], "target": r["target"],
                   **{("source_id" if k == "source_id" else k): v for k, v in t.items()}}
                  for t in r.get("attestations") or []]
    coverage = [{"source_id": s, "seq": i, **u} for s, units in a["coverage"].items()
                for i, u in enumerate(units)]
    tables = {"concepts": concepts, "concept_attestations": c_att, "relations": relations,
              "relation_attestations": r_att, "claims": a["claims"], "citations": a["citations"],
              "comments": a["comments"], "sources": a["sources"], "works": a["works"],
              "authors": a["authors"], "coverage": coverage}
    for name, rows in tables.items():
        write_parquet(pd.DataFrame(_atlas_rows(rows)), d / f"{name}.parquet")
    (d / "taxonomy.json").write_text(json.dumps(a["taxonomy"], ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"meta": a["meta"], "metrics": a["metrics"]},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
    # the manifest predates the atlas: add its originals if missing
    man = STAGE / "MANIFEST.parquet"
    if man.exists():
        df = pd.read_parquet(man)
        have = set(df["original_path"])
        where = {KG2 / "atlas" / "atlas.json": "atlas/atlas.json.zst (zstd, byte-exact)"}
        for n in ("concept-atlas.skos.jsonld.gz", "concept-atlas.evidence.jsonld.gz"):
            where[KG2 / "atlas" / n] = f"atlas/{n}"
        for r in sorted((KG2 / "maps").glob("r[0-9]*")):
            where[r / "atlas.json"] = f"atlas/rounds/{r.name}.json.zst (zstd, byte-exact)"
            where[r / "council.jsonl"] = f"atlas/council/{r.name}.jsonl.zst (zstd, byte-exact)"
        rel = {p: f"{KG2.name}/{p.relative_to(KG2)}" for p in where}
        new = [p for p in where if p.exists() and rel[p] not in have]
        if new:
            rows = [(rel[p], p.stat().st_size, sha256_file(p)) for p in new]
            add = pd.DataFrame(rows, columns=["original_path", "bytes", "sha256"])
            add["location"] = [where[p] for p in new]
            write_parquet(pd.concat([df, add], ignore_index=True), man)


def stage_embeddings():
    for name in ("jasper_index_v2", "jasper_index"):
        src = REPO / "models" / name
        dst = STAGE / "embeddings" / name
        dst.mkdir(parents=True, exist_ok=True)
        for p in sorted(src.iterdir()):
            out = dst / (p.name + (".zst" if p.suffix == ".npy" else ".xz"))
            if out.exists():
                continue
            if p.suffix == ".npy":
                run(["zstd", "-q", "--ultra", "-22", "--long=27", f"-T{WORKERS}", "-f", str(p), "-o", str(out)])
            else:
                run(f"xz -9e -T{WORKERS} -c {sh(p)} > {sh(out)}.part && mv {sh(out)}.part {sh(out)}", shell=True)


def stage_analysis():
    keep = []
    for p in (REPO / "paper").rglob("*"):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        if p.suffix in (".aux", ".fls", ".fdb_latexmk", ".log", ".out", ".blg"):
            continue
        keep.append(str(p.relative_to(REPO)))
    tar_xz(STAGE / "analysis" / "paper.tar.xz", REPO, keep)


# Not published: the chat service's request log (visitors' session ids) and a package-install log.
UNPUBLISHED = {"log/atlas_chat.log", "log/uv-install.log"}


def plans_and_logs() -> list[str]:
    return [r for base in ("plans", "log") for p in (REPO / base).rglob("*")
            if p.is_file() and (r := str(p.relative_to(REPO))) not in UNPUBLISHED]


def stage_provenance():
    d = STAGE / "provenance"
    d.mkdir(parents=True, exist_ok=True)
    tar_xz(d / "plans_and_logs.tar.xz", REPO,
           plans_and_logs()
           + [str(p.relative_to(REPO)) for p in (DATA / "drive_pdfs" / "collection" / "para_segment_sample").glob("*.txt")])
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    code = d / f"code-{head}.tar.xz"
    if not code.exists():
        run(f"git -C {sh(REPO)} archive --format=tar --prefix=BMoral/ HEAD -- tools scripts log "
            f"'concept_maps/graph-ui' pyproject.toml README.md | xz -9e -T{WORKERS} > {sh(code)}.part "
            f"&& mv {sh(code)}.part {sh(code)}", shell=True)
    (d / "models.json").write_text(json.dumps({
        "note": "Public weights used to build this corpus. Not re-uploaded: fetch by id.",
        "ocr_layout_and_text": {"id": "zai-org/GLM-OCR", "local": "models/GLM-OCR",
                                "served_by": "vLLM, see engine/scripts/run_ocr.sh"},
        "word_geometry": {"library": "python-doctr",
                          "weights": sorted(p.name for p in (REPO / "models" / "doctr").rglob("*.pt")),
                          "config": "crnn_mobilenet_v3_small recognition + fast_base detection, see tools/word_map.py"},
        "easyocr": sorted(p.name for p in (REPO / "models" / "easyocr").glob("*.pth")),
        "embeddings": {"id": "infgrad/Jasper-Token-Compression-600M",
                       "indexes": "embeddings/jasper_index_v2 (90,975 passages), embeddings/jasper_index (v1 + concept vectors)"},
    }, indent=1), encoding="utf-8")


def stage_prompts():
    """prompts/ of the repository, plus every filled-in INSTRUCTIONS.md as one table."""
    d = STAGE / "prompts"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(REPO / "prompts", d)
    run([sys.executable, REPO / "scripts" / "export_prompts.py", "rendered", d / "rendered.parquet"])


def stage_engine():
    """The committed code (git archive of HEAD), as plain files."""
    d = STAGE / "engine"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    run(f"git -C {sh(REPO)} archive --format=tar HEAD | tar -x -C {sh(d)}", shell=True)
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    (d / "COMMIT").write_text(head.stdout, encoding="utf-8")


def _hash_row(p):
    p = Path(p)
    return str(p.relative_to(REPO)), p.stat().st_size, sha256_file(p)


def stage_manifest():
    """Every original file that went in, with its checksum and where it lives now."""
    import pandas as pd
    dest = STAGE / "MANIFEST.parquet"
    if dest.exists():
        log("skip manifest"); return
    where = {}
    for coll in ("corpus", "full_set"):
        for p in (OUT / coll).rglob("*"):
            if p.is_file():
                where[p] = (f"ocr_layout_vis/{coll}-*.tar (jpegtran, pixel-identical)"
                            if "layout_vis" in p.parts else f"ocr/{coll}.tar.xz")
    for p, rp in all_pdfs():
        where[p] = rp + " (zstd, byte-exact)"
    for p in (DATA / "txt_books").glob("*.txt"):
        where[p] = "text/txt_books.parquet"
    for p in V1.rglob("*"):
        if p.is_file():
            where[p] = "concept_map_v1/agent_artifacts.tar.xz"
    for name in ("jasper_index_v2", "jasper_index"):
        for p in (REPO / "models" / name).iterdir():
            where[p] = f"embeddings/{name}/"
    for p in (REPO / "paper").rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            where.setdefault(p, "analysis/paper.tar.xz")
    for r in plans_and_logs():
        where.setdefault(REPO / r, "provenance/plans_and_logs.tar.xz")
    files = sorted(where)
    log(f"manifest: hashing {len(files)} files")
    with ProcessPoolExecutor(WORKERS) as ex:
        rows = list(ex.map(_hash_row, files, chunksize=64))
    df = pd.DataFrame(rows, columns=["original_path", "bytes", "sha256"])
    df["location"] = [where[REPO / r] for r in df["original_path"]]
    write_parquet(df, dest)
    log(f"manifest: {len(df)} files, {df['bytes'].sum()/1e9:.2f} GB original")


def stage_card():
    """README.md (dataset card) written from what is actually in the stage."""
    import pandas as pd
    books = pd.read_parquet(STAGE / "catalog" / "books.parquet")
    man = pd.read_parquet(STAGE / "MANIFEST.parquet")
    vv = json.loads((STAGE / "_work" / "verify_vis.json").read_text())

    def size(rel):
        p = STAGE / rel
        n = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
        return f"{n/1e9:.2f} GB" if n > 1e9 else f"{n/1e6:.1f} MB"

    stage_files = [p for p in STAGE.rglob("*") if p.is_file() and "_work" not in p.parts
                   and p.name not in ("build.log",) and ".cache" not in p.parts]
    total = sum(p.stat().st_size for p in stage_files)
    orig = int(man["bytes"].sum())
    by = books.groupby("collection").agg(n=("book_id", "size"), pages=("pages", "sum")).to_dict("index")
    grp = books.groupby("author_group").size().to_dict()
    cm = {k: len(pd.read_parquet(STAGE / "concept_map_v1" / f"{k}.parquet"))
          for k in ("concepts", "relations", "evidence", "queries")}
    am = json.loads((STAGE / "atlas" / "meta.json").read_text())
    ac, amx = am["meta"]["counts"], am["metrics"]
    at = {k: len(pd.read_parquet(STAGE / "atlas" / f"{k}.parquet", columns=[]))
          for k in ("concept_attestations", "relation_attestations", "coverage")}
    n_rounds = len(list((STAGE / "atlas" / "rounds").glob("r*.json.zst")))
    n_vis_shards = len(list((STAGE / "ocr_layout_vis").glob("*.tar")))
    n_pdf = len(list((STAGE / "pdf").rglob("*.zst")))
    n_tasks = len(pd.read_parquet(STAGE / "prompts" / "rendered.parquet", columns=[]))
    snapshot = sorted((STAGE / "provenance").glob("code-*.tar.xz"))[-1].name[5:-7]
    configs = [("books", "catalog/books.parquet"), ("pages", "text/pages.parquet"),
               ("blocks", "text/blocks.parquet"), ("txt_books", "text/txt_books.parquet"),
               ("atlas_concepts", "atlas/concepts.parquet"),
               ("atlas_relations", "atlas/relations.parquet"),
               ("atlas_concept_attestations", "atlas/concept_attestations.parquet"),
               ("atlas_relation_attestations", "atlas/relation_attestations.parquet"),
               ("atlas_claims", "atlas/claims.parquet"),
               ("atlas_citations", "atlas/citations.parquet"),
               ("atlas_comments", "atlas/comments.parquet"),
               ("atlas_sources", "atlas/sources.parquet"),
               ("atlas_authors", "atlas/authors.parquet"),
               ("atlas_coverage", "atlas/coverage.parquet"),
               ("agent_prompts", "prompts/rendered.parquet"),
               ("concepts_v1", "concept_map_v1/concepts.parquet"),
               ("relations_v1", "concept_map_v1/relations.parquet"),
               ("evidence_v1", "concept_map_v1/evidence.parquet"),
               ("queries_v1", "concept_map_v1/queries.parquet"),
               ("manifest", "MANIFEST.parquet")]
    yaml = "\n".join(["---", "pretty_name: BMoral — British Moral Philosophy Corpus (1650–1823)",
                      "language:", "- en", "- la", "license: other",
                      "license_name: mixed-public-domain-and-modern-editions",
                      "tags:", "- ocr", "- historical-text", "- philosophy", "- knowledge-graph",
                      "- concept-map", "size_categories:", "- 10K<n<100K", "configs:"]
                     + [f"- config_name: {n}\n  data_files: {p}" for n, p in configs] + ["---", ""])
    body = f"""# BMoral — British Moral Philosophy Corpus, 1650–1823

Everything behind the Concept Atlas: the source scans, the finished OCR with
word-level geometry, the clean transcriptions, the final concept atlas and the
first concept map, the semantic index, the analyses, and the code and prompts that made them.
Assembled so that **nothing has to be OCR'd or recomputed again**.

| | |
|---|---|
| **Code** | [github.com/suchanadatta/Concept-Atlas](https://github.com/suchanadatta/Concept-Atlas); the same code is here in [`engine/`](engine/) |
| **Prompts** | [`prompts/`](prompts/): everything the DeepSeek agents that built the atlas were given |
| **Live demo** | [concept-atlas.shares.zrok.io](https://concept-atlas.shares.zrok.io) |

**{len(books)} sources** — {by['corpus']['n']} + {by['full_set']['n']} scanned volumes
({int(by['corpus']['pages'] + by['full_set']['pages']):,} page images) and
{by['txt_books']['n']} clean-text editions; {books['author'].nunique()} authors
(author groups: {", ".join(f"{k} {v}" for k, v in sorted(grp.items()))}).

{len(man):,} original files ({orig/1e9:.1f} GB) stored in {total/1e9:.1f} GB.

## Use it

**One table**, with the `datasets` library:

```python
from datasets import load_dataset
concepts = load_dataset("ShuvBan/bmoral-corpus", "atlas_concepts", split="train")
```

**The whole application**, with search, reader and concept map. Take the code from GitHub, or from
`engine/` here; it fetches the data it needs (about 1.7 GB) and checks it:

```bash
hf download ShuvBan/bmoral-corpus --repo-type dataset --include "engine/*" --local-dir bmoral
cd bmoral/engine
bash scripts/bootstrap.sh
bash scripts/start.sh          # http://localhost:8788
```

**Step by step**, each in its own guide:

1. [the dataset: download all or part of it](engine/docs/1-dataset.md)
2. [the OCR: run it on these PDFs or your own](engine/docs/2-ocr.md)
3. [the concept atlas: how DeepSeek agents built it, and how to rebuild it](engine/docs/3-concept-atlas.md)
4. [the application: run, configure and deploy it](engine/docs/4-running.md)

## Layout

| path | what | size |
|---|---|---|
| `catalog/books.parquet` | one row per source: id, collection, author, sex/group, life dates, year, pages, OCR words, where its PDF and OCR live | {size('catalog')} (folder) |
| `catalog/authors.csv`, `author_registry.json` | the author registry (sex, life dates) joined to every source | |
| `text/pages.parquet` | page text of every scanned sheet, page numbers, header/footer, word counts | {size('text/pages.parquet')} |
| `text/blocks.parquet` | every OCR layout block: label, zone, bbox in PDF points, text | {size('text/blocks.parquet')} |
| `text/txt_books.parquet` | the {by['txt_books']['n']} clean transcriptions, full text | {size('text/txt_books.parquet')} |
| `ocr/corpus.tar.xz`, `ocr/full_set.tar.xz` | **the exact OCR outputs**, byte for byte: `*.pages.jsonl` (blocks, word boxes, paragraphs, page numbers), `*.json`, `*_model.json`, `*.md`, figure crops | {size('ocr')} |
| `ocr_layout_vis/*.tar` | {vv['checked']:,} layout-detection visualisations in {n_vis_shards} shards | {size('ocr_layout_vis')} |
| `pdf/` | {n_pdf} source PDFs, byte-exact, each `zstd`-compressed | {size('pdf')} |
| `atlas/` | **the final concept atlas**: {ac['concepts']:,} concepts, {ac['relations']:,} relations, {ac['claims']:,} claims, {ac['citations']:,} citations, {ac['comments']:,} reader comments — see below | {size('atlas')} |
| `concept_map_v1/` | the first, agent-built concept map: {cm['concepts']} concepts, {cm['relations']} relations, {cm['evidence']:,} evidence paragraphs, {cm['queries']} research queries — tables plus `agent_artifacts.tar.xz`, every raw, merged, verified and audited file the 80 agents wrote | {size('concept_map_v1')} |
| `embeddings/` | Jasper passage index v2 (90,975 passages) and v1 with concept vectors | {size('embeddings')} |
| `analysis/paper.tar.xz` | the paper: every computed number, figure and analysis script | {size('analysis')} |
| `prompts/` | the agents' prompts: templates, agent definitions, the message of each of the {n_tasks:,} tasks, and `rendered.parquet` with the exact instructions each task was given | {size('prompts')} |
| `engine/` | the code: OCR pipeline, concept-atlas engine, search, application, guides (commit in `engine/COMMIT`) | {size('engine')} |
| `provenance/` | engineering plans, pipeline logs, an earlier snapshot of the code (`{snapshot}`, before the concept-atlas engine was added), the public models used | {size('provenance')} |
| `MANIFEST.parquet` | every original file: path, bytes, sha256, and where it is in this repo | {size('MANIFEST.parquet')} |

## The concept atlas (final)

`atlas/` is the final concept atlas: round {am['meta']['round']} of the rebuild that read all
{ac['sources']} sources ({ac['works']} works), built {am['meta']['built'][:10]} by the engine in [`engine/tools/kg2/`](engine/tools/kg2/).
The rebuild stopped at its cap of {n_rounds} rounds, before its own test for convergence was met; this last round
is the published map. [How it was made](engine/docs/3-concept-atlas.md).
It holds {ac['concepts']:,} concepts ({amx['concepts_multi_work']:,} attested in more than one work) and
{ac['relations']:,} typed relations of {len(amx['relation_types'])} types ({amx['relations_multi_work']:,} in more than one work).
Every concept and relation lists its attestations: the source that states it, where (page or
unit) and the verbatim quotation.

| file | what | rows |
|---|---|---|
| `atlas/atlas.json.zst` | the whole atlas as one JSON document, as the Concept Atlas site loads it | |
| `atlas/concepts.parquet` | concepts: label, kind, category, definition, senses, debate, aliases, parents, key authors, counts by author group, year span | {ac['concepts']:,} |
| `atlas/concept_attestations.parquet` | one row per concept per source: position, salience, units, definition in that source, quotations | {at['concept_attestations']:,} |
| `atlas/relations.parquet` | typed relations: source, type, target, weight, consensus, who endorses or rejects them | {ac['relations']:,} |
| `atlas/relation_attestations.parquet` | one row per relation per source: position, strength, confidence, explanation, quotations | {at['relation_attestations']:,} |
| `atlas/claims.parquet` | claims made in the sources, with their concepts, targets and quoted evidence | {ac['claims']:,} |
| `atlas/citations.parquet` | who cites, quotes or answers whom, with the quotation | {ac['citations']:,} |
| `atlas/comments.parquet` | the readers' comments that steered the council | {ac['comments']:,} |
| `atlas/sources.parquet`, `works.parquet`, `authors.parquet` | the sources as read, how they group into works, the authors with their concepts | {ac['sources']} / {ac['works']} / 37 |
| `atlas/coverage.parquet` | for each source, unit by unit, a gist and the concepts it holds | {at['coverage']:,} |
| `atlas/taxonomy.json`, `atlas/meta.json` | the category tree; build metadata and summary metrics | |
| `atlas/concept-atlas.skos.jsonld.gz` | the atlas as a SKOS concept scheme (JSON-LD) | |
| `atlas/concept-atlas.evidence.jsonld.gz` | its evidence as W3C Web Annotations (JSON-LD) | |
| `atlas/rounds/r1–r{n_rounds}.json.zst` | the atlas after every round (the last is the final map) | |
| `atlas/council/r1–r{n_rounds}.jsonl.zst` | the council's rulings in every round: merges, splits, senses, relations, with arguments and evidence | |

In the tables, lists of names are native lists; nested records (evidence, senses, positions)
are JSON text. Load one table with
`datasets.load_dataset("ShuvBan/bmoral-corpus", "atlas_concepts")`, or the whole atlas with
`json.loads(zstandard.ZstdDecompressor().decompress(open("atlas/atlas.json.zst","rb").read(), max_output_size=2**31))`
(or `zstd -d --long=27 atlas/atlas.json.zst`).

`concept_map_v1/` is the earlier, smaller map ({cm['concepts']} concepts) built from a subset of the
sources; it is kept as the graph the first experiments were run on.

## Compression, and what "lossless" means for each part

- **Text, tables:** Parquet with zstd level 22. The typed editions are stored as text with `\\n` line
  ends; 31 of the 68 files had `\\r\\n` in some or all lines. `fetch_data.py` restores 26 of those byte for byte; in the other
  five (Locke's correspondence) both kinds were mixed.
- **The atlas, its rounds and council records:** `zstd --ultra -22 --long=27`. Byte-exact.
- **OCR outputs:** deterministic tar, `xz -9e`. Byte-exact; check against `MANIFEST.parquet`.
- **PDFs:** each file `zstd --ultra -22 --long=27`. Byte-exact. Decompress with `zstd -d file.pdf.zst`.
- **Layout visualisations:** re-encoded with `jpegtran -optimize -progressive`, which
  rewrites the entropy coding only. **Every one of the {vv['checked']:,} images was decoded and compared
  with its original: {vv['identical']:,} are pixel-identical.** The sha256 in the manifest is of the original file.
- PDFs and JPEGs are already compressed; general-purpose compression gains ~7% on
  them, which is what was taken.

## Restoring the working tree

`engine/scripts/fetch_data.py` puts each part where the code expects it and checks it against
`MANIFEST.parquet`: `python scripts/fetch_data.py ocr texts atlas index model pdfs layout`.

The `pdf/corpus/<Author>/…` tree is `data/BMoral_pdf_collection/` in the code
repository and `pdf/full_set/` is `data/full_set_pdfs/pdf/`.
`pdf/full_set_hq_variants/` holds 10 of the full-set volumes as an earlier download
saved them: the same scans, page for page and pixel size for size, at a higher
JPEG quality. The OCR was run on the `pdf/full_set/` copies.

## Licence

Most sources were printed before 1800 and are in the public domain. Others are modern
scholarly editions (among them the Clarendon *Correspondence of John Locke*, from 1976; Broad's
2019 edition of Burnet's correspondence; the 1993 edition of Chudleigh), which remain under
their publishers' copyright. Nothing here grants a licence to those; check the edition before you
reuse or redistribute a source.
"""
    (STAGE / "README.md").write_text(yaml + body, encoding="utf-8")
    log("wrote README.md", f"{total/1e9:.2f} GB in stage, {orig/1e9:.2f} GB original")


STAGES = {
    "catalog": stage_catalog, "text": stage_text, "ocr": stage_ocr,
    "vis": stage_vis, "verify-vis": stage_verify_vis, "pdf": stage_pdf,
    "conceptmap": stage_conceptmap, "atlas": stage_atlas, "embeddings": stage_embeddings,
    "analysis": stage_analysis, "provenance": stage_provenance, "prompts": stage_prompts, "engine": stage_engine, "manifest": stage_manifest,
    "card": stage_card,
}

if __name__ == "__main__":
    want = sys.argv[1:] or list(STAGES)
    STAGE.mkdir(parents=True, exist_ok=True)
    for s in want:
        log(f"=== {s}")
        STAGES[s]()
    log("done:", " ".join(want))

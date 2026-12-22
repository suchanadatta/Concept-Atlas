#!/usr/bin/env python3
"""Download the dataset from Hugging Face and lay it out where the code expects it.

    python scripts/fetch_data.py                    # what the Concept Atlas needs
    python scripts/fetch_data.py ocr texts          # only these parts
    python scripts/fetch_data.py pdfs               # the source scans (6.2 GB)
    python scripts/fetch_data.py --list

Parts (download size -> where it goes):
  ocr      180 MB  -> outputs/corpus/, outputs/full_set/        the finished OCR
  texts     12 MB  -> data/txt_books/                           the 68 typed editions
  atlas     11 MB  -> $BMORAL_KG2/atlas/atlas.json              the final concept atlas
  index    293 MB  -> models/jasper_index_v2/, jasper_index/    the passage index
  model    1.2 GB  -> models/Jasper-Token-Compression-600M/     the embedding model
  pdfs     6.2 GB  -> data/BMoral_pdf_collection/, data/full_set_pdfs/pdf/
  layout  20.2 GB  -> outputs/*/.../layout_vis/                 layout-detection images
The default is ocr, texts, atlas, index and model.

Every restored file is checked against the sha256 in the dataset's
MANIFEST.parquet. A file that is already there and matches is kept; one that is
there and differs is left alone and reported, unless --force is given.

If the dataset asks for a login, run `hf auth login` or set HF_TOKEN.
"""
from __future__ import annotations

import argparse
import hashlib
import lzma
import os
import shutil
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
KG = Path(os.environ.get("BMORAL_KG2") or REPO.parent / f"{REPO.name}-kg2")
DATASET = os.environ.get("BMORAL_HF_REPO", "ShuvBan/bmoral-corpus")
DEFAULT = ["ocr", "texts", "atlas", "index", "model"]
PARTS = DEFAULT + ["pdfs", "layout"]
BUF = 8 << 20


class Restore:
    def __init__(self, force: bool, cache: Path | None):
        import pyarrow.parquet as pq
        self.force, self.cache = force, cache
        t = pq.read_table(self.get("MANIFEST.parquet"), columns=["original_path", "sha256"]).to_pydict()
        self.sha = dict(zip(t["original_path"], t["sha256"]))
        self.n = dict(written=0, kept=0, differs=0, bad=0)
        self.notes: list[str] = []

    def get(self, name: str) -> Path:
        from huggingface_hub import hf_hub_download
        return Path(hf_hub_download(DATASET, name, repo_type="dataset", cache_dir=self.cache))

    def put(self, rel: str, dest: Path, write, want: set[str] | None = None):
        """write(fileobj) produces the file; it replaces dest only when its sha256 is one of want."""
        want = want or {self.sha.get(rel)} - {None}
        if dest.exists() and not self.force:
            same = file_sha(dest) in want
            self.n["kept" if same else "differs"] += 1
            if not same:
                self.notes.append(f"kept your own copy, it differs from the dataset: {dest}")
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        with open(tmp, "wb") as f:
            write(f)
        if want and file_sha(tmp) not in want:
            tmp.unlink()
            self.n["bad"] += 1
            self.notes.append(f"CHECKSUM MISMATCH, not written: {rel}")
            return
        tmp.replace(dest)
        self.n["written"] += 1


def file_sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(BUF):
            h.update(b)
    return h.hexdigest()


def unzstd(src: Path):
    import zstandard

    def write(out):
        with open(src, "rb") as f:
            zstandard.ZstdDecompressor(max_window_size=2**31).copy_stream(f, out, read_size=BUF, write_size=BUF)
    return write


def unxz(src: Path):
    def write(out):
        with lzma.open(src) as f:
            shutil.copyfileobj(f, out, BUF)
    return write


def untar(r: Restore, archive: str, prefix: str):
    with tarfile.open(r.get(archive)) as tar:
        for m in tar:
            if m.isfile():
                rel = f"{prefix}/{m.name}"
                dest = (REPO / rel).resolve()
                if not dest.is_relative_to(REPO / prefix):
                    sys.exit(f"unsafe path in {archive}: {m.name}")
                r.put(rel, dest, lambda out, m=m: shutil.copyfileobj(tar.extractfile(m), out, BUF))


def ocr(r):
    for c in ("corpus", "full_set"):
        untar(r, f"ocr/{c}.tar.xz", f"outputs/{c}")


def layout(r):
    from huggingface_hub import HfApi
    for f in sorted(HfApi().list_repo_files(DATASET, repo_type="dataset")):
        if f.startswith("ocr_layout_vis/") and f.endswith(".tar"):
            coll = f.split("/")[1].rsplit("-", 1)[0]
            # re-encoded losslessly for the dataset, so the bytes differ from the manifest's originals
            with tarfile.open(r.get(f)) as tar:
                tar.extractall(REPO / "outputs" / coll, filter="data")
            print("  ", f, flush=True)


def texts(r):
    import pyarrow.parquet as pq
    t = pq.read_table(r.get("text/txt_books.parquet"), columns=["filename", "text"]).to_pylist()
    for row in t:
        rel = f"data/txt_books/{row['filename']}"
        want = {r.sha.get(rel)}
        # the table holds the text with \n line ends; some originals were \r\n, and five mixed both
        unix = row["text"].encode()
        dos = row["text"].replace("\n", "\r\n").encode()
        body = next((b for b in (unix, dos) if hashlib.sha256(b).hexdigest() in want), None)
        if body is None:
            body = unix
            want.add(hashlib.sha256(unix).hexdigest())
            r.notes.append(f"line ends unified, text unchanged: {rel}")
        r.put(rel, REPO / rel, lambda out, b=body: out.write(b), want)


def atlas(r):
    r.put("BMoral-kg2/atlas/atlas.json", KG / "atlas" / "atlas.json", unzstd(r.get("atlas/atlas.json.zst")))


def index(r):
    for rel in ("jasper_index_v2/embeddings.npy.zst", "jasper_index_v2/meta.jsonl.xz",
                "jasper_index/concepts.npy.zst", "jasper_index/concepts_meta.json.xz"):
        src = r.get(f"embeddings/{rel}")
        out = f"models/{rel.rsplit('.', 1)[0]}"
        r.put(out, REPO / out, (unzstd if rel.endswith(".zst") else unxz)(src))


def model(r):
    from huggingface_hub import snapshot_download
    snapshot_download("infgrad/Jasper-Token-Compression-600M",
                      local_dir=REPO / "models" / "Jasper-Token-Compression-600M",
                      allow_patterns=["*.json", "*.txt", "*.safetensors", "*.py", "*.md"])


def pdfs(r):
    where = {"pdf/corpus/": "data/BMoral_pdf_collection/", "pdf/full_set/": "data/full_set_pdfs/pdf/"}
    from huggingface_hub import HfApi
    jobs = [(f, new + f[len(old):-4]) for f in HfApi().list_repo_files(DATASET, repo_type="dataset")
            for old, new in where.items() if f.startswith(old) and f.endswith(".zst")]

    def one(job):
        f, rel = job
        r.put(rel, REPO / rel, unzstd(r.get(f)))
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, jobs))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parts", nargs="*", metavar="part", help=f"any of: {' '.join(PARTS)}")
    ap.add_argument("--force", action="store_true", help="replace files that differ from the dataset")
    ap.add_argument("--cache-dir", type=Path, help="where Hugging Face keeps the downloads")
    ap.add_argument("--list", action="store_true", help="print the parts and exit")
    a = ap.parse_args()
    if a.list:
        print(__doc__.split("Parts", 1)[1].split("The default", 1)[0].strip())
        return
    unknown = set(a.parts) - set(PARTS)
    if unknown:
        ap.error(f"unknown part: {', '.join(sorted(unknown))} (choose from {', '.join(PARTS)})")
    r = Restore(a.force, a.cache_dir)
    for p in a.parts or DEFAULT:
        print(f"== {p}", flush=True)
        globals()[p](r)
    print("\n" + ", ".join(f"{v} {k}" for k, v in r.n.items() if v or k == "written"))
    for n in r.notes:
        print(" -", n)
    sys.exit(1 if r.n["bad"] else 0)


if __name__ == "__main__":
    main()

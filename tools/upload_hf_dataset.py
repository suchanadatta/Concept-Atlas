#!/usr/bin/env python3
"""Upload the staged dataset to the Hugging Face repo, then verify it.

    python tools/upload_hf_dataset.py [--only DIR ...] [--verify]

Reads HF_TOKEN from the repo's .env (never printed). Skips the build's scratch
(_work/, *.part, build.log). --verify lists the repo and compares every file's
size with the stage, and the LFS sha256 where the Hub reports one.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STAGE = Path(os.environ.get("BMORAL_HF_STAGE") or REPO.parent / f"{REPO.name}-hf")
REPO_ID = os.environ.get("BMORAL_HF_REPO", "ShuvBan/bmoral-corpus")
IGNORE = ["_work/**", "**/*.part", "build.log", "**/.cache/**", ".cache/**", "**/*.list"]


def token():
    for line in (REPO / ".env").read_text().splitlines():
        if line.startswith("HF_TOKEN="):
            return line.split("=", 1)[1].strip()
    sys.exit("HF_TOKEN not in .env")


def sha256(p: Path):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    from huggingface_hub import HfApi
    api = HfApi(token=token())
    if not a.verify:
        allow = [f"{d.rstrip('/')}/**" if (STAGE / d).is_dir() else d for d in a.only] if a.only else None
        info = api.upload_folder(repo_id=REPO_ID, repo_type="dataset", folder_path=str(STAGE),
                                 allow_patterns=allow, ignore_patterns=IGNORE,
                                 commit_message=f"Add {' '.join(a.only) if a.only else 'all staged files'}")
        print("committed:", info)
    # verify: every staged file present on the Hub with the same size (and sha256 for LFS files)
    remote = {f.path: f for f in api.list_repo_tree(REPO_ID, repo_type="dataset", recursive=True, expand=True)
              if hasattr(f, "size")}
    local = [p for p in STAGE.rglob("*") if p.is_file() and "_work" not in p.parts and ".cache" not in p.parts
             and not p.name.endswith((".part", ".list")) and p.name != "build.log"]
    if a.only:
        local = [p for p in local if any(str(p.relative_to(STAGE)).startswith(d.rstrip("/")) for d in a.only)]
    bad, checked_sha = [], 0
    for p in local:
        rel = str(p.relative_to(STAGE))
        r = remote.get(rel)
        if r is None:
            bad.append(f"missing on hub: {rel}"); continue
        if r.size != p.stat().st_size:
            bad.append(f"size differs: {rel} local {p.stat().st_size} hub {r.size}"); continue
        lfs = getattr(r, "lfs", None)
        if lfs is not None and getattr(lfs, "sha256", None):
            checked_sha += 1
            if lfs.sha256 != sha256(p):
                bad.append(f"sha256 differs: {rel}")
    print(f"verify: {len(local)} staged files, {len(local) - len(bad)} match on the hub "
          f"({checked_sha} by sha256), {len(bad)} problems")
    for b in bad[:30]:
        print("  ", b)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

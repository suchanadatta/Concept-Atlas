#!/usr/bin/env python3
"""Lay out one swarm wave: a folder per task, and a task file per API key.

    python3 prepare_wave.py <wave_dir> --kind extract [--only ID ...] [--limit N]

Each task folder gets source.txt (the reading text, or one part of it),
INSTRUCTIONS.md, check.py and TASK.json; the worker writes ./out/. Sources are
spread over the Token Router keys longest-processing-time first, so every key
gets a similar number of tokens to read, and within a key the biggest go first.

Sources over SPLIT_TOKENS are cut into parts at unit boundaries (only Cudworth's
True Intellectual System, ~950k tokens, in this corpus): a 1M-token window has
to hold the text, the instructions and the worker's own output.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import live as live_providers  # noqa: E402
from check_extract import targets_text  # noqa: E402
from paths import KG, KG2, PROMPTS  # noqa: E402
PROVIDERS = live_providers()
MODEL = "deepseek/deepseek-v4.1-flash-1017-free"
SPLIT_TOKENS = 650_000
MARK = re.compile(r"^\[\[([ps]) (\d+)")


def slug(s: str) -> str:
    """A folder name. Ids can share their first 70 characters (a scan and its clean
    edition differ only by a trailing _0), so a long id keeps a short hash of the
    whole id: two sources never share a folder."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_")
    if len(base) <= 70:
        return base
    import hashlib
    return base[:61] + "-" + hashlib.sha1(s.encode()).hexdigest()[:8]


def split_text(text: str, parts: int):
    """Cut a reading text into `parts` pieces at unit markers, header repeated."""
    lines = text.split("\n")
    header = lines[0]
    starts = [i for i, l in enumerate(lines) if MARK.match(l)]
    end = next(i for i, l in enumerate(lines) if l.startswith("=== END OF SOURCE"))
    per = math.ceil(len(starts) / parts)
    out = []
    for k in range(parts):
        seg = starts[k * per:(k + 1) * per]
        if not seg:
            break
        a = seg[0]
        b = starts[(k + 1) * per] if (k + 1) * per < len(starts) else end
        first = MARK.match(lines[seg[0]]); last = MARK.match(lines[seg[-1]])
        rng = f"{first.group(1)} {first.group(2)}-{last.group(2)}"
        body = [header.replace(" ===", f" | PART {k + 1} of {parts}: units {rng} ==="), ""] + lines[a:b]
        body.append(lines[end].replace(" ===", f" (PART {k + 1} of {parts}) ==="))
        out.append(("\n".join(body) + "\n", rng))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wave_dir")
    ap.add_argument("--kind", default="extract")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--providers", type=int, default=len(PROVIDERS))
    args = ap.parse_args()

    wave = Path(args.wave_dir)
    (wave / "work").mkdir(parents=True, exist_ok=True)
    cat = json.loads((KG / "catalog.json").read_text())
    if args.only:
        cat = [c for c in cat if c["book_id"] in set(args.only)]
    cat.sort(key=lambda c: -c["tokens"])
    if args.limit:
        cat = cat[:args.limit]

    tasks = []
    for c in cat:
        text = (KG / "texts" / f"{c['book_id']}.txt").read_text(encoding="utf-8")
        parts = math.ceil(c["tokens"] / SPLIT_TOKENS)
        pieces = split_text(text, parts) if parts > 1 else [(text, None)]
        for k, (body, rng) in enumerate(pieces, 1):
            name = slug(c["book_id"]) + (f"__part{k}" if len(pieces) > 1 else "")
            wd = wave / "work" / name
            (wd / "out").mkdir(parents=True, exist_ok=True)
            (wd / "source.txt").write_text(body, encoding="utf-8")
            # the spec carries this source's own floors (same function the checker uses)
            (wd / "INSTRUCTIONS.md").write_text(
                (PROMPTS / f"{args.kind}.md").read_text().replace("{TARGETS}", targets_text(len(body) // 3)),
                encoding="utf-8")
            shutil.copy2(KG2 / "check_extract.py", wd / "check.py")
            units = [m.group(0)[2:] for m in (MARK.match(l) for l in body.split("\n")) if m]
            task = dict(source_id=c["book_id"], part=(f"{k}/{len(pieces)}" if len(pieces) > 1 else None),
                        units=rng, n_units=len(units), first_unit=units[0], last_unit=units[-1],
                        kind=c["kind"], author=c["author"], tokens=len(body) // 3)
            (wd / "TASK.json").write_text(json.dumps(task, ensure_ascii=False, indent=1), encoding="utf-8")
            part_s = f", part {k} of {len(pieces)} (units {rng})" if len(pieces) > 1 else ""
            msg = (f"Extract the concept map of source {c['book_id']}{part_s} — "
                   f"{'scanned volume, OCR text' if c['kind'] == 'scan' else 'clean transcription'}, "
                   f"{len(units)} units ({units[0]} to {units[-1]}), author: {c['author']}. "
                   f"The attached INSTRUCTIONS.md is your specification and the attached source.txt is the "
                   f"complete text (also in this folder). Read all of it, write ./out/work.json, "
                   f"concepts.jsonl, relations.jsonl, claims.jsonl, coverage.jsonl (and citations.jsonl), "
                   f"then run `python3 check.py .` and fix everything until it prints RESULT: PASS. "
                   f"End with the VERDICT line.")
            line = f"@@dir={wd}@@ @@attach={wd}/INSTRUCTIONS.md@@ @@attach={wd}/source.txt@@ {msg}"
            tasks.append((task["tokens"], name, line))

    provs = PROVIDERS[:args.providers]
    load = {p: 0 for p in provs}
    plan = {p: [] for p in provs}
    for tok, name, line in sorted(tasks, key=lambda t: -t[0]):
        p = min(load, key=load.get)
        load[p] += tok
        plan[p].append((tok, name, line))
    for p, items in plan.items():
        if items:
            (wave / f"tasks-{p}.txt").write_text("\n".join(l for _, _, l in items) + "\n", encoding="utf-8")
    (wave / "plan.json").write_text(json.dumps(
        {p: [n for _, n, _ in items] for p, items in plan.items()}, indent=1), encoding="utf-8")
    print(f"{len(tasks)} tasks over {sum(1 for v in plan.values() if v)} keys; "
          f"tokens per key: min {min(load.values()):,} max {max(load.values()):,}")


if __name__ == "__main__":
    main()

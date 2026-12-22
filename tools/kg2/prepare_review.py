#!/usr/bin/env python3
"""Lay out a review round: every source re-read against the merged map and
against what the other workers said about it.

    python3 prepare_review.py <round_no> <prev_wave> <map_dir> <wave_dir>
                              [--lens "..."] [--since <older_map_dir>] [--active-only]

<prev_wave> holds each source's latest extraction (the extraction wave for
round 2, the previous review wave after that); <map_dir> is the merge of it.
For each task folder of <prev_wave> this writes a new folder with:

  source.txt, check.py, INSTRUCTIONS.md (review.md, with this source's floors)
  GLOBAL.md        the map's concept inventory (id | label | kind | works | definition)
  HYPOTHESES.jsonl relations other works make among this source's concepts, and
                   concepts other works use whose wording occurs in this text
  COMMENTS.jsonl   what other workers wrote, last round, about the concepts and
                   relations this source attests; every one must be answered
  out/             the current extraction, keys rewritten to map ids
  before/          a copy of out/ as handed over, for measuring what changed
  TASK.json        mode=review

--since: only hypotheses about items that are new or changed since that older
map (round 3 on), so a reviewer is not asked the same question twice.
--active-only: a source with nothing new to consider — no hypotheses, no
comments, and no changes of its own last round — keeps its extraction as it is
and gets no task (its folder is still written, so the round's merge has it).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import live as live_providers  # noqa: E402
from check_extract import norm, load_units, targets_text  # noqa: E402
from merge import jl  # noqa: E402

from paths import KG2, PROMPTS  # noqa: E402
PROVS = live_providers()
LENSES = {
    2: ("deepen — bring this source up to its detail floors with everything the first reading missed "
        "(concepts, distinctions, relations, theses and their arguments), answer every hypothesis and every "
        "comment, and leave comments of your own for the other workers"),
    3: ("precision — test every relation's type, direction and evidence and every definition against the "
        "text, delete what the text does not bear out, and answer the hypotheses and comments"),
}
DEFAULT_LENS = ("settle — answer the new hypotheses and comments, check the items that changed in the last "
                "round, and change nothing that is already right")
MAX_REL_H, MAX_CON_H, MAX_COMMENTS = 40, 25, 40


def ngrams(words, n):
    return zip(*(words[i:] for i in range(n)))


def short(d, n=28):
    w = (d or "").split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("round", type=int); ap.add_argument("prev"); ap.add_argument("map"); ap.add_argument("wave")
    ap.add_argument("--lens"); ap.add_argument("--since"); ap.add_argument("--active-only", action="store_true")
    a = ap.parse_args()
    prev, mp, wave = Path(a.prev), Path(a.map), Path(a.wave)
    lens = a.lens or LENSES.get(a.round, DEFAULT_LENS)
    concepts = {c["id"]: c for c in jl(mp / "concepts.jsonl")}
    relations = jl(mp / "relations.jsonl")
    comments = jl(mp / "comments.jsonl")
    l2g = json.loads((mp / "local_to_global.json").read_text())
    extract_md = (PROMPTS / "extract.md").read_text()
    spec = extract_md[extract_md.index("## How much detail"):]
    review_tpl = ((PROMPTS / "review.md").read_text()
                  .replace("{ROUND}", str(a.round)).replace("{LENS}", lens).replace("{EXTRACT_SPEC}", spec))

    # what is new since an older map: only those items become hypotheses again
    old_c, old_r = {}, {}
    if a.since:
        old_c = {c["id"]: c["n_works"] for c in jl(Path(a.since) / "concepts.jsonl")}
        old_r = {r["id"]: r["n_works"] for r in jl(Path(a.since) / "relations.jsonl")}
    fresh_c = lambda c: not a.since or old_c.get(c["id"]) != c["n_works"]
    fresh_r = lambda r: not a.since or old_r.get(r["id"]) != r["n_works"]

    inv_rows = sorted(concepts.values(), key=lambda c: -c["weight_raw"])

    def inventory(keep: set[str], limit: int):
        rows = [c for c in inv_rows if c["n_works"] >= 2 or c["id"] in keep][:limit]
        have = {c["id"] for c in rows}
        rows += [concepts[k] for k in keep if k in concepts and k not in have]
        lines = ["# Concept map inventory", "", "id | label | kind | works | definition", ""]
        for c in rows:
            d = c.get("definition") or (c["attestations"][0].get("definition") if c["attestations"] else "")
            lines.append(f"{c['id']} | {c['label']} | {c['kind']} | {c['n_works']} | {short(d)}")
        return "\n".join(lines) + "\n"

    alias = defaultdict(set)
    for c in concepts.values():
        if c["n_works"] < 2 or not fresh_c(c):
            continue
        for f in set(c["aliases"][:15]) | {c["label"]}:
            nf = norm(f)
            if len(nf) >= 4 and len(nf.split()) <= 3:
                alias[nf].add(c["id"])
    rel_by_pair = defaultdict(list)
    for r in relations:
        if fresh_r(r):
            rel_by_pair[(r["source"], r["target"])].append(r)
    com_by_concept, com_by_rel = defaultdict(list), defaultdict(list)
    for c in comments:
        t = c["target"]
        if t.startswith("concept:"):
            com_by_concept[t[8:]].append(c)
        elif t.startswith("relation:"):
            parts = t[9:].split("|")
            if len(parts) == 3:
                com_by_rel[(parts[0], parts[2])].append(c)

    (wave / "work").mkdir(parents=True, exist_ok=True)
    tasks, stats = [], Counter()
    for pwd in sorted((prev / "work").iterdir()):
        if not (pwd / "TASK.json").exists():
            continue
        task = json.loads((pwd / "TASK.json").read_text())
        sid = task["source_id"]
        wd = wave / "work" / pwd.name
        if wd.exists():
            shutil.rmtree(wd)
        (wd / "out").mkdir(parents=True)
        shutil.copy2(pwd / "source.txt", wd / "source.txt")
        shutil.copy2(KG2 / "check_extract.py", wd / "check.py")
        (wd / "INSTRUCTIONS.md").write_text(review_tpl.replace("{TARGETS}", targets_text(task.get("tokens", 0))),
                                           encoding="utf-8")
        g = lambda k: l2g.get(f"{sid}||{k}", k)
        merged_c = {}
        for c in jl(pwd / "out" / "concepts.jsonl"):
            if not isinstance(c.get("key"), str):
                continue
            c = {k: v for k, v in c.items() if not k.startswith("_")}
            gid = g(c["key"])
            if gid in merged_c:   # two local keys became one concept
                m = merged_c[gid]
                m["surface_forms"] = sorted(set(m.get("surface_forms") or []) | set(c.get("surface_forms") or []))
                m["units"] = sorted(set(m.get("units") or []) | set(c.get("units") or []),
                                    key=lambda u: int(re.sub(r"\D", "", u) or 0))
                m["evidence"] = ((m.get("evidence") or []) + (c.get("evidence") or []))[:5]
                m["salience"] = max(m.get("salience") or 0, c.get("salience") or 0)
            else:
                c["key"] = gid
                if gid in concepts:
                    c["label"] = concepts[gid]["label"]
                c.pop("new", None)
                merged_c[gid] = c
        mine = set(merged_c)
        sal = {k: (v.get("salience") or 0) for k, v in merged_c.items()}
        rels, seen = [], set()
        for r in jl(pwd / "out" / "relations.jsonl"):
            r = {k: v for k, v in r.items() if not k.startswith("_")}
            if not isinstance(r.get("source"), str) or not isinstance(r.get("target"), str):
                continue
            r["source"], r["target"] = g(r["source"]), g(r["target"])
            sig = (r["source"], r.get("type"), r["target"], r.get("asserted_by"))
            if r["source"] == r["target"] or sig in seen:
                continue
            seen.add(sig); rels.append(r)
        claims = []
        for c in jl(pwd / "out" / "claims.jsonl"):
            c = {k: v for k, v in c.items() if not k.startswith("_")}
            c["concepts"] = sorted({g(k) for k in c.get("concepts") or []})
            claims.append(c)
        cov = []
        for c in jl(pwd / "out" / "coverage.jsonl"):
            c = {k: v for k, v in c.items() if not k.startswith("_")}
            c["concepts"] = sorted({g(k) for k in c.get("concepts") or []} & mine)
            cov.append(c)

        def dump(name, rows):
            with open(wd / "out" / name, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        dump("concepts.jsonl", merged_c.values()); dump("relations.jsonl", rels)
        dump("claims.jsonl", claims); dump("coverage.jsonl", cov)
        for extra in ("work.json", "citations.jsonl"):
            if (pwd / "out" / extra).exists():
                shutil.copy2(pwd / "out" / extra, wd / "out" / extra)
        for empty in ("changes.jsonl", "review.jsonl", "responses.jsonl", "comments.jsonl"):
            (wd / "out" / empty).write_text("", encoding="utf-8")
        shutil.copytree(wd / "out", wd / "before")

        # hypotheses: relations other works make among this source's concepts
        have = {(r["source"], r.get("type"), r["target"]) for r in rels}
        hyps, hid, cands = [], 0, []
        for (s, t), rs in rel_by_pair.items():
            if s in mine and t in mine:
                for r in rs:
                    if (s, r["type"], t) in have or sid in {x["source_id"] for x in r["attestations"]}:
                        continue
                    cands.append(r)
        for r in sorted(cands, key=lambda r: -r["weight_raw"])[:MAX_REL_H]:
            hid += 1
            ex = r["attestations"][0]
            hyps.append(dict(id=f"h{hid}", kind="relation", source=r["source"], type=r["type"], target=r["target"],
                             works=r["n_works"], held_by=r["endorsed_by"][:6], rejected_by=r["rejected_by"][:6],
                             example=dict(author=ex.get("author"), explanation=ex.get("explanation"),
                                          quote=(ex.get("evidence") or [{}])[0].get("quote"))))
        # hypotheses: concepts whose wording occurs here but which this source does not record
        units = load_units((wd / "source.txt").read_text(encoding="utf-8"))
        grams, where = Counter(), defaultdict(list)
        for pfx, n, t in units:
            w = norm(t).split()
            seen_u = set()
            for k in (1, 2, 3):
                for gr in ngrams(w, k):
                    s_ = " ".join(gr)
                    if s_ in alias:
                        grams[s_] += 1
                        if s_ not in seen_u and len(where[s_]) < 8:
                            where[s_].append(f"{pfx} {n}"); seen_u.add(s_)
        ccount, cunits, cforms = Counter(), defaultdict(list), defaultdict(set)
        for s_, n_ in grams.items():
            for cid in alias[s_]:
                if cid not in mine:
                    ccount[cid] += n_; cunits[cid].extend(where[s_]); cforms[cid].add(s_)
        for cid in sorted((c for c in ccount if ccount[c] >= 3),
                          key=lambda c: -(ccount[c] * (0.2 + concepts[c]["weight"])))[:MAX_CON_H]:
            hid += 1
            c = concepts[cid]
            d = c.get("definition") or (c["attestations"][0].get("definition") if c["attestations"] else "")
            hyps.append(dict(id=f"h{hid}", kind="concept", concept=cid, label=c["label"], works=c["n_works"],
                             definition=short(d, 45), occurrences=ccount[cid],
                             forms_found=sorted(cforms[cid])[:6], units=sorted(set(cunits[cid]))[:8]))
        with open(wd / "HYPOTHESES.jsonl", "w", encoding="utf-8") as f:
            for h in hyps:
                f.write(json.dumps(h, ensure_ascii=False) + "\n")

        # comments other workers left on what this source attests
        inbox = {}
        for k in mine:
            for c in com_by_concept.get(k, []):
                inbox[c["id"]] = (sal.get(k, 0), c)
        for (s, t), cs in com_by_rel.items():
            if s in mine and t in mine:
                for c in cs:
                    inbox.setdefault(c["id"], (min(sal.get(s, 0), sal.get(t, 0)), c))
        picked = [c for _, c in sorted((v for v in inbox.values() if v[1]["source_id"] != sid),
                                       key=lambda v: -v[0])[:MAX_COMMENTS]]
        with open(wd / "COMMENTS.jsonl", "w", encoding="utf-8") as f:
            for c in picked:
                f.write(json.dumps({k: c.get(k) for k in ("id", "target", "kind", "comment", "author", "year",
                                                          "source_id", "unit", "quote")}, ensure_ascii=False) + "\n")

        inv = inventory(mine, 1200 if task.get("tokens", 0) > 400_000 else 4000)
        (wd / "GLOBAL.md").write_text(inv, encoding="utf-8")
        prev_changes = sum(1 for l in (pwd / "out" / "changes.jsonl").read_text().splitlines() if l.strip()) \
            if (pwd / "out" / "changes.jsonl").exists() else -1
        idle = a.active_only and not hyps and not picked and prev_changes == 0
        task.update(mode="review", round=a.round, lens=lens, hypotheses=len(hyps), comments=len(picked),
                    skipped=idle)
        (wd / "TASK.json").write_text(json.dumps(task, ensure_ascii=False, indent=1), encoding="utf-8")
        stats["folders"] += 1; stats["hypotheses"] += len(hyps); stats["comments_routed"] += len(picked)
        if idle:
            stats["skipped_nothing_new"] += 1
            continue
        stats["tasks"] += 1
        part_s = f", part {task['part']}" if task.get("part") else ""
        msg = (f"Review round {a.round} for source {sid}{part_s} ({task['n_units']} units, "
               f"{task['first_unit']} to {task['last_unit']}, author: {task.get('author')}). Focus: {lens}. "
               f"INSTRUCTIONS.md (attached) is your specification; source.txt (attached) is the complete text; "
               f"GLOBAL.md is the map's inventory; HYPOTHESES.jsonl ({len(hyps)}) and COMMENTS.jsonl "
               f"({len(picked)}, from the workers who read the other books) must each be answered. The current "
               f"extraction is already in ./out/ — edit it there, write ./out/review.jsonl, responses.jsonl, "
               f"changes.jsonl and your own comments.jsonl, run `python3 check.py .` until RESULT: PASS, "
               f"then end with the VERDICT line.")
        tasks.append((task.get("tokens", 0),
                      f"@@dir={wd}@@ @@attach={wd}/INSTRUCTIONS.md@@ @@attach={wd}/GLOBAL.md@@ "
                      f"@@attach={wd}/HYPOTHESES.jsonl@@ @@attach={wd}/COMMENTS.jsonl@@ "
                      f"@@attach={wd}/source.txt@@ {msg}"))
    load = {p: 0 for p in PROVS}
    plan = defaultdict(list)
    for tok, line in sorted(tasks, key=lambda t: -t[0]):
        p = min(load, key=load.get); load[p] += tok; plan[p].append(line)
    for p, ls in plan.items():
        (wave / f"tasks-{p}.txt").write_text("\n".join(ls) + "\n", encoding="utf-8")
    print(json.dumps(dict(stats), indent=1))


if __name__ == "__main__":
    main()

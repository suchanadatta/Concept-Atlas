#!/usr/bin/env python3
"""The concept council: workers argue out which keys name the same concept.

Reading workers name concepts in their own words: one writes `wise`, another
`wisdom`; one `wedding`, another `marriage`; one `raillery`, another `ridicule`.
Whether two such keys are one concept is a judgement about the period's usage,
so it is argued, with quotations, by workers who can search every book.

    python3 council.py threads  <collected> <council_dir> [--only k1,k2,...]
    python3 council.py propose  <council_dir> <collected> <wave>
    python3 council.py debate   <propose_wave> <wave> <council_dir>
    python3 council.py apply    <council_dir> <propose_wave> <debate_wave> <canon.json> [--base prev_canon.json]

threads: candidate pairs from five signals — meaning (Jasper embeddings of label +
  definition, cosine >= EMB_T among the KNN nearest), label (the label alone,
  >= LABEL_T: felicity/happiness, wedlock/marriage), same words (the same content
  words in another order: erroneous_conscience/conscience_erroneous), word family
  (a shared stem once derivational endings are off: wise/wisdom), and the readers'
  merge/split comments — grouped into threads of at most MAX_THREAD keys (a maximum
  spanning forest, so the strongest links stay together). --only keeps threads
  touching those keys, and also every candidate pair of older keys that no earlier
  round's council ever had in one thread (the size cap, or a key that arrived
  later, kept them apart; without this a missed pair stayed missed for good).
  A sixth signal, same name, links keys whose labels match once case, brackets,
  articles, plurals and word order are set aside (civil_liberty / liberty_civil).
propose: every thread goes to TWO workers on different API keys, each of whom
  argues merge / keep distinct / mixed / split senses with quotations found by
  searching the whole corpus (hard-linked into each folder as corpus/).
debate: threads whose two positions disagree go to a third worker, who answers
  both arguments and rules. Agreement needs no debate.
apply: rulings -> canon.json for merge.py (by_key, by_source_key, concepts,
  comments), plus council.jsonl, the full record of every thread's arguments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import live as live_providers  # noqa: E402
from merge import norm_key, jl  # noqa: E402

from paths import KG, KG2, PROMPTS, REPO  # noqa: E402
PROVS = live_providers()
HALF = 6 if len(PROVS) > 6 else (len(PROVS) + 1) // 2      # keys for the first of the two opinions
# candidate thresholds. Label similarity cannot tell synonyms from opposites
# (measured with Jasper on "the concept of X in moral philosophy": felicity/happiness
# .93, wise/wisdom .98, wedlock/marriage .92 — but wedding/marriage .96, virtue/vice
# .93), so it only nominates: the council decides, and an opposite kept apart gets
# its relation recorded.
EMB_T, KNN = 0.80, 12            # label + definition
LABEL_T, LABEL_KNN = 0.91, 10    # label alone, framed as a concept
MAX_THREAD, PER_TASK, KEYS_PER_TASK = 8, 12, 60
# a pair of older keys no council has compared is argued only on strong evidence:
# the loose label signal alone (virtue/vice .93) would bring back thousands
RECHECK_MEANING, RECHECK_LABEL = 0.85, 0.95
RECHECK_ALWAYS = {"same name", "same words", "word family", "reader comment"}
STOP = {"of", "the", "and", "as", "its", "in", "to", "a", "an", "on", "for", "by", "with", "his", "her", "their"}
SUFFIXES = ["ousness", "iveness", "fulness", "lessness", "ities", "ness", "ship", "hood", "ment", "ance", "ence",
            "ancy", "ency", "ity", "dom", "ful", "ous", "ive", "ical", "ic", "al", "ly", "ing", "ed", "ant", "ent",
            "er", "e", "s", "y"]


def stem(word: str) -> str:
    w = word
    for _ in range(2):
        for suf in SUFFIXES:
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
    return w


def signature(key: str) -> str:
    return "_".join(stem(t) for t in key.split("_") if t not in ("of", "the", "and"))


def name_signature(label: str) -> str:
    """A label with case, brackets, articles, plurals and word order set aside:
    'Civil liberty' and 'Liberty (civil)' and 'liberties, civil' are one name."""
    ws = []
    for w in re.findall(r"[a-z]+", label.lower()):
        if w in ("the", "a", "an", "of", "and"):
            continue
        if w.endswith("ies") and len(w) > 4:
            w = w[:-3] + "y"
        elif w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 3:
            w = w[:-1]
        ws.append(w)
    return " ".join(sorted(ws))


def strong(sig: dict) -> bool:
    return bool(RECHECK_ALWAYS & set(sig)) or sig.get("meaning", 0) >= RECHECK_MEANING \
        or sig.get("label", 0) >= RECHECK_LABEL


def compared_pairs(cdir: Path) -> set:
    """Every pair of keys an earlier round's council already had in one thread,
    under the keys themselves and under the ids they were ruled into."""
    seen = set()
    for rec in sorted(cdir.parent.parent.glob("r*/council.jsonl")):
        if rec.parent == cdir.parent:
            continue
        cp = rec.parent / "canon.json"
        bk = json.loads(cp.read_text()).get("by_key", {}) if cp.exists() else {}
        for r in jl(rec):
            ids = set(r.get("keys") or [])
            ids |= {bk.get(k, k) for k in list(ids)}
            ruling = r.get("ruling") or {}
            for g in ruling.get("groups") or []:
                if g.get("id"):
                    ids.add(str(g["id"]))
            for s in ruling.get("senses") or []:
                for sv in s.get("senses") or []:
                    if sv.get("id"):
                        ids.add(str(sv["id"]))
            ids = sorted(ids)
            for i, a in enumerate(ids):
                for b in ids[i + 1:]:
                    seen.add((a, b))
    return seen


def inventory(col: Path):
    lc = jl(col / "concepts.jsonl")
    pool = {c["key"] for c in lc}
    K = defaultdict(lambda: dict(labels=Counter(), kinds=Counter(), forms=Counter(), sources=set(), defs=[]))
    for c in lc:
        k = norm_key(c["key"], pool)
        r = K[k]
        r["labels"][c.get("label") or k] += 1
        r["kinds"][c.get("kind") or "other"] += 1
        for f in c.get("surface_forms") or []:
            r["forms"][f.lower()] += 1
        r["sources"].add(c["source_id"])
        if c.get("definition_in_source"):
            r["defs"].append((c["source_id"], c["definition_in_source"], (c.get("evidence") or [{}])[0]))
    return K, pool


def embed(keys, K, cache_path: Path, label_only: bool = False):
    import numpy as np
    texts = {}
    for k in keys:
        r = K[k]
        lab = r["labels"].most_common(1)[0][0]
        if label_only:
            # framed as a concept: a bare single word embeds by its look (felicity
            # lands near flattery and folly); framed, it lands near happiness
            texts[k] = f"the concept of {lab.lower()} in moral philosophy"
        else:
            d = r["defs"][0][1] if r["defs"] else ""
            texts[k] = f"{lab}. {d[:300]}"
    cache = {}
    if cache_path.exists():
        z = np.load(cache_path, allow_pickle=True)
        cache = dict(zip(z["h"].tolist(), z["v"]))
    h = {k: hashlib.sha1(texts[k].encode()).hexdigest() for k in keys}
    todo = [k for k in keys if h[k] not in cache]
    if todo:
        import torch
        from sentence_transformers import SentenceTransformer
        torch.set_num_threads(int(os.environ.get("COUNCIL_THREADS", "12")))
        m = SentenceTransformer(str(REPO / "models" / "Jasper-Token-Compression-600M"),
                                model_kwargs={"torch_dtype": torch.float32, "attn_implementation": "sdpa",
                                              "trust_remote_code": True}, trust_remote_code=True, device="cpu")
        print(f"embedding {len(todo)} keys on cpu ({len(keys) - len(todo)} cached)", flush=True)
        V = m.encode([texts[k] for k in todo], normalize_embeddings=True, compression_ratio=0.3333,
                     batch_size=32, convert_to_numpy=True, show_progress_bar=False)
        for k, v in zip(todo, V):
            cache[h[k]] = v.astype(np.float16)
        np.savez(cache_path, h=np.array(list(cache)), v=np.stack(list(cache.values())))
    return np.stack([cache[h[k]].astype(np.float32) for k in keys])


def cmd_threads(col: Path, cdir: Path, only: set | None):
    import numpy as np
    cdir.mkdir(parents=True, exist_ok=True)
    K, pool = inventory(col)
    keys = sorted(K)
    idx = {k: i for i, k in enumerate(keys)}
    edges, sigs = {}, defaultdict(dict)

    def add(a, b, score, why):
        if a == b:
            return
        e = tuple(sorted((a, b)))
        if e not in edges or edges[e][0] < score:
            edges[e] = (score, why)
        sigs[e][why] = max(score, sigs[e].get(why, 0))
    # meaning: label + definition, and label alone
    for V, knn, thr, why in ((embed(keys, K, cdir / "emb_cache.npz"), KNN, EMB_T, "meaning"),
                             (embed(keys, K, cdir / "emb_label_cache.npz", label_only=True),
                              LABEL_KNN, LABEL_T, "label")):
        for i0 in range(0, len(keys), 2048):
            S = V[i0:i0 + 2048] @ V.T
            for r in range(S.shape[0]):
                i = i0 + r
                S[r, i] = -1
                nn = np.argpartition(-S[r], knn)[:knn]
                for j in nn:
                    if S[r, j] >= thr:
                        add(keys[i], keys[j], float(S[r, j]), why)
    # same words: the same content words in another order or with a particle
    # (virtue_as_its_own_reward / virtue_as_own_reward; erroneous_conscience /
    # conscience_erroneous)
    toks = {k: frozenset(stem(t) for t in k.split("_") if t not in STOP) for k in keys}
    by_tok = defaultdict(list)
    for k, ts in toks.items():
        for t in ts:
            by_tok[t].append(k)
    for k, ts in toks.items():
        if not ts:
            continue
        rare = min(ts, key=lambda t: len(by_tok[t]))
        for o in by_tok[rare]:
            if o <= k:
                continue
            us = toks[o]
            jac = len(ts & us) / len(ts | us)
            if ts == us or (jac >= 0.75 and min(len(ts), len(us)) >= 2):
                add(k, o, 0.97, "same words")
    # word family
    fam = defaultdict(list)
    for k in keys:
        fam[signature(k)].append(k)
    for ks in fam.values():
        if 1 < len(ks) <= 8:
            for a in ks:
                for b in ks:
                    if a < b:
                        add(a, b, 0.95, "word family")
    label_of = {k: K[k]["labels"].most_common(1)[0][0].lower() for k in keys}
    # same name: labels that match once case, brackets, articles, plurals and word
    # order are set aside (civil_liberty "Civil liberty" / liberty_civil "Liberty (civil)")
    same = defaultdict(list)
    for k in keys:
        same[name_signature(label_of[k])].append(k)
    for sig, ks in same.items():
        if sig and 1 < len(ks) <= 8:
            for a in ks:
                for b in ks:
                    if a < b:
                        add(a, b, 0.96, "same name")
    # the readers' merge / split comments that name another key
    split_keys = set()
    for c in jl(col / "comments.jsonl"):
        t = str(c.get("target") or "")
        if not t.startswith("concept:"):
            continue
        k = norm_key(t[8:], pool)
        if k not in idx:
            continue
        if c.get("kind") == "split":
            split_keys.add(k)
        if c.get("kind") in ("merge", "split", "sense"):
            text = " " + re.sub(r"[^a-z0-9_ ]", " ", str(c.get("comment") or "").lower()) + " "
            for other in keys:
                if other != k and (f" {other} " in text or f" {label_of[other]} " in text) and len(other) > 3:
                    add(k, other, 0.9, "reader comment")
    n_recheck = 0
    if only is not None:
        # a later round argues its new keys, and also every candidate pair of older
        # keys that no earlier council ever had in one thread: the size cap or a key
        # that arrived later kept them apart, and they would otherwise stay apart
        done = compared_pairs(cdir)
        recheck = {e: v for e, v in edges.items()
                   if e[0] not in only and e[1] not in only and e not in done and strong(sigs[e])}
        n_recheck = len(recheck)
        edges = {e: v for e, v in edges.items() if e[0] in only or e[1] in only}
        edges.update(recheck)
        split_keys &= only
    # threads: maximum spanning forest with a size cap
    parent, size = {}, Counter()

    def find(x):
        parent.setdefault(x, x); size.setdefault(x, 1)
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    kept = []
    # identity first: a pair with the same name or the same words takes its place
    # before the label signal (which also links virtue/vice) fills the thread
    ident = {"same name", "same words"}
    for (a, b), (s, why) in sorted(edges.items(), key=lambda kv: (not (ident & set(sigs[kv[0]])), -kv[1][0])):
        ra, rb = find(a), find(b)
        if ra == rb:
            kept.append((a, b, s, why)); continue
        if size[ra] + size[rb] > MAX_THREAD:
            continue
        parent[ra] = rb; size[rb] += size[ra]
        kept.append((a, b, s, why))
    groups = defaultdict(list)
    for k in parent:
        groups[find(k)].append(k)
    for k in split_keys:
        if k not in parent:
            groups[k] = [k]
    # each key's strongest candidates that the size cap left in other threads:
    # shown to the worker, who may merge the key into one of them
    tid_of = {}
    for n, mem in enumerate(sorted(groups.values(), key=lambda m: sorted(m)[0])):
        for k in mem:
            tid_of[k] = n
    outside = defaultdict(list)
    for (a_, b_), (sc, why) in edges.items():
        if sc >= 0.85 and tid_of.get(a_) != tid_of.get(b_):
            outside[a_].append((sc, b_, why)); outside[b_].append((sc, a_, why))
    threads = []
    for n, mem in enumerate(sorted(groups.values(), key=lambda m: sorted(m)[0])):
        mem = sorted(mem)
        members = []
        for k in mem:
            r = K[k]
            seen, defs = set(), []
            for sid, d, ev in r["defs"]:
                if sid in seen:
                    continue
                seen.add(sid)
                defs.append(dict(source=sid, definition=d[:400], quote=ev.get("quote"), unit=ev.get("unit")))
                if len(defs) == 4:
                    break
            members.append(dict(key=k, label=r["labels"].most_common(1)[0][0], kind=r["kinds"].most_common(1)[0][0],
                                n_sources=len(r["sources"]), sources=sorted(r["sources"])[:10],
                                surface_forms=[f for f, _ in r["forms"].most_common(10)], definitions=defs,
                                near_outside=[dict(key=o, label=label_of[o], score=round(sc, 3), why=why)
                                              for sc, o, why in sorted(outside[k], reverse=True)[:3]]))
        links = [dict(a=a, b=b, score=round(s, 3), why=why) for a, b, s, why in kept if a in mem and b in mem]
        threads.append(dict(id=f"t{n:05d}", keys=mem, links=links, members=members,
                            split_question=sorted(set(mem) & split_keys)))
    with open(cdir / "threads.jsonl", "w", encoding="utf-8") as f:
        for t in threads:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    # the inventory every council worker sees
    lines = ["# Concept key inventory", "", "key | label | kind | sources | surface forms", ""]
    for k in keys:
        r = K[k]
        lines.append(f"{k} | {label_of[k]} | {r['kinds'].most_common(1)[0][0]} | {len(r['sources'])} | "
                     f"{', '.join(f for f, _ in r['forms'].most_common(6))}")
    (cdir / "INVENTORY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    why = Counter(l["why"] for t in threads for l in t["links"])
    print(json.dumps(dict(keys=len(keys), candidate_links=len(edges), never_compared_links=n_recheck,
                          threads=len(threads), keys_in_threads=sum(len(t["keys"]) for t in threads),
                          links_by_signal=dict(why)), indent=1))


def link_corpus(dest: Path):
    """Every book, hard-linked (no copy) so grep in the folder searches the whole corpus."""
    dest.mkdir(exist_ok=True)
    for p in (KG / "texts").glob("*.txt"):
        q = dest / p.name
        if not q.exists():
            try:
                os.link(p, q)
            except OSError:          # another file system: copy, read-only
                shutil.copy2(p, q)


def lay_out(wave: Path, name: str, rows: list, spec: str, extra_attach: list[tuple[str, Path]], mode: str,
            provs: list[str], plan: dict):
    wd = wave / "work" / name
    (wd / "out").mkdir(parents=True, exist_ok=True)
    (wd / "INSTRUCTIONS.md").write_text(spec, encoding="utf-8")
    shutil.copy2(KG2 / "check_council.py", wd / "check.py")
    fname = "THREADS.jsonl" if mode == "propose" else "DEBATE.jsonl"
    with open(wd / fname, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    for nm, src in extra_attach:
        shutil.copy2(src, wd / nm)
    link_corpus(wd / "corpus")
    (wd / "TASK.json").write_text(json.dumps(dict(mode=mode, threads=[r["id"] for r in rows])), encoding="utf-8")
    msg = (f"Concept council, {'first opinions' if mode == 'propose' else 'debate'} — task {name}: "
           f"{len(rows)} threads. INSTRUCTIONS.md (attached) is your specification; {fname} (attached) holds the "
           f"threads; INVENTORY.md lists every concept key; corpus/ in this folder holds every book — search it "
           f"with grep. Write ./out/positions.jsonl, run `python3 check.py .` until RESULT: PASS, then end with "
           f"the VERDICT line.")
    p = provs[len(sum(plan.values(), [])) % len(provs)]
    plan[p].append(f"@@dir={wd}@@ @@attach={wd}/INSTRUCTIONS.md@@ @@attach={wd}/{fname}@@ "
                   f"@@attach={wd}/INVENTORY.md@@ {msg}")


def packs(rows):
    """Threads in tasks of at most PER_TASK threads and about KEYS_PER_TASK keys."""
    out, cur, nk = [], [], 0
    for r in rows:
        k = len(r["keys"])
        if cur and (len(cur) >= PER_TASK or nk + k > KEYS_PER_TASK):
            out.append(cur); cur, nk = [], 0
        cur.append(r); nk += k
    if cur:
        out.append(cur)
    return out


def write_plan(wave: Path, plan: dict):
    for p, ls in plan.items():
        if ls:
            (wave / f"tasks-{p}.txt").write_text("\n".join(ls) + "\n", encoding="utf-8")


def cmd_propose(cdir: Path, col: Path, wave: Path):
    threads = jl(cdir / "threads.jsonl")
    spec = (PROMPTS / "council_propose.md").read_text()
    (wave / "work").mkdir(parents=True, exist_ok=True)
    plan = defaultdict(list)
    # two independent passes over the threads, on disjoint halves of the API keys,
    # in different orders, so the two opinions on a thread come from two workers
    for pass_, provs in (("a", PROVS[:HALF]), ("b", PROVS[HALF:] or PROVS)):
        order = list(threads)
        random.Random(pass_).shuffle(order)
        sub = defaultdict(list)
        for i, pack in enumerate(packs(order)):
            lay_out(wave, f"{pass_}-{i:04d}", pack, spec,
                    [("INVENTORY.md", cdir / "INVENTORY.md")], "propose", provs, sub)
        for p, ls in sub.items():
            plan[p] += ls
    write_plan(wave, plan)
    print(f"{len(threads)} threads, two opinions each, in {sum(len(v) for v in plan.values())} tasks")


def positions(wave: Path):
    out = defaultdict(list)
    if not wave or not (wave / "work").exists():
        return out
    for wd in sorted((wave / "work").iterdir()):
        r = subprocess_check(wd)
        for p in jl(wd / "out" / "positions.jsonl"):
            if p.get("thread"):
                p["_task"], p["_ok"] = wd.name, r
                out[p["thread"]].append(p)
    return out


def subprocess_check(wd: Path) -> bool:
    import subprocess
    return subprocess.run([sys.executable, str(KG2 / "check_council.py"), str(wd)],
                          capture_output=True).returncode == 0


def partition(p, keys):
    """The grouping a position proposes, as a comparable value."""
    gs = []
    for g in p.get("groups") or []:
        ks = frozenset(k for k in (g.get("keys") or []) if k in keys)
        if ks:
            gs.append(ks)
    return frozenset(gs)


def cmd_debate(pwave: Path, wave: Path, cdir: Path):
    threads = {t["id"]: t for t in jl(cdir / "threads.jsonl")}
    pos = positions(pwave)
    rows, agreed = [], 0
    for tid, t in threads.items():
        ps = [p for p in pos.get(tid, []) if p["_ok"]] or pos.get(tid, [])
        keys = set(t["keys"])
        if len(ps) >= 2 and partition(ps[0], keys) == partition(ps[1], keys) and \
                bool(ps[0].get("senses")) == bool(ps[1].get("senses")):
            agreed += 1
            continue
        t = dict(t)
        t["positions"] = [dict(worker=chr(65 + i), **{k: p.get(k) for k in ("decision", "groups", "senses",
                                                                           "relations", "argument", "evidence")})
                          for i, p in enumerate(ps[:2])]
        rows.append(t)
    spec = (PROMPTS / "council_debate.md").read_text()
    (wave / "work").mkdir(parents=True, exist_ok=True)   # exists even with nothing to debate
    plan = defaultdict(list)
    for i, pack in enumerate(packs(rows)):
        lay_out(wave, f"d-{i:04d}", pack, spec,
                [("INVENTORY.md", cdir / "INVENTORY.md")], "debate", PROVS, plan)
    write_plan(wave, plan)
    print(f"{len(threads)} threads: {agreed} agreed outright, {len(rows)} go to debate "
          f"in {sum(len(v) for v in plan.values())} tasks")


def inventory_keys(cdir: Path) -> set:
    keys = set()
    p = cdir / "INVENTORY.md"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            k = line.split(" | ", 1)[0].strip()
            if " | " in line and re.match(r"^[a-z][a-z0-9_]*$", k):
                keys.add(k)
    return keys


def settle_ids(canon: dict, pool: set) -> dict:
    """Put every id under the key normalisation the inventory already applies, where
    that lands on an id or key in use: a coined equity_correction_of_law is the
    equity_correction_law readers use, and an older map's philosophers is the
    philosopher in use (the inventory folds the two, so no council could have ruled
    them apart). An id that would only be renamed is left alone, and a sense is
    never folded back into the concept it was split from. Returns {old: new}."""
    concepts, bk, bsk = canon["concepts"], canon["by_key"], canon["by_source_key"]
    ids = set(pool) | set(bk.values()) | set(bsk.values()) | set(concepts)
    ren = {}
    for v in ids:
        n = norm_key(v, ids)
        if n != v and n in ids and (concepts.get(v) or {}).get("sense_of") not in (n, bk.get(n)):
            ren[v] = n
    for v in list(ren):
        seen = {v}
        while ren[v] in ren and ren[v] not in seen:
            seen.add(ren[v]); ren[v] = ren[ren[v]]
    for k, g in list(bk.items()):
        if g in ren:
            bk[k] = ren[g]
    for k, g in list(bsk.items()):
        if g in ren:
            bsk[k] = ren[g]
    for v, n in ren.items():
        bk[v] = n
        c = concepts.pop(v, None)
        if c is None:
            continue
        if n in concepts:
            concepts[n]["members"] = sorted(set(concepts[n].get("members") or []) | set(c.get("members") or []))
        else:
            concepts[n] = c
    return ren


def cmd_apply(cdir: Path, pwave: Path, dwave: Path, dest: Path, base: Path | None):
    threads = {t["id"]: t for t in jl(cdir / "threads.jsonl")}
    pos, deb = positions(pwave), positions(dwave)
    canon = json.loads(base.read_text()) if base and base.exists() else {"by_key": {}, "by_source_key": {},
                                                                          "concepts": {}}
    canon.setdefault("comments", [])
    record, stats = [], Counter()
    nsrc = {m["key"]: m["n_sources"] for t in threads.values() for m in t["members"]}
    for tid, t in threads.items():
        keys = set(t["keys"])
        ps = [p for p in pos.get(tid, []) if p["_ok"]] or pos.get(tid, [])
        ds = [p for p in deb.get(tid, []) if p["_ok"]] or deb.get(tid, [])
        if ds:
            ruling, how = ds[0], "debate"
        elif len(ps) >= 2 and partition(ps[0], keys) == partition(ps[1], keys):
            ruling, how = ps[0], "agreed"
        elif ps:
            ruling, how = max(ps, key=lambda p: len(str(p.get("argument") or ""))), "single opinion"
        else:
            stats["no_opinion"] += 1
            continue
        stats[how] += 1
        covered = set()
        for g in ruling.get("groups") or []:
            ks = [k for k in (g.get("keys") or []) if k in keys and k not in covered]
            if not ks:
                continue
            covered |= set(ks)
            gid = g.get("id") if re.match(r"^[a-z][a-z0-9_]*$", str(g.get("id") or "")) else \
                max(ks, key=lambda k: (nsrc.get(k, 0), -len(k)))
            for k in ks:
                canon["by_key"][k] = gid
            canon["concepts"][gid] = dict(label=g.get("label") or gid, kind=g.get("kind"), members=sorted(ks),
                                          council=tid)
            if len(ks) > 1:
                stats["keys_merged"] += len(ks) - 1
        for s in ruling.get("senses") or []:
            for sv in s.get("senses") or []:
                if re.match(r"^[a-z][a-z0-9_]*$", str(sv.get("id") or "")):
                    for sid in sv.get("sources") or []:
                        canon["by_source_key"][f"{sid}||{s.get('key')}"] = sv["id"]
                    canon["concepts"].setdefault(sv["id"], dict(label=sv.get("gloss", sv["id"])[:60],
                                                                members=[s.get("key")], sense_of=s.get("key"),
                                                                council=tid))
                    stats["sense_splits"] += 1
        for r in ruling.get("relations") or []:
            canon["comments"].append(dict(
                source_id="council", target=f"relation:{r.get('source')}|{r.get('type')}|{r.get('target')}",
                kind="relation_type", comment=f"The concept council kept these apart but related "
                                              f"({r.get('type')}): {r.get('note') or ruling.get('argument', '')[:300]}"))
            stats["related_not_merged"] += 1
        record.append(dict(thread=tid, keys=sorted(keys), links=t["links"], resolved_by=how,
                           ruling={k: ruling.get(k) for k in ("decision", "groups", "senses", "relations",
                                                              "argument", "evidence", "replies")},
                           opinions=[{k: p.get(k) for k in ("decision", "groups", "argument", "evidence")}
                                     for p in ps]))
    ren = settle_ids(canon, inventory_keys(cdir) | set(nsrc))
    stats["ids_settled"] = len(ren)
    if ren:
        print("ids settled: " + ", ".join(f"{a}->{b}" for a, b in sorted(ren.items())), flush=True)
    # chains: a key merged into a key that was itself merged elsewhere
    bk = canon["by_key"]
    for k in list(bk):
        seen, g = {k}, bk[k]
        while g in bk and bk[g] != g and g not in seen:
            seen.add(g); g = bk[g]
        bk[k] = g
    # a sense id one thread coins can be a key another thread merged (liberty's
    # sense liberty_civil, and liberty_civil merged into civil_liberty): the sense
    # follows the merge, or the map keeps both as two concepts of one name
    bsk = canon["by_source_key"]
    for k, g in list(bsk.items()):
        if bk.get(g, g) != g:
            bsk[k] = bk[g]
            stats["senses_following_a_merge"] += 1
    dest.write_text(json.dumps(canon, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(dest.parent / "council.jsonl", "a", encoding="utf-8") as f:
        for r in record:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps(dict(stats), indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["threads", "propose", "debate", "apply"])
    ap.add_argument("args", nargs="+")
    ap.add_argument("--only"); ap.add_argument("--base")
    a = ap.parse_args()
    if a.cmd == "threads":
        cmd_threads(Path(a.args[0]), Path(a.args[1]), set(a.only.split(",")) if a.only else None)
    elif a.cmd == "propose":
        cmd_propose(Path(a.args[0]), Path(a.args[1]), Path(a.args[2]))
    elif a.cmd == "debate":
        cmd_debate(Path(a.args[0]), Path(a.args[1]), Path(a.args[2]))
    else:
        cmd_apply(Path(a.args[0]), Path(a.args[1]), Path(a.args[2]), Path(a.args[3]),
                  Path(a.base) if a.base else None)


if __name__ == "__main__":
    main()

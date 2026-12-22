"""B3 — known-item retrieval, and what old spelling costs it.

An earlier attempt evaluated against the concept map's curated evidence. That
does not work, and the reason is worth stating because it is a standard trap.
The curator recorded a median of four passages per concept out of however many
in 90,975 actually discuss it; the systems return others, which are very
likely relevant and are certainly unjudged. Scoring those as non-relevant
produced nDCG@10 near 0.04 for every system with 144 of 160 topics tied, which
measures the sparsity of the judgements and nothing about retrieval.

Known-item retrieval has no such ambiguity. Take a passage, quote a fragment
of it, and ask whether the system returns that passage. The relevant set has
exactly one member and it is known by construction, so MRR and Recall@k mean
what they say. It is also the thing a scholar actually does: half-remember a
line and try to find where it is.

The second question is the one this corpus makes possible. Every fragment is
issued twice -- once as it is printed, and once modernised, with the period
spellings turned into the ones a reader would type today (`shew` to `show`,
`publick` to `public`) and the long-s OCR damage repaired. The gap between
those two runs is the cost of orthographic drift, measured directly on the
system rather than inferred from type counts.
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as C

SEED = 20260929
N_QUERIES = 120
N_TARGETED = 80
FRAG_WORDS = 9
DEEP = 100
WORD = re.compile(r"[A-Za-z]+")

# Period spelling -> what a reader types now. Drawn from B2's measured list.
MODERNISE = {
    "shew": "show", "shews": "shows", "shewn": "shown", "shewing": "showing",
    "publick": "public", "compleat": "complete", "chuse": "choose",
    "chusing": "choosing", "antient": "ancient", "antients": "ancients",
    "connexion": "connection", "connexions": "connections",
    "reflexion": "reflection", "controul": "control", "expence": "expense",
    "risque": "risk", "authour": "author", "errour": "error",
    "emperour": "emperor", "governour": "governor", "vertue": "virtue",
    "critick": "critic", "musick": "music", "logick": "logic",
    "physick": "physic", "magick": "magic", "topick": "topic",
}


def load_lex():
    p = Path("/usr/share/dict/words")
    return ({w.strip().lower() for w in p.read_text(errors="ignore").splitlines()
             if w.strip().isalpha()} if p.exists() else set())


def modernise(fragment: str, lex: set[str]) -> str:
    out = []
    for w in fragment.split():
        low = w.lower()
        if low in MODERNISE:
            out.append(MODERNISE[low]); continue
        # undo long-s OCR damage where the repair is a real word
        if len(low) >= 4 and "f" in low and low not in lex:
            cand = low.replace("ff", "ss")
            if cand not in lex:
                cand = low.replace("f", "s")
            if cand in lex:
                out.append(cand); continue
        out.append(w)
    return " ".join(out)


def key(h):
    p = h.get("page")
    try:
        p = int(p)
    except (TypeError, ValueError):
        p = None
    return (h.get("book_id"), p)


def main():
    rng = random.Random(SEED)
    lex = load_lex()
    meta = C.load_meta()

    # Only passages with a usable page: the typed editions return page None,
    # which cannot be matched against anything and would count as a miss for
    # every system equally but for the wrong reason.
    pool = [(i, m) for i, m in enumerate(meta)
            if m.get("page") is not None and len((m.get("raw_text") or "").split()) >= 40]
    rng.shuffle(pool)

    # Two samples, because they answer different questions. The random one
    # measures known-item retrieval as it is normally met. The targeted one
    # takes only fragments that actually contain a period spelling or long-s
    # damage, because a random nine-word span almost never does -- in a first
    # run just 2 of 120 -- and a drift experiment on two queries measures
    # nothing.
    picked, targeted = [], []
    for i, m in pool:
        if len(picked) >= N_QUERIES and len(targeted) >= N_TARGETED:
            break
        text = m["raw_text"]
        words = text.split()
        if len(words) < FRAG_WORDS + 2:
            continue
        # every window, so a rare spelling anywhere in the passage can be found
        spans = []
        for start in range(0, len(words) - FRAG_WORDS, max(1, FRAG_WORDS // 2)):
            frag = " ".join(words[start:start + FRAG_WORDS])
            if len(WORD.findall(frag)) < FRAG_WORDS - 2:
                continue
            spans.append(frag)
        if not spans:
            continue
        rec = None
        if len(targeted) < N_TARGETED:
            for frag in spans:
                mod = modernise(frag, lex)
                if mod.lower() != frag.lower():
                    rec = {"key": (m["book_id"], int(m["page"])), "verbatim": frag,
                           "modernised": mod, "changed": True}
                    targeted.append(rec)
                    break
        if len(picked) < N_QUERIES:
            frag = spans[rng.randrange(len(spans))]
            mod = modernise(frag, lex)
            picked.append({"key": (m["book_id"], int(m["page"])), "verbatim": frag,
                           "modernised": mod, "changed": mod.lower() != frag.lower()})
    changed = sum(1 for p in picked if p["changed"])
    print(f"  {len(picked)} random fragments ({changed} altered), "
          f"{len(targeted)} targeted at old spelling", flush=True)

    systems = {
        "BM25":   lambda q: C.post("/bm25", {"query": q, "k": DEEP}),
        "dense":  lambda q: C.post("/semantic", {"query": q, "k": DEEP, "mode": "semantic"}),
        "hybrid": lambda q: C.post("/semantic", {"query": q, "k": DEEP, "mode": "hybrid"}),
    }

    res = {s: {"verbatim": [], "modernised": []} for s in systems}
    tres = {s: {"verbatim": [], "modernised": []} for s in systems}
    t0 = time.time()

    def run_batch(items, sink, tag):
        for n, item in enumerate(items, 1):
            want = item["key"]
            for variant in ("verbatim", "modernised"):
                q = item[variant]
                for sname, call in systems.items():
                    try:
                        d = call(q)
                    except Exception:
                        sink[sname][variant].append(None); continue
                    ranked, seen = [], set()
                    for h in d.get("results", []):
                        kk = key(h)
                        if kk not in seen:
                            seen.add(kk); ranked.append(kk)
                    sink[sname][variant].append(ranked.index(want) + 1 if want in ranked else None)
            if n % 20 == 0:
                print(f"    {tag} {n}/{len(items)}  ({time.time()-t0:.0f}s)", flush=True)

    run_batch(picked, res, "random")
    run_batch(targeted, tres, "targeted")
    for _skip in ():
        item = None

    def metrics(ranks):
        got = [r for r in ranks if r]
        return {
            "n": len(ranks),
            "mrr": round(sum(1 / r for r in got) / len(ranks), 4) if ranks else None,
            "r1": round(sum(1 for r in got if r == 1) / len(ranks), 4) if ranks else None,
            "r10": round(sum(1 for r in got if r <= 10) / len(ranks), 4) if ranks else None,
            "r100": round(len(got) / len(ranks), 4) if ranks else None,
        }

    summary = {s: {v: metrics(res[s][v]) for v in ("verbatim", "modernised")} for s in systems}

    # The drift cost, on the subset where modernising actually changed the text
    drift = {s_: {"n": len(tres[s_]["verbatim"]),
                  "verbatim": metrics(tres[s_]["verbatim"]),
                  "modernised": metrics(tres[s_]["modernised"])}
             for s_ in systems}

    out = {"seed": SEED, "fragment_words": FRAG_WORDS, "deep": DEEP,
           "queries": len(picked), "altered_by_modernising": changed,
           "targeted_queries": len(targeted),
           "summary": summary, "drift_on_altered": drift}
    C.save("b3_knownitem.json", out)

    plt = C.style()
    import numpy as np
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(5.8, 2.4))
    names = ["BM25", "dense", "hybrid"]
    x = np.arange(len(names)); w = 0.36
    ax1.bar(x - w/2, [summary[s]["verbatim"]["mrr"] for s in names], width=w, label="as printed")
    ax1.bar(x + w/2, [summary[s]["modernised"]["mrr"] for s in names], width=w, label="modernised")
    ax1.set_xticks(x); ax1.set_xticklabels(names); ax1.set_ylabel("MRR")
    ax1.set_title("finding a quoted passage"); ax1.legend(fontsize=6.5)
    ax1.grid(axis="x", visible=False)

    ax2.bar(x - w/2, [drift[s]["verbatim"]["r10"] for s in names], width=w, label="as printed")
    ax2.bar(x + w/2, [drift[s]["modernised"]["r10"] for s in names], width=w, label="modernised")
    ax2.set_xticks(x); ax2.set_xticklabels(names); ax2.set_ylabel("Recall@10")
    ax2.set_title("on fragments spelling changed"); ax2.legend(fontsize=6.5)
    ax2.grid(axis="x", visible=False)
    fig.savefig(C.FIGS / "knownitem.pdf")
    print(f"  wrote {(C.FIGS / 'knownitem.pdf').relative_to(C.REPO)}")

    for s in names:
        v, m = summary[s]["verbatim"], summary[s]["modernised"]
        print(f"  {s:7} verbatim MRR {v['mrr']:.3f} R@1 {v['r1']:.3f} R@10 {v['r10']:.3f} "
              f"| modernised MRR {m['mrr']:.3f} R@10 {m['r10']:.3f}")
    print(f"  altered fragments: {changed}")
    for s in names:
        d = drift[s]
        print(f"    drift {s:7} n={d['n']} R@10 {d['verbatim']['r10']:.3f} -> {d['modernised']['r10']:.3f}")


if __name__ == "__main__":
    main()

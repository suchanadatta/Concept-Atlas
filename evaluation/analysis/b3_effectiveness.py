"""B3 — how well the three retrieval modes actually do.

Everything so far has compared the modes to each other. This compares them to
a judgement. The concept map was built by reading: for each concept the
curator recorded the passages that attest it, with book and page. Treated as
relevance judgements, that gives a test collection of 171 topics over 90,975
passages, where the topic is the concept's label and the relevant set is what
a domain expert pointed at.

Two properties of these qrels have to be stated before any number is read.

They are *sparse*: a median of four passages per concept, out of however many
actually discuss it. Recall against them is therefore recall against a sample
of the relevant set, not the relevant set, and absolute values mean much less
than the comparison between systems that share the same handicap.

They are *not pooled*: the curator found these passages by reading, not by
judging the output of the systems under test, so they are not biased toward
any of them. That is the unusual and useful part. The usual worry about
reusing judgements -- that they were collected from one system's pool and
flatter it -- does not apply here, because no system produced them.
"""
from __future__ import annotations

import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as C

K = 10
DEEP = 100
MIN_EVIDENCE = 3


def dcg(rels):
    return sum(r / math.log2(i + 2) for i, r in enumerate(rels))


def ndcg(ranked, rel_set, k):
    got = [1.0 if d in rel_set else 0.0 for d in ranked[:k]]
    ideal = [1.0] * min(len(rel_set), k)
    idcg = dcg(ideal)
    return (dcg(got) / idcg) if idcg else 0.0


def ap(ranked, rel_set):
    hits = 0
    s = 0.0
    for i, d in enumerate(ranked):
        if d in rel_set:
            hits += 1
            s += hits / (i + 1)
    return s / len(rel_set) if rel_set else 0.0


def rr(ranked, rel_set):
    for i, d in enumerate(ranked):
        if d in rel_set:
            return 1.0 / (i + 1)
    return 0.0


def key(book_id, page):
    try:
        page = int(page)
    except (TypeError, ValueError):
        pass
    return (book_id, page)


def main():
    nodes, _ = C.load_graph()
    label = {n["id"]: n["label"] for n in nodes}
    inv = C.load_inverted()

    qrels = defaultdict(set)
    for r in inv:
        qrels[r["concept_id"]].add(key(r["book_id"], r["page"]))
    topics = [(cid, label.get(cid, cid)) for cid, rs in qrels.items()
              if len(rs) >= MIN_EVIDENCE and cid in label]
    topics.sort()
    print(f"  {len(topics)} topics, "
          f"{sum(len(qrels[c]) for c, _ in topics)} judged passages", flush=True)

    systems = {
        "BM25": lambda q: C.post("/bm25", {"query": q, "k": DEEP}),
        "dense": lambda q: C.post("/semantic", {"query": q, "k": DEEP, "mode": "semantic"}),
        "hybrid": lambda q: C.post("/semantic", {"query": q, "k": DEEP, "mode": "hybrid"}),
    }

    per_topic = {s: [] for s in systems}
    t0 = time.time()
    for i, (cid, text) in enumerate(topics, 1):
        rel = qrels[cid]
        for sname, call in systems.items():
            try:
                d = call(text)
            except Exception as e:
                print(f"  !! {sname} {text[:30]}: {e}", flush=True)
                continue
            ranked, seen = [], set()
            for h in d.get("results", []):
                kk = key(h.get("book_id"), h.get("page"))
                if kk not in seen:       # page granularity: one entry per page
                    seen.add(kk)
                    ranked.append(kk)
            per_topic[sname].append({
                "topic": cid,
                "ndcg10": ndcg(ranked, rel, K),
                "recall100": len(rel & set(ranked[:DEEP])) / len(rel),
                "map": ap(ranked[:DEEP], rel),
                "mrr": rr(ranked, rel),
            })
        if i % 25 == 0:
            print(f"    {i}/{len(topics)}  ({time.time()-t0:.0f}s)", flush=True)

    def mean(rows, m):
        vals = [r[m] for r in rows]
        return round(sum(vals) / len(vals), 4) if vals else None

    summary = {s: {m: mean(rows, m) for m in ("ndcg10", "recall100", "map", "mrr")}
               for s, rows in per_topic.items()}

    # paired comparison against the best single-signal system
    def paired(a, b, metric):
        da = {r["topic"]: r[metric] for r in per_topic[a]}
        db = {r["topic"]: r[metric] for r in per_topic[b]}
        shared = sorted(set(da) & set(db))
        diffs = [da[t] - db[t] for t in shared]
        wins = sum(1 for d in diffs if d > 1e-9)
        losses = sum(1 for d in diffs if d < -1e-9)
        n = len(diffs)
        mu = sum(diffs) / n if n else 0
        sd = (sum((d - mu) ** 2 for d in diffs) / (n - 1)) ** 0.5 if n > 1 else 0
        t = mu / (sd / math.sqrt(n)) if sd else None
        return {"n": n, "mean_diff": round(mu, 4), "wins": wins, "losses": losses,
                "ties": n - wins - losses, "t": round(t, 2) if t else None}

    out = {
        "topics": len(topics), "k": K, "deep": DEEP,
        "min_evidence": MIN_EVIDENCE,
        "judged_passages": sum(len(qrels[c]) for c, _ in topics),
        "summary": summary,
        "hybrid_vs_dense_ndcg": paired("hybrid", "dense", "ndcg10"),
        "hybrid_vs_bm25_ndcg": paired("hybrid", "BM25", "ndcg10"),
        "dense_vs_bm25_ndcg": paired("dense", "BM25", "ndcg10"),
        "per_topic": per_topic,
    }
    C.save("b3_effectiveness.json", out)

    plt = C.style()
    import numpy as np
    fig, ax = plt.subplots(figsize=(5.4, 2.4))
    metrics = ["ndcg10", "map", "recall100", "mrr"]
    names = ["nDCG@10", "MAP", "Recall@100", "MRR"]
    x = np.arange(len(metrics)); w = 0.26
    for j, s in enumerate(["BM25", "dense", "hybrid"]):
        ax.bar(x + (j - 1) * w, [summary[s][m] for m in metrics], width=w, label=s)
    ax.set_xticks(x); ax.set_xticklabels(names)
    ax.set_ylabel("score"); ax.legend(fontsize=6.5)
    ax.grid(axis="x", visible=False)
    fig.savefig(C.FIGS / "effectiveness.pdf")
    print(f"  wrote {(C.FIGS / 'effectiveness.pdf').relative_to(C.REPO)}")

    for s, v in summary.items():
        print(f"  {s:7} nDCG@10 {v['ndcg10']:.3f}  MAP {v['map']:.3f}  "
              f"R@100 {v['recall100']:.3f}  MRR {v['mrr']:.3f}")
    print("  hybrid vs dense :", out["hybrid_vs_dense_ndcg"])
    print("  hybrid vs BM25  :", out["hybrid_vs_bm25_ndcg"])
    print("  dense  vs BM25  :", out["dense_vs_bm25_ndcg"])


if __name__ == "__main__":
    main()

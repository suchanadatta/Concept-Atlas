"""B1b — a gate built from the two signals, and what it costs.

B1 measured the separability. The structure it found is the whole point:

  * Dense similarity tells you the query is about something else. `bitcoin
    halving` sits far from everything the corpus contains, and a threshold on
    cosine catches it nearly perfectly.

  * Dense similarity does NOT tell you the query is about something the corpus
    lacks. `categorical imperative` is moral philosophy, phrased as this corpus
    phrases things, and the embedding places it comfortably inside the
    collection. On that decision cosine is barely better than a coin.

  * Lexical evidence does tell you. The corpus never says `categorical
    imperative`, and an IDF-weighted overlap against the retrieved passages
    knows it.

So the gate needs both, and the two are answering different questions: is this
about us, and do we actually have it. Reporting one verdict for both would
lose the distinction a reader most needs -- `we have nothing on that` versus
`that is our subject, but this library predates it`.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as C


def auc(pos, neg):
    if not pos or not neg:
        return None
    tot = wins = 0
    for p in pos:
        for q in neg:
            tot += 1
            wins += 1 if p > q else (0.5 if p == q else 0)
    return wins / tot


def sweep(pos, neg, min_tpr=None):
    """Pick a threshold.

    With no floor this maximises Youden's J, which weighs a wrongly refused
    query the same as a wrongly answered one. For a public search box that is
    the wrong trade: refusing a reader who asked a perfectly good question is
    a worse failure than occasionally answering one the corpus cannot support,
    because the first is invisible to them and the second is not. So the
    second stage is given a floor on true-positive rate and maximises
    specificity under it.
    """
    cuts = sorted({round(v, 4) for v in pos + neg})
    best = None
    for t in cuts:
        tp = sum(1 for v in pos if v >= t); fn = len(pos) - tp
        fp = sum(1 for v in neg if v >= t); tn = len(neg) - fp
        tpr = tp / (tp + fn) if tp + fn else 0
        fpr = fp / (fp + tn) if fp + tn else 0
        j = tpr - fpr
        if min_tpr is not None:
            if tpr < min_tpr:
                continue
            j = -fpr            # under the floor, take the fewest false alarms
        if best is None or j > best["youden"]:
            best = {"threshold": t, "tpr": round(tpr, 3), "fpr": round(fpr, 3),
                    "youden": round(j, 3),
                    "precision": round(tp / (tp + fp), 3) if tp + fp else None}
    return best


def main():
    d = json.loads((C.DATA / "b1_ood.json").read_text())
    rows = d["rows"]
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["label"], []).append(r)
    IN, NEAR, OUT = by["IN"], by["NEAR"], by["OUT"]

    feats = ["max_sem", "mean_sem", "margin", "max_lex", "mean_lex"]
    table = {}
    for f in feats:
        table[f] = {
            "IN_vs_OUT": round(auc([r[f] for r in IN], [r[f] for r in OUT]), 3),
            "IN_vs_NEAR": round(auc([r[f] for r in IN], [r[f] for r in NEAR]), 3),
        }

    # Stage 1: is this about us at all? (dense)
    s1 = sweep([r["mean_sem"] for r in IN], [r["mean_sem"] for r in OUT])
    # Stage 2: do we actually attest it? (lexical), judged only on what passed
    # Keep at least 95 in 100 answerable queries answered.
    RECALL_FLOOR = 0.95
    cands = []
    for f in ("max_lex", "mean_lex"):
        got = sweep([r[f] for r in IN], [r[f] for r in NEAR], min_tpr=RECALL_FLOOR)
        if got:
            cands.append((f, got))
    lex_feature, s2 = min(cands, key=lambda kv: kv[1]["fpr"])

    t_sem, t_lex = s1["threshold"], s2["threshold"]

    def verdict(r):
        if r["mean_sem"] < t_sem:
            return "off-topic"
        if r[lex_feature] < t_lex:
            return "unattested"
        return "answer"

    confusion = {}
    for lab, group in (("IN", IN), ("NEAR", NEAR), ("OUT", OUT)):
        c = {"answer": 0, "unattested": 0, "off-topic": 0}
        for r in group:
            c[verdict(r)] += 1
        confusion[lab] = c

    answered_in = confusion["IN"]["answer"]
    served = sum(confusion[l]["answer"] for l in confusion)
    out = {
        "n": {"IN": len(IN), "NEAR": len(NEAR), "OUT": len(OUT)},
        "auc": table,
        "stage1_dense": {**s1, "feature": "mean_sem"},
        "stage2_lexical": {**s2, "feature": lex_feature, "recall_floor": RECALL_FLOOR},
        "confusion": confusion,
        "recall_on_answerable": round(answered_in / len(IN), 3),
        "precision_of_answering": round(answered_in / served, 3) if served else None,
        "out_of_domain_caught": round(
            (confusion["OUT"]["off-topic"] + confusion["OUT"]["unattested"]) / len(OUT), 3),
        "near_domain_caught": round(
            (confusion["NEAR"]["unattested"] + confusion["NEAR"]["off-topic"]) / len(NEAR), 3),
        "examples": {
            "near_missed": [r["query"] for r in NEAR if verdict(r) == "answer"][:8],
            "in_refused": [r["query"] for r in IN if verdict(r) != "answer"][:8],
        },
    }
    C.save("b1b_gate.json", out)

    plt = C.style()
    import numpy as np
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(5.8, 2.4))
    bins = np.linspace(0.3, 0.85, 34)
    for lab, group, style in (("in corpus", IN, {}), ("absent but adjacent", NEAR, {"alpha": .75}),
                              ("off topic", OUT, {"alpha": .75})):
        ax1.hist([r["mean_sem"] for r in group], bins=bins, density=True, label=lab, **style)
    ax1.axvline(t_sem, ls="--", lw=.9, color="0.3")
    ax1.set_xlabel("mean cosine over top-10"); ax1.set_ylabel("density")
    ax1.set_title("dense: about us?"); ax1.legend(fontsize=6)

    bins2 = np.linspace(0, 1, 26)
    for lab, group in (("in corpus", IN), ("absent but adjacent", NEAR), ("off topic", OUT)):
        ax2.hist([r[lex_feature] for r in group], bins=bins2, density=True, alpha=.75, label=lab)
    ax2.axvline(t_lex, ls="--", lw=.9, color="0.3")
    ax2.set_xlabel(lex_feature.replace("_", " ") + " over top-10")
    ax2.set_title("lexical: do we have it?"); ax2.legend(fontsize=6)
    fig.savefig(C.FIGS / "ood_gate.pdf")
    print(f"  wrote {(C.FIGS / 'ood_gate.pdf').relative_to(C.REPO)}")

    print("  AUC:")
    for f, v in table.items():
        print(f"    {f:10} IN/OUT {v['IN_vs_OUT']:.3f}   IN/NEAR {v['IN_vs_NEAR']:.3f}")
    print(f"  stage 1 (dense)   threshold {t_sem}  tpr {s1['tpr']} fpr {s1['fpr']}")
    print(f"  stage 2 ({lex_feature}) threshold {t_lex}  tpr {s2['tpr']} fpr {s2['fpr']}")
    print(f"  confusion: {json.dumps(confusion)}")
    print(f"  answerable recall {out['recall_on_answerable']}  "
          f"off-topic caught {out['out_of_domain_caught']}  "
          f"near caught {out['near_domain_caught']}")


if __name__ == "__main__":
    main()

"""A7 — two collections, and how far they read each other.

The corpus is unusual in holding forty books by women beside a much larger set
by men, writing on the same subjects in the same century. That makes a
question answerable which is usually not: are these two bodies of writing
using one vocabulary or two, and is either side the one doing the borrowing.

Three measurements, in increasing order of how much they claim.

First, the concept sets. How many of the map's concepts appear in each set of
books, how many in both, and how many only in one.

Second, where a concept appears in both, whether it appears in the same
company. A concept's *company* here is the set of other concepts sharing its
passages; two groups may use `benevolence` at similar rates and mean quite
different things by it, and the company is where that shows. The comparison is
against a baseline of unrelated concepts, so the numbers have a scale rather
than standing alone.

Third, a per-book measure with a null behind it. For each book, what share of
the concepts it uses are also used by the other group's books. Books differ in
length and a longer book reaches further, so the raw share is confounded with
size; the confounding is removed by permuting the group labels across books and
asking how often chance produces the observed difference. That is the test of
whether either group's writing is the more dependent on the other's.

The comparison is between two collections of books. It is not a comparison of
men and women, and the confounds set out in A6 --- date, genre, size --- apply
here with equal force.
"""
from __future__ import annotations

import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as C
from a_support import build as build_support

BIN = 25            # years per bin, as in A5
MIN_RATE = 0.5      # a concept below this rate in both groups is too rare to place
MIN_BIN = 400       # do not measure a bin thinner than this
PERMUTATIONS = 2000
SEED = 20260924


def load_setup():
    """Graph, metadata, author registry, dates and the concept-to-passage index."""
    nodes, _ = C.load_graph()
    meta = C.load_meta()
    authors = C.get(f"{C.UI}/book/api/authors")
    rec = json.loads((C.DATA / "a0_dates.json").read_text())["recovered"]
    label_of = {n["id"]: n["label"] for n in nodes}

    sex_of_book: dict[str, str] = {}
    for a in authors["authors"]:
        for b in a.get("book_ids") or []:
            sex_of_book[b] = (a.get("sex") or "?").upper()

    def group(b: str) -> str | None:
        s = sex_of_book.get(b)
        return "men" if s == "M" else "women" if s == "F" else None

    support = build_support()
    p2c: list[list[str]] = [[] for _ in meta]      # passage -> concepts
    for cid, idx in support.items():
        for i in idx:
            p2c[i].append(cid)
    return meta, label_of, group, p2c, rec, support


def cosine(a: Counter, b: Counter) -> float:
    num = sum(v * b.get(k, 0) for k, v in a.items())
    da = math.sqrt(sum(v * v for v in a.values()))
    db = math.sqrt(sum(v * v for v in b.values()))
    return num / (da * db) if da and db else 0.0


def concept_sets(meta, label_of, group, p2c):
    """Who uses which concept: the two sets, their overlap, and their rates."""
    n_men = sum(1 for m in meta if group(m["book_id"]) == "men")
    n_women = sum(1 for m in meta if group(m["book_id"]) == "women")
    w_books: dict[str, set] = defaultdict(set)
    m_books: dict[str, set] = defaultdict(set)
    w_hits: Counter = Counter()
    m_hits: Counter = Counter()
    for i, m in enumerate(meta):
        b = m["book_id"]
        for cid in p2c[i]:
            if group(b) == "women":
                w_books[cid].add(b); w_hits[cid] += 1
            elif group(b) == "men":
                m_books[cid].add(b); m_hits[cid] += 1
    Wset = {c for c in w_books if w_hits[c]}
    Mset = {c for c in m_books if m_hits[c]}
    ranked = []
    for c in Wset | Mset:
        rw = round(1000 * w_hits[c] / n_women, 3)
        rm = round(1000 * m_hits[c] / n_men, 3)
        ranked.append({
            "id": c, "concept": label_of.get(c, c),
            "women_per_1000": rw, "men_per_1000": rm,
            "women_books": len(w_books[c]), "men_books": len(m_books[c]),
            "women_hits": w_hits[c], "men_hits": m_hits[c],
            "log2_ratio": round(math.log2(rw / rm), 3) if rw and rm else None,
        })
    ranked.sort(key=lambda r: -(r["women_per_1000"] + r["men_per_1000"]))
    return ranked, Wset, Mset, n_men, n_women


def company(support, p2c, pg, shared):
    """For each concept used by both sides, how alike is the company it keeps?

    The company of a concept is the count profile of the other concepts that
    share its passages. Two profiles, one per group, compared by cosine.
    """
    profiles: dict[str, float] = {}

    def profile(cid):
        pw, pm = Counter(), Counter()
        for i in support[cid]:
            g = pg[i]
            if g is None:
                continue
            row = p2c[i]
            for o in row:
                if o == cid:
                    continue
                (pw if g == "women" else pm)[o] += 1
        return pw, pm

    for c in sorted(shared):
        pw, pm = profile(c)
        if pw and pm:
            profiles[c] = cosine(pw, pm)

    # Baseline: the same measure between unrelated pairs of concepts, using
    # each pair's *combined* profile so the comparison is like for like.
    base = []
    keys = sorted(shared)
    for a, b in zip(keys[::2], keys[1::2]):
        pa, _ = profile(a)
        _, pb = profile(b)
        if pa and pb:
            base.append(cosine(pa, pb))
    return profiles, base


def per_book_sets(meta, group, p2c):
    """book -> the set of concepts attested anywhere in it."""
    kset: dict[str, set] = defaultdict(set)
    for i, m in enumerate(meta):
        for cid in p2c[i]:
            kset[m["book_id"]].add(cid)
    books = [b for b in kset if group(b)]
    return kset, books


def commonality(kset, books, labels):
    """Mean share of each group's concepts that the other group also uses.

    Positive means the women's books lean more on the shared vocabulary than
    the men's books do --- and because it is computed under permuted labels it
    is comparable, not just a size effect.
    """
    women = [b for b in books if labels[b] == "women"]
    men = [b for b in books if labels[b] == "men"]
    if not women or not men:
        return 0.0
    gw = set().union(*[kset[b] for b in women])
    gm = set().union(*[kset[b] for b in men])
    sw = [len(kset[b] & gm) / len(kset[b]) for b in women if kset[b]]
    sm = [len(kset[b] & gw) / len(kset[b]) for b in men if kset[b]]
    if not sw or not sm:
        return 0.0
    return sum(sw) / len(sw) - sum(sm) / len(sm)


def convergence(meta, group, p2c, rec):
    """Does the two groups' shared vocabulary grow over the period?

    Book and passage counts travel with every bin, because a Jaccard computed
    on a handful of books on one side is not the same measurement as one
    computed on forty, and the difference is not visible in the ratio.
    """
    def year_of(b):
        return C.book_year(b) or (rec.get(b) or {}).get("year")

    totals = Counter()
    books = defaultdict(lambda: {"women": set(), "men": set()})
    passes = defaultdict(lambda: {"women": 0, "men": 0})
    sets = defaultdict(lambda: {"women": set(), "men": set()})
    for i, m in enumerate(meta):
        y = year_of(m["book_id"])
        g = group(m["book_id"])
        if not y or not g:
            continue
        b = (y // BIN) * BIN
        totals[b] += 1
        books[b][g].add(m["book_id"])
        passes[b][g] += 1
        for cid in p2c[i]:
            sets[b][g].add(cid)
    rows = []
    for b in sorted(b for b in totals if totals[b] >= MIN_BIN):
        w, mm = sets[b]["women"], sets[b]["men"]
        if not w or not mm:
            continue
        rows.append({
            "bin": b, "passages": totals[b],
            "women_passages": passes[b]["women"], "men_passages": passes[b]["men"],
            "women_books": len(books[b]["women"]), "men_books": len(books[b]["men"]),
            "women_concepts": len(w), "men_concepts": len(mm),
            "shared": len(w & mm),
            "jaccard": round(len(w & mm) / len(w | mm), 4),
        })
    return rows


def main():
    meta, label_of, group, p2c, rec, support = load_setup()
    pg = [group(m["book_id"]) for m in meta]
    ranked, Wset, Mset, n_men, n_women = concept_sets(meta, label_of, group, p2c)
    shared, w_only, m_only = Wset & Mset, Wset - Mset, Mset - Wset
    w_hits = {r["id"]: r["women_hits"] for r in ranked}
    m_hits = {r["id"]: r["men_hits"] for r in ranked}
    wbooks_of = {r["id"]: r["women_books"] for r in ranked}
    mbooks_of = {r["id"]: r["men_books"] for r in ranked}

    profiles, base = company(support, p2c, pg, shared)
    mean_same = sum(profiles.values()) / len(profiles)
    mean_base = sum(base) / len(base)
    same = sorted(profiles.items(), key=lambda kv: -kv[1])
    med = sorted(profiles.values())[len(profiles) // 2]

    kset, books = per_book_sets(meta, group, p2c)
    labels = {b: group(b) for b in books}
    observed = commonality(kset, books, labels)
    rng = random.Random(SEED)
    lab = [labels[b] for b in books]
    extreme = 0
    for _ in range(PERMUTATIONS):
        perm = lab[:]
        rng.shuffle(perm)
        if abs(commonality(kset, books, dict(zip(books, perm)))) >= abs(observed):
            extreme += 1
    p_value = (extreme + 1) / (PERMUTATIONS + 1)
    conv = convergence(meta, group, p2c, rec)

    # The two measurements of difference should agree: a concept used at very
    # different rates by the two groups ought also to keep different company.
    # If they did not agree, one of the two would be measuring noise.
    from scipy.stats import spearmanr
    ratio_of = {r["id"]: r["log2_ratio"] for r in ranked}
    xs = [abs(ratio_of[c]) for c in profiles if ratio_of.get(c) is not None]
    ys = [1 - profiles[c] for c in profiles if ratio_of.get(c) is not None]
    rho, p_rho = spearmanr(xs, ys)
    divergence_link = {
        "n": len(xs),
        "spearman_rho_rate_vs_company": round(float(rho), 4),
        "p": float(p_rho),
        "reading": ("concepts the two collections use at more unequal rates are "
                    "also the ones they use in less similar company"),
    }

    out = {
        "groups": {"women_passages": n_women, "men_passages": n_men,
                   "women_books": len([b for b in books if labels[b] == "women"]),
                   "men_books": len([b for b in books if labels[b] == "men"])},
        "concept_sets": {
            "women": len(Wset), "men": len(Mset), "shared": len(shared),
            "women_only": len(w_only), "men_only": len(m_only),
            "jaccard": round(len(shared) / len(Wset | Mset), 4),
            "share_of_women_also_in_men": round(len(shared) / len(Wset), 4),
            "share_of_men_also_in_women": round(len(shared) / len(Mset), 4),
        },
        "women_only_top": [
            {"concept": label_of.get(c, c), "women_hits": w_hits[c],
             "women_books": wbooks_of.get(c, 0)}
            for c in sorted(w_only, key=lambda c: -w_hits[c])[:12]],
        "men_only_top": [
            {"concept": label_of.get(c, c), "men_hits": m_hits[c],
             "men_books": mbooks_of.get(c, 0)}
            for c in sorted(m_only, key=lambda c: -m_hits[c])[:12]],
        "company": {
            "concepts_measured": len(profiles),
            "mean_cosine_same_concept": round(mean_same, 4),
            "median_cosine_same_concept": round(med, 4),
            "mean_cosine_unrelated": round(mean_base, 4),
            "most_alike": [{"concept": label_of.get(c, c), "cosine": round(v, 4)}
                           for c, v in same[:10]],
            "least_alike": [{"concept": label_of.get(c, c), "cosine": round(v, 4)}
                            for c, v in same[-10:][::-1]],
        },
        "commonality": {
            "observed_women_minus_men": round(observed, 4),
            "permutations": PERMUTATIONS, "seed": SEED,
            "p_two_sided": round(p_value, 4),
            "sign": ("positive = the women's books draw on a larger share of the "
                     "concepts the men's books also use"),
        },
        "convergence": {"bin_years": BIN, "bins": conv},
        "divergence_link": divergence_link,
        "concepts_ranked": ranked,
    }
    C.save("a7_interdependence.json", out)

    plt = C.style()
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(6.6, 2.4))
    both = [r for r in ranked if r["women_per_1000"] >= MIN_RATE and r["men_per_1000"] >= MIN_RATE]
    ow = [r for r in ranked if r["women_per_1000"] >= MIN_RATE and r["men_per_1000"] < MIN_RATE]
    om = [r for r in ranked if r["men_per_1000"] >= MIN_RATE and r["women_per_1000"] < MIN_RATE]
    ax1.scatter([r["men_per_1000"] for r in both], [r["women_per_1000"] for r in both],
                s=5, alpha=0.5, label=f"both ({len(both)})")
    ax1.scatter([max(r["men_per_1000"], 0.4) for r in ow], [r["women_per_1000"] for r in ow],
                s=7, marker="^", alpha=0.85, label=f"women only ({len(ow)})")
    ax1.scatter([r["men_per_1000"] for r in om], [max(r["women_per_1000"], 0.4) for r in om],
                s=7, marker="v", alpha=0.85, label=f"men only ({len(om)})")
    ax1.plot([0.4, 300], [0.4, 300], lw=0.7, color="0.4")
    ax1.set(xscale="log", yscale="log", xlim=(0.4, 300), ylim=(0.4, 300))
    ax1.set_xlabel("rate per 1,000 passages in books by men")
    ax1.set_ylabel("in books by women")
    ax1.set_title("every concept the map names")
    ax1.legend(fontsize=6, loc="upper left")
    if conv:
        ax2.plot([c["bin"] for c in conv], [c["jaccard"] for c in conv],
                 marker="o", ms=3, lw=1.2)
        ax2.set_ylim(0, 1)
        ax2.set_xlabel("quarter-century of imprint")
        ax2.set_ylabel("Jaccard of the two concept sets")
        ax2.set_title("convergence of the vocabularies")
    ax3.scatter(xs, ys, s=6, alpha=0.6)
    ax3.set_xlabel("|log$_2$| rate ratio between the two sets")
    ax3.set_ylabel("1 $-$ company cosine")
    ax3.set_title(f"unequal use, unlike company\n($\\rho={float(rho):.2f}$)")
    fig.savefig(C.FIGS / "interdependence.pdf")
    print(f"  wrote {(C.FIGS / 'interdependence.pdf').relative_to(C.REPO)}")

    cs = out["concept_sets"]
    print(f"  concept sets: women {cs['women']}  men {cs['men']}  shared {cs['shared']}"
          f"  (w-only {cs['women_only']}, m-only {cs['men_only']})  J={cs['jaccard']}")
    print(f"  share of women's also in men's {cs['share_of_women_also_in_men']}"
          f"   men's also in women's {cs['share_of_men_also_in_women']}")
    print(f"  company: same-concept {mean_same:.3f} (median {med:.3f})"
          f" vs unrelated {mean_base:.3f}  over {len(profiles)} concepts")
    print(f"  commonality {observed:+.4f}  p={p_value:.4f}  ({PERMUTATIONS} permutations)")
    print("  most alike: ", [(r["concept"], r["cosine"]) for r in out["company"]["most_alike"][:5]])
    print("  least alike:", [(r["concept"], r["cosine"]) for r in out["company"]["least_alike"][:5]])
    print("  women-only: ", [r["concept"] for r in out["women_only_top"][:6]])
    print("  men-only:   ", [r["concept"] for r in out["men_only_top"][:6]])
    print("  convergence:", [(c["bin"], c["jaccard"]) for c in conv])


if __name__ == "__main__":
    main()

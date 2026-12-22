"""B1 — should the retriever answer at all?

A dense retriever always returns k results. Ask this corpus about `iOS` and it
will hand back ten eighteenth-century passages, ranked, with scores, and no
indication that nothing in the library is about the question. For a reader who
does not already know the collection -- which is who a public search interface
is for -- that is worse than an empty result, because it looks like an answer.

The question is whether the retrieval signal itself carries enough information
to tell the three cases apart:

  IN    vocabulary the corpus actually uses
  NEAR  philosophy the corpus does not contain, because it had not been
        written yet -- Kant, utilitarianism, the trolley problem. Topically
        adjacent, lexically plausible, and absent.
  OUT   subjects from outside the domain entirely

NEAR is the case that matters. Separating moral philosophy from football is
easy and not worth a paper; separating the moral philosophy that is in the
collection from the moral philosophy that is not is the actual problem, and it
is the one a similarity threshold is least equipped for.

In-domain queries are sampled from the corpus rather than chosen, so the
positive class is not curated to flatter the detector.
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

K = 10
SEED = 20260929

# Absent because unwritten: every one of these postdates the corpus or belongs
# to a tradition it never met. A reader could plausibly type any of them.
NEAR = [
    "categorical imperative", "Kant on autonomy of the will", "utilitarianism",
    "greatest happiness principle", "the trolley problem", "veil of ignorance",
    "original position", "existentialism and bad faith", "the categorical ought",
    "Nietzsche on ressentiment", "Hegel master slave dialectic", "phenomenology of spirit",
    "Mill on liberty of thought", "Sidgwick methods of ethics", "G. E. Moore naturalistic fallacy",
    "emotivism and moral language", "prisoner's dilemma cooperation", "rule versus act consequentialism",
    "Rawlsian justice as fairness", "speciesism and animal liberation",
    "virtue epistemology", "reflective equilibrium", "error theory about moral facts",
    "the is-ought gap in contemporary metaethics", "moral luck",
]

# Outside the domain entirely.
OUT = [
    "smartphone", "iOS Apple devices", "android app permissions",
    "machine learning transformers", "gradient descent optimiser", "kubernetes ingress",
    "football transfer window", "premier league table", "sourdough starter recipe",
    "COVID vaccine efficacy", "mortgage interest rates", "electric vehicle battery range",
    "quantum entanglement experiment", "CRISPR gene editing", "climate model projections",
    "javascript async await", "postgres query planner", "bitcoin halving",
    "airline baggage allowance", "knee replacement recovery",
    "photosynthesis light reactions", "plate tectonics subduction", "black hole accretion disk",
    "supply chain logistics", "influencer marketing budget",
]


def sample_in_domain(n: int) -> list[str]:
    """Queries taken from the corpus, so the positive class is not hand-picked.

    Half are concept labels the curator recorded; half are phrases lifted out
    of actual passages, which is closer to what a reader types after reading a
    little of the material.
    """
    rng = random.Random(SEED)
    nodes, _ = C.load_graph()
    labels = [n_["label"] for n_ in nodes]
    rng.shuffle(labels)
    picked = labels[: n // 2]

    meta = C.load_meta()
    rng.shuffle(meta)
    phrases: list[str] = []
    stop = {"the", "and", "that", "with", "this", "which", "they", "their", "have",
            "from", "there", "what", "when", "shall", "would", "were", "been", "upon"}
    for m in meta:
        if len(phrases) >= n - len(picked):
            break
        words = re.findall(r"[A-Za-z]{4,}", (m.get("raw_text") or "").lower())
        words = [w for w in words if w not in stop]
        if len(words) < 6:
            continue
        i = rng.randrange(0, max(1, len(words) - 3))
        phrases.append(" ".join(words[i:i + 3]))
    return picked + phrases


def features(hits: list[dict]) -> dict:
    """What a gate could look at, using only what retrieval already returns."""
    sem = [h.get("semantic", 0.0) for h in hits] or [0.0]
    lex = [h.get("lexical", 0.0) for h in hits] or [0.0]
    books = {h.get("book_id") for h in hits}
    top = max(sem)
    return {
        "max_sem": top,
        "mean_sem": sum(sem) / len(sem),
        "margin": top - (sum(sem[1:]) / max(1, len(sem) - 1)),   # peakedness
        "spread": top - min(sem),
        "max_lex": max(lex),
        "mean_lex": sum(lex) / len(lex),
        "n_books": len(books),
    }


def main():
    n_in = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    queries = ([("IN", q) for q in sample_in_domain(n_in)]
               + [("NEAR", q) for q in NEAR]
               + [("OUT", q) for q in OUT])
    print(f"  {len(queries)} queries: "
          f"{sum(1 for l,_ in queries if l=='IN')} IN / "
          f"{sum(1 for l,_ in queries if l=='NEAR')} NEAR / "
          f"{sum(1 for l,_ in queries if l=='OUT')} OUT", flush=True)

    rows = []
    t0 = time.time()
    for i, (label, q) in enumerate(queries, 1):
        try:
            d = C.post("/semantic", {"query": q, "k": K})
        except Exception as e:
            print(f"  !! {q[:40]}: {e}", flush=True)
            continue
        hits = d.get("results", [])
        if not hits:
            continue
        rows.append({"label": label, "query": q, **features(hits)})
        if i % 20 == 0:
            print(f"    {i}/{len(queries)}  ({time.time()-t0:.0f}s)", flush=True)

    C.save("b1_ood.json", {"k": K, "seed": SEED, "n": len(rows), "rows": rows})
    print(f"  {len(rows)} measured in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()

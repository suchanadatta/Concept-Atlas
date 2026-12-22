# Evaluation

The scripts in `analysis/` measure retrieval over the passage index and the 202-concept graph in
`concept_maps/final/`. Their results are committed in `data/`, so you can read them without
running anything.

## Run them

From the repository root, after `bash scripts/bootstrap.sh`:

```bash
uv pip install --python .venv/bin/python matplotlib scipy networkx
bash scripts/start.sh                 # a4, b1 and b3 query the search service on :8790
cd evaluation/analysis
../../.venv/bin/python b3_knownitem.py
```

A script rewrites its file in `data/`; figures go to `figures/`.

## What measures what

| question | script | results |
|---|---|---|
| composition of the corpus | `a1_corpus.py` | `a1_corpus.json` |
| publication years read from the title pages, and how accurate that is | `a0_dates.py`, `a0b_date_validation.py` | `a0_dates.json`, `a0b_date_validation.json` |
| known-item retrieval (BM25, dense, hybrid), and the effect of modernised spelling | `b3_knownitem.py` | `b3_knownitem.json` |
| telling in-corpus queries from off-topic and absent ones | `b1_ood.py`, then `b1b_gate.py` | `b1_ood.json`, `b1b_gate.json` |
| how far BM25 and dense retrieval overlap on topical queries | `a4_retrieval.py` | `a4_retrieval.json` |
| concept labels as queries, with each concept's cited passages as relevance judgments | `b3_effectiveness.py` | `b3_effectiveness.json` |
| shape of the concept graph | `a2_graph.py` | `a2_graph.json` |
| do linked concepts sit closer in vector space, by relation type | `a3_map_vs_vectors.py` | `a3_map_vs_vectors.json` |
| vocabulary over time | `a5_diachrony.py` | `a5_diachrony.json` |
| women's and men's works: who uses which concepts, and how | `a6_authorship.py`, `a7_interdependence.py` | `a6_authorship.json`, `a7_interdependence.json` |

`a_support.py` (which passages mention each concept) and `common.py` are shared by the others.

## Queries

- [`data/query.tsv`](../data/query.tsv): the research queries written by the domain experts.
- [`concept_maps/final/query_concept_map.json`](../concept_maps/final/query_concept_map.json): each
  of those queries mapped to concepts and passages. The app lists them under **Queries** on the
  concept map, and its **Written by** filter restricts a query's graph to works by women or by men.
- The known-item fragments, the in-corpus and off-topic queries and the topical queries are
  generated or listed by the scripts themselves, and recorded in their results.

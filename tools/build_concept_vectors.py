#!/usr/bin/env python3
"""Embed the concept map's concepts with Jasper, ahead of the search server.

The search server embeds the rebuilt map's concepts itself when it starts and
again when a new round is built (tools/jasper_search_server_v2.py,
`concept_vectors`), caching each vector by its text in
models/jasper_index/atlas_concepts_cache.npz. Running this first fills that
cache, so the server starts without the wait:

    .venv/bin/python tools/build_concept_vectors.py [cuda|cpu]

Each concept is embedded as "label. definition", on the document side, which
is what query -> concept matching has always compared against.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

REPO = Path(__file__).resolve().parent.parent
MODEL = REPO / "models" / "Jasper-Token-Compression-600M"


def main():
    import torch
    from sentence_transformers import SentenceTransformer

    import atlas_map
    from jasper_search_server_v2 import CONCEPT_CACHE, concept_vectors

    if not atlas_map.available():
        sys.exit(f"{atlas_map.GRAPH} is missing: run 'concept_maps/graph-ui/prepare_atlas.py' first")
    device = sys.argv[1] if len(sys.argv) > 1 else ("cuda" if torch.cuda.is_available() else "cpu")
    dtype = torch.bfloat16 if device == "cuda" else torch.float32
    model = SentenceTransformer(str(MODEL), model_kwargs={"torch_dtype": dtype, "attn_implementation": "sdpa",
                                                          "trust_remote_code": True},
                                trust_remote_code=True, device=device)
    nodes = atlas_map.graph()["nodes"]
    V, ids = concept_vectors(nodes, model)
    print(f"{len(ids)} concept vectors ({V.shape[1]} dims) cached in {CONCEPT_CACHE}")


if __name__ == "__main__":
    main()

"""Where the concept-atlas pipeline reads and writes.

REPO     the code repository (this checkout)
KG       the working folder: reading texts, waves, maps, the final atlas.
         $BMORAL_KG2, else a sibling of the checkout named <checkout>-kg2.
         It grows to several GB, which is why it is outside the repository.
PROMPTS  the prompt templates every worker is given (prompts/kg2 in the repo)
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KG2 = REPO / "tools" / "kg2"
KG = Path(os.environ.get("BMORAL_KG2") or REPO.parent / f"{REPO.name}-kg2")
PROMPTS = REPO / "prompts" / "kg2"

#!/usr/bin/env bash
# From a fresh clone to a working Concept Atlas.
#
#   bash scripts/bootstrap.sh
#
# Installs the Python packages, downloads the dataset from Hugging Face and
# builds the app's data. Safe to run again: finished work is kept.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== 1/3 Python packages (uv)"
[ -d .venv ] || uv venv --python 3.12
uv pip install -r pyproject.toml --python .venv/bin/python

echo "== 2/3 dataset: OCR, texts, atlas, passage index, embedding model (about 1.7 GB)"
.venv/bin/python scripts/fetch_data.py

echo "== 3/3 the app's data, from the atlas"
(cd "concept_maps/graph-ui" && ../../.venv/bin/python prepare_atlas.py)

[ -f .env ] || { cp .env.example .env; echo "wrote .env: add a model endpoint and key there to use Ask and Debate"; }
echo
echo "Ready:  bash scripts/start.sh     then open http://localhost:8788"
echo "To see the scanned pages in the app, add the PDFs (6.2 GB):  .venv/bin/python scripts/fetch_data.py pdfs"

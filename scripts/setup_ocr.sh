#!/usr/bin/env bash
# Install what the OCR needs, once. Needs an NVIDIA GPU and uv.
#
#   bash scripts/setup_ocr.sh
#
#  1. the GLM-OCR toolkit at the commit the corpus was read with, plus this
#     project's patch (ocr/glm-ocr-bmoral.patch): one JSON line per page with
#     block boxes in PDF points, page-number and two-up-sheet detection
#  2. vLLM, transformers, the toolkit and docTR (word boxes), into .venv
#  3. the GLM-OCR weights (public, zai-org/GLM-OCR), into models/GLM-OCR
set -euo pipefail
cd "$(dirname "$0")/.."
COMMIT=cef4d0ea120d1741f5cefe8985eee45f6c8eff1d

echo "== 1/3 GLM-OCR toolkit @ ${COMMIT:0:7} + patch"
if [ ! -d GLM-OCR ]; then
  git clone https://github.com/zai-org/GLM-OCR.git GLM-OCR
  git -C GLM-OCR checkout -q "$COMMIT"
  git -C GLM-OCR apply --whitespace=nowarn "$PWD/ocr/glm-ocr-bmoral.patch"
else
  echo "GLM-OCR/ is already here, left as it is"
fi

echo "== 2/3 Python packages"
[ -d .venv ] || uv venv --python 3.12
uv pip install --python .venv/bin/python vllm "transformers>=5.3.0"
uv pip install --python .venv/bin/python -e "./GLM-OCR[all]" python-doctr

echo "== 3/3 weights"
.venv/bin/python - <<'PY'
from huggingface_hub import snapshot_download
print(snapshot_download("zai-org/GLM-OCR", local_dir="models/GLM-OCR"))
PY
echo "done. Next: bash scripts/run_ocr.sh <folder of PDFs> <output folder>"

#!/usr/bin/env bash
# OCR a folder of PDFs into the corpus format, the way the 129 volumes were read.
#
#   bash scripts/run_ocr.sh <pdf_dir> <out_dir>
#   bash scripts/run_ocr.sh data/full_set_pdfs/pdf outputs/full_set
#   bash scripts/run_ocr.sh data/BMoral_pdf_collection outputs/corpus
#
# Steps: serve GLM-OCR with vLLM -> read every page (layout, text) -> stop vLLM
# -> paragraphs -> word boxes (docTR) -> filter -> validate.
# Each book gets <out_dir>/.../<BOOK>/<BOOK>.pages.jsonl, .json, _model.json, .md.
# Run scripts/setup_ocr.sh once before this.
#
# Settings (environment):
#   OCR_PORT=8080       port for vLLM
#   OCR_GPU_UTIL=0.3    share of GPU memory vLLM may take
#   OCR_CONFIG=config.yaml
#   CUDA_HOME           a CUDA 12+ toolkit, if the nvcc on PATH is older (vLLM compiles with it)
set -euo pipefail
[ $# -eq 2 ] || { sed -n '2,20p' "$0"; exit 2; }
IN="$(realpath "$1")"; mkdir -p "$2"; OUT="$(realpath "$2")"
cd "$(dirname "$0")/.."
PORT="${OCR_PORT:-8080}"; UTIL="${OCR_GPU_UTIL:-0.3}"; CONFIG="${OCR_CONFIG:-config.yaml}"
LOGS="$OUT/_logs"; mkdir -p "$LOGS"
PY=.venv/bin/python
export DOCTR_CACHE_DIR="$PWD/models/doctr"

[ -n "${CUDA_HOME:-}" ] && export PATH="$CUDA_HOME/bin:$PATH"
if command -v nvcc >/dev/null; then
  V=$(nvcc --version | sed -n 's/.*release \([0-9]*\).*/\1/p')
  [ "${V:-0}" -ge 12 ] || { echo "nvcc on PATH is CUDA $V; vLLM needs 12 or newer. Set CUDA_HOME to a newer toolkit." >&2; exit 1; }
fi
if curl -fs -o /dev/null "http://127.0.0.1:$PORT/health"; then
  echo "port $PORT already serves something; set OCR_PORT to a free port" >&2; exit 1
fi
echo "== 1/6 starting vLLM on :$PORT  (log: $LOGS/vllm.log)"
.venv/bin/vllm serve models/GLM-OCR --host 127.0.0.1 --port "$PORT" --served-model-name glm-ocr \
  --max-model-len 16384 --gpu-memory-utilization "$UTIL" > "$LOGS/vllm.log" 2>&1 &
VLLM=$!
stop_vllm() { kill "$VLLM" 2>/dev/null || true; wait "$VLLM" 2>/dev/null || true; }
trap stop_vllm EXIT
for _ in $(seq 1 180); do
  curl -fs -o /dev/null "http://127.0.0.1:$PORT/health" && break
  kill -0 "$VLLM" 2>/dev/null || { echo "vLLM stopped:" >&2; tail -20 "$LOGS/vllm.log" >&2; exit 1; }
  sleep 5
done
curl -fs -o /dev/null "http://127.0.0.1:$PORT/health" || { echo "vLLM did not come up in 15 minutes" >&2; exit 1; }

echo "== 2/6 reading the pages  (log: $LOGS/parse.log)"
.venv/bin/glmocr parse "$IN" --output "$OUT" --config "$CONFIG" \
  --set pipeline.ocr_api.api_port "$PORT" > "$LOGS/parse.log" 2>&1
stop_vllm; trap - EXIT
N=$(find "$OUT" -name '*.pages.jsonl' | wc -l)
[ "$N" -gt 0 ] || { echo "no page files written; see $LOGS/parse.log" >&2; exit 1; }
echo "   $N books read"

echo "== 3/6 paragraphs";  $PY tools/add_paragraphs.py --output "$OUT"
echo "== 4/6 word boxes  (log: $LOGS/words.log)"
$PY tools/word_map.py --jsonl "$OUT" --batch-size 16 > "$LOGS/words.log" 2>&1
echo "== 5/6 filtering word boxes"; $PY tools/refilter_words.py --output "$OUT"
echo "== 6/6 validating"; $PY tools/validate_jsonl.py --jsonl "$OUT" --strict | tail -5
echo "done: $OUT"

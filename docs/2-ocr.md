# 2. OCR

You do not have to run this: the finished OCR of all 129 volumes is in the dataset
(`scripts/fetch_data.py ocr`). Run it to check our results or to add your own PDFs.

## What it does

| step | tool | result |
|---|---|---|
| layout | PP-DocLayoutV3, inside the GLM-OCR toolkit | regions in reading order, with their type |
| text | [GLM-OCR](https://huggingface.co/zai-org/GLM-OCR), served by vLLM, pages rendered at 300 dpi | the text of each region |
| page records | our patch, `ocr/glm-ocr-bmoral.patch` | one JSON line per page: boxes in PDF points, header/footer zones, printed page numbers, two-up sheets |
| paragraphs | `tools/add_paragraphs.py` | paragraph ranges in each block |
| word boxes | `tools/word_map.py` (docTR: `fast_base`, `crnn_mobilenet_v3_small`) | a box for every word it can align |
| filter, validate | `tools/refilter_words.py`, `tools/validate_jsonl.py` | bad boxes dropped, the format checked |

The original spelling is kept: *vertue*, *publick*, and long s where the model read it as *f*.

## Run it

You need an NVIDIA GPU with about 10 GB free and a CUDA toolkit of version 12 or newer.

```bash
bash scripts/setup_ocr.sh                       # once: toolkit + patch, packages, model weights

# the corpus itself
.venv/bin/python scripts/fetch_data.py pdfs
bash scripts/run_ocr.sh data/full_set_pdfs/pdf      outputs/full_set
bash scripts/run_ocr.sh data/BMoral_pdf_collection  outputs/corpus

# or your own PDFs
bash scripts/run_ocr.sh my_pdfs my_ocr
```

Write to a new folder if you want to compare with the published OCR rather than replace it.

| setting | default | |
|---|---|---|
| `OCR_PORT` | 8080 | port for vLLM |
| `OCR_GPU_UTIL` | 0.3 | share of the GPU's memory vLLM takes; 0.12 of an 80 GB card is enough |
| `CUDA_HOME` | | a CUDA 12+ toolkit, if the `nvcc` on your `PATH` is older |

`config.yaml` holds the OCR settings: resolution, layout thresholds, and
`book_sheet_overrides`, a short list of volumes scanned two pages to a sheet.
Logs go to `<output>/_logs/`.

## Check the result

```bash
.venv/bin/python tools/validate_jsonl.py --jsonl outputs/full_set --strict
.venv/bin/python tools/quality_checks.py --output outputs/full_set --books data/full_set_pdfs/pdf
```

## After adding books

Rebuild the passage index so search can find them (needs a GPU):

```bash
.venv/bin/python tools/build_jasper_index_v2.py --device cuda --batch 128
```

To bring them into the concept atlas, continue with [step 3](3-concept-atlas.md).

The scripts of the original runs, with their machine's paths, are kept for the record in
`archive/ocr_run_scripts/`; `scripts/run_ocr.sh` replaces them.

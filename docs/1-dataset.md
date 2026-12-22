# 1. The dataset

Everything the code reads or produced is in one Hugging Face dataset:
**[ShuvBan/bmoral-corpus](https://huggingface.co/datasets/ShuvBan/bmoral-corpus)** (27.6 GB; you rarely
need all of it).

## Download it into this repository

`scripts/fetch_data.py` downloads the parts you name, unpacks them where the code expects them,
and checks every restored file against the sha256 in the dataset's `MANIFEST.parquet`.

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -r pyproject.toml
.venv/bin/python scripts/fetch_data.py            # ocr texts atlas index model
```

| part | download | lands in | needed for |
|---|---|---|---|
| `ocr` | 180 MB | `outputs/corpus/`, `outputs/full_set/` (1.4 GB) | search, the reader, rebuilding anything |
| `texts` | 12 MB | `data/txt_books/` | the 68 typed editions |
| `atlas` | 11 MB | `../BMoral-kg2/atlas/atlas.json` (100 MB) | the concept map |
| `index` | 293 MB | `models/jasper_index_v2/`, `models/jasper_index/` | semantic search |
| `model` | 1.2 GB | `models/Jasper-Token-Compression-600M/` | semantic search (public model `infgrad/Jasper-Token-Compression-600M`) |
| `pdfs` | 6.2 GB | `data/BMoral_pdf_collection/`, `data/full_set_pdfs/pdf/` | page images in the app; running the OCR |
| `layout` | 20.2 GB | `outputs/*/…/layout_vis/` | inspecting the layout detection |

- Name parts to fetch only those: `fetch_data.py pdfs`.
- Files already present and correct are kept, so an interrupted download can be run again.
  Files of yours that differ are never replaced unless you pass `--force`.
- The atlas goes to a working folder beside the checkout, `<checkout>-kg2`. Set `BMORAL_KG2` to put it elsewhere.
- If the dataset asks for a login: `.venv/bin/hf auth login`, or set `HF_TOKEN`.
- Five volumes of Locke's correspondence come back with their line ends unified. The text is the same.

## Use it without this repository

```python
from datasets import load_dataset

concepts  = load_dataset("ShuvBan/bmoral-corpus", "atlas_concepts",  split="train")   # 5,343
relations = load_dataset("ShuvBan/bmoral-corpus", "atlas_relations", split="train")   # 28,140
pages     = load_dataset("ShuvBan/bmoral-corpus", "pages",           split="train")   # OCR text by page
```

The dataset card lists every table and folder. The whole atlas as one JSON document:

```bash
hf download ShuvBan/bmoral-corpus atlas/atlas.json.zst --repo-type dataset --local-dir .
zstd -d --long=27 atlas/atlas.json.zst
```

[tools/kg2/ATLAS_FORMAT.md](../tools/kg2/ATLAS_FORMAT.md) documents its fields.

## What a page of OCR looks like

Each scanned book has `<BOOK_ID>.pages.jsonl`, one JSON object per page:

- `blocks[]`: text, zone (body, header, footnote …), `bbox_pts` in PDF points, and `words[]`, each with its own box;
- `paragraphs[]` inside each block, as character ranges;
- `book_page_number` and `printed_page_number`, and whether the sheet shows two book pages.

Pages are counted from 0 in the files, and from 1 in the app.

## Building the dataset

`tools/build_hf_dataset.py` assembles the dataset from a full working tree and
`tools/upload_hf_dataset.py` uploads and verifies it. You need them only to publish your own version.

## Rights

The collection this project produced is released under CC BY 4.0 ([LICENSE-DATA](../LICENSE-DATA));
the code is GPL-3.0 ([LICENSE](../LICENSE)).

The scans and most typed texts are of works printed before 1800. Some sources are modern
scholarly editions (for example the Clarendon *Correspondence of John Locke*); their
text remains under the publishers' copyright, and nothing here grants a licence to it.
Check the edition before you redistribute a source.

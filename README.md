# Concept Atlas — Evidence-Grounded Conceptual Retrieval

A scholar's search system over British moral philosophy, 1650–1823, with concept graphs in which
every concept leads back to a quotation on its page.

This is the repository of the paper *Concept Atlas: Enabling Evidence-Grounded Retrieval for
Historical Philosophy*, by Suchana Datta, Shuvam Banerji Seal, Dwaipayan Roy and Ruth Boeker.

| | |
|---|---|
| **Code** (this repository) | OCR pipeline, passage index, the concept-atlas engine with every prompt, the web app, the evaluation scripts |
| **Data** ([ShuvBan/bmoral-corpus](https://huggingface.co/datasets/ShuvBan/bmoral-corpus) on Hugging Face) | scans, OCR, texts, the concept graphs, the passage index |
| **Live demo** | <https://concept-atlas.shares.zrok.io> |

## The collection and its two concept graphs

197 source files (129 scanned volumes with 27,105 page images, and 68 typed editions), 90,975
passages, by 9 women and 23 men together with some joint and anonymous works.

| graph | size | where |
|---|---|---|
| the curated graph evaluated in the paper | 202 concepts, 1,099 relations | [concept_maps/final/](concept_maps/final/) |
| the concept atlas, rebuilt from every source by DeepSeek agents over six rounds | 5,343 concepts, 28,140 relations, 11,675 claims | Hugging Face; built by [tools/kg2/](tools/kg2/) |

The app shows the atlas once it is downloaded, and the 202-concept graph otherwise.

## Demo video

A four-minute narrated tour of search, the page reader, the concept map and the chat.

https://github.com/user-attachments/assets/2e6774ef-952b-44ed-bfb2-39037f06e155

The 1080p file is in the repository ([docs/media/concept-atlas-demo.mp4](docs/media/concept-atlas-demo.mp4), 10 MB),
and a higher-bitrate copy (64 MB) is on the
[release page](https://github.com/suchanadatta/Concept-Atlas/releases/tag/demo-video-2026-12-16).
More [tool demo videos](https://u.pcloud.link/publink/show?code=kZ3wKhJZyDImvBlxTn7iOuTx6QOBIjLxuEaX).

## Quick start

You need Linux, [uv](https://docs.astral.sh/uv/), about 6 GB of disk, and ideally an NVIDIA GPU
(2 GB of its memory is enough; semantic search also runs on a CPU, slowly).

```bash
git clone --depth 1 https://github.com/suchanadatta/Concept-Atlas.git
cd Concept-Atlas
bash scripts/bootstrap.sh      # Python packages, dataset, app data
bash scripts/start.sh          # then open http://localhost:8788
```

`bootstrap.sh` downloads about 1.7 GB from Hugging Face and checks every file against its
sha256. To read the scanned pages in the app as well, add the PDFs (6.2 GB):

```bash
.venv/bin/python scripts/fetch_data.py pdfs
```

## Step by step

| you want to | read |
|---|---|
| 1. download the dataset, all or in part, and know what each file is | [docs/1-dataset.md](docs/1-dataset.md) |
| 2. run the OCR yourself, on these PDFs or your own | [docs/2-ocr.md](docs/2-ocr.md) |
| 3. see how the concept atlas was made by DeepSeek agents, and rebuild it | [docs/3-concept-atlas.md](docs/3-concept-atlas.md) |
| 4. run, configure and deploy the app (search, reader, map, Ask, Debate) | [docs/4-running.md](docs/4-running.md) |
| 5. rerun the retrieval and graph evaluation | [evaluation/](evaluation/) |
| read the prompts | [prompts/](prompts/) |

You can start at any step: the dataset has the finished output of every one.

```
PDF scans ──2──▶ OCR pages ─┐
                            ├─▶ reading texts ──3──▶ concept atlas ─┐
typed editions ─────────────┤                                       ├──4──▶ the app
                            └─▶ passage index ──────────────────────┘
```

## What is where

| path | contents |
|---|---|
| `scripts/` | `bootstrap.sh`, `start.sh`, `fetch_data.py` (dataset), `setup_ocr.sh` and `run_ocr.sh` (OCR), `export_prompts.py` |
| `ocr/` | our patch to the GLM-OCR toolkit |
| `tools/` | OCR post-processing and checks, index builders, the search and chat servers, the dataset builder |
| `tools/kg2/` | **the concept-atlas engine**: the driver, the agent runner, the checkers, the council, the merge |
| `prompts/` | every prompt: the agents that built the atlas, the messages they were sent, the chat agents |
| `concept_maps/graph-ui/` | the web app |
| `concept_maps/final/` | the 202-concept graph, its evidence and the research queries mapped onto it |
| `concept_maps/` (the rest) | schema, guides and verification reports of that graph |
| `evaluation/` | scripts and results for retrieval, graph–vector agreement and authorial groups |
| `data/query.tsv` | the research queries, each with a description of the information need |
| `data/author_detail.md`, `data/author_bio.tsv` | short biographies of the authors |
| `docs/` | the guides above |
| `archive/` | superseded: the scripts of the original OCR runs |
| `plans/` | working notes kept during the build; `kg2-STATE.md` is the log of the atlas run |

Downloaded and generated data (`outputs/`, `models/`, the texts and scans under `data/`) is not in
git: `scripts/fetch_data.py` restores it from Hugging Face.

## Licence and rights

The software is distributed under the [GNU General Public License v3.0](LICENSE). The collection (the
OCR output, passage index, concept atlas and evaluation data this project produced) is released under
[Creative Commons Attribution 4.0](LICENSE-DATA).

Third-party material keeps its own terms: the JavaScript libraries and fonts in
`concept_maps/graph-ui/vendor/`, the OCR patch (the licence of
[GLM-OCR](https://github.com/zai-org/GLM-OCR), Apache-2.0), and text taken from modern scholarly
editions, which remains under its publishers' copyright and is not covered by the licences above
(see [docs/1-dataset.md](docs/1-dataset.md#rights)).

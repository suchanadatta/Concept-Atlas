# data/

These are in git:

| file | |
|---|---|
| `authors.csv` | the author registry |
| `MANIFEST.csv` | the scans as first collected |
| `query.tsv` | the research queries written by the domain experts, each with its information need |
| `author_detail.md`, `author_bio.tsv` | short biographies of the authors |

The rest is downloaded by `scripts/fetch_data.py`:

| folder | part | |
|---|---|---|
| `txt_books/` | `texts` | the 68 typed editions |
| `BMoral_pdf_collection/`, `full_set_pdfs/pdf/` | `pdfs` | the scans |

See [docs/1-dataset.md](../docs/1-dataset.md). `atlas_chat/` is made by the chat service: accounts and
conversations of your own deployment, never committed.

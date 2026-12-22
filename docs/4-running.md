# 4. Running the app

## Start

After `bash scripts/bootstrap.sh`:

```bash
bash scripts/start.sh          # search :8790, chat :8793, app :8788
bash scripts/start.sh stop
```

Open <http://localhost:8788>. Logs are in `run/`.

| service | file | needed for |
|---|---|---|
| app, port 8788 | `concept_maps/graph-ui/serve.py` | everything; on its own it gives the map, keyword search and the reader |
| search, port 8790 | `tools/jasper_search_server_v2.py` | semantic search, comparison, query graphs |
| chat, port 8793 | `tools/atlas_chat_server.py` | Ask and Debate; needs a language model |

The search service takes about 2 GB of GPU memory. Without a GPU, use
`BMORAL_DEVICE=cpu bash scripts/start.sh`; its first start then takes several minutes,
while it embeds the concepts.

Without the PDFs the app searches and shows the text of every book, but not the scanned pages.
Add them with `scripts/fetch_data.py pdfs` (6.2 GB).

## Settings

Copy `.env.example` to `.env`. Environment variables override it.

```
ATLAS_VLLM=https://api.tokenrouter.com/v1     # any OpenAI-compatible endpoint
ATLAS_MODEL=...                               # a model that can call tools
ATLAS_API_KEY=                                # one key, or several separated by commas
```

Readers can also use their own endpoint and key, under *Account settings*.

## What is in the app

- **Search**: hybrid, semantic, BM25 and keyword, with old spellings (*vertue*, *felf*). A result opens the
  page with the passage marked. Filter by author, by women's or men's writing, by period and source.
- **Explore**: the concept map in 2D and 3D. A concept shows its definition, senses, debate, relations,
  and every source with its quotations.
- **Query graph**: the concepts a query touches, the passages behind them, and how they connect.
- **Ask**: an agent that searches and reads the corpus, checks its quotations, and links each citation to its page.
- **Debate**: two agents argue a motion from the corpus and a third adjudicates. You can step in.

The app's own *Docs* page covers each in detail, with the search API. The agents' prompts are
in [prompts/chat/](../prompts/chat/).

## Keep it running

`tools/install-services.sh` installs four systemd user services: search, chat, app, and a public address.
Run it from a checkout whose path has no spaces.

```bash
tools/install-services.sh
sudo loginctl enable-linger "$USER"      # keep them running after logout and reboot
journalctl --user -u concept-atlas-ui -f
```

Use either the services or `scripts/start.sh`, not both: they need the same ports.

The public address uses [zrok](https://zrok.io): run `zrok enable <token>` once, and set `ATLAS_ZROK_NAME` in
`.env`. The free plan shows visitors a notice page first.

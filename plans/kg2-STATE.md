# Concept map v2 — reconstruction state

> The log kept while the atlas was built, 12–15 December 2026. Paths and services are those of the
> machine it ran on, and some scripts have moved since (`prompts/` is now at the top level). For how the
> pipeline works and how to run it, read [docs/3-concept-atlas.md](../docs/3-concept-atlas.md).

Started 2026-12-12. Goal: secure everything in a Hugging Face dataset, retire the
v1 concept map, and rebuild the map from scratch with a swarm of DeepSeek V4.1 Flash
workers (opencode, Token Router keys) that read **every source in full**, then review
it round after round until it stops changing.

## 1. Dataset backup — `ShuvBan/bmoral-corpus` 

Built by `tools/build_hf_dataset.py` into `/store/shuvam/BMoral-hf/`, uploaded by
`tools/upload_hf_dataset.py` (token: `HF_TOKEN` in the gitignored `.env`).

| part | how | lossless? |
|---|---|---|
| catalog, page text, blocks, txt editions, v1 map tables | Parquet zstd-22 | yes |
| exact OCR outputs (pages.jsonl/json/_model.json/md/crops) | tar + xz -9e | byte-exact |
| 27,105 layout visualisations | jpegtran -optimize -progressive, 4 GiB tars | pixel-identical, all 27,105 verified |
| 139 PDFs | zstd --ultra -22 --long=27 each | byte-exact |
| v1 map agent artefacts, embeddings, paper, plans/logs, code | xz / zstd | byte-exact |

Excluded on purpose: `data/atlas_chat` (accounts, password hashes, users' API keys,
private chats), public model weights (ids in `provenance/models.json`), test OCR runs,
`outputs.tar.xz` (every file present in a later version — checked file by file).

## 2. The swarm, and what had to change to run it

- opencode auto-updated to **v2.4.6**: `--dir` is gone (swarm-worker.sh now `cd`s),
  agent permissions moved to a `permissions:` rule list (the old `permission:` map was
  silently ignored and `--auto` then approved everything — workers ran their own Python).
  Agents `kg-extractor` and `kg-worker` (in `~/.config/opencode/agent/`) deny all by
  default and allow read/grep/glob/list, edits inside the folder, and the single shell
  command `python3 check.py …`; verified on disk (no escape files).
- v2 routes every `opencode run` through the background service of the account, which starts
  ~20 MCP servers (~1.4 GB) **per working directory** and keeps them. The swarm uses its
  own server instead: `tools/kg2/swarm_server.sh` (port 4799, config home
  `/store/shuvam/BMoral-kg2/xdg-config` = the account's config minus `mcp`, data on /store,
  password in `/store/shuvam/BMoral-kg2/.server-pass`).
- 13 Token Router providers `tokenrouter-0..11`, `tokenrouter-free`, distinct keys,
  model `deepseek/deepseek-v4.1-flash-1017-free` (1M context, 384k output). 5 workers
  per key. A whole book is attached with `-f`: verified that a 131k-token and a
  ~560k-token book are seen end to end in one request.
- Model variant `#nothink` (body `thinking: {type: disabled}`) in the swarm config only.
  Default reasoning runs ~37 tok/s and spends thousands of tokens thinking per turn.

## 3. Pipeline (`tools/kg2/`)

| step | script | output |
|---|---|---|
| reading texts | make_reading_texts.py | 197 files with `[[p N]]` / `[[s NNNN]]` citation units, ~26.9M tokens |
| same-work groups | work_groups.py | 197 sources → 140 works (weights count works, not files) |
| extraction wave | prepare_wave.py + launch_wave.sh, prompt `prompts/extract.md`, checker `check_extract.py` | per source: work, concepts, typed weighted relations, claims, coverage of every unit, citations |
| collect | collect.py | re-checks everything with the repo checker; every quote replaced by the exact text span |
| canonicalise | canon.py (`prompts/canon.md`, `check_canon.py`) | key → concept id; workers see the whole inventory, decide their slice |
| merge | merge.py | weighted map: concept weight, relation weight + consensus (-1..1), per group/date |
| synthesise | synth.py (`prompts/synth.md`, `check_synth.py`) | definition, senses, debate, 11-domain taxonomy per core concept |
| review rounds | prepare_review.py (`prompts/review.md`) | each source re-read with its map slice + hypotheses; same checker in review mode |
| driver | pipeline.py | runs all of it to convergence, resumable; state in `/store/shuvam/BMoral-kg2/state.json` |

Convergence: core concept Jaccard ≥ 0.97, core relation Jaccard ≥ 0.93, mean relation
weight drift ≤ 0.02, reviewer changes ≤ 3 per source; at most 6 rounds.

## 4. Log

- 2026-12-12 22:30 HF token saved to `.env`; repo `ShuvBan/bmoral-corpus` created (private).
- 22:35–23:00 dataset staged; layout images verified 27,105/27,105 pixel-identical.
- 22:47 pilot A (3 sources, reasoning on, the account's service) — good quality (Trotter: 17
  concepts, 48/50 quotes exact) but slow and uncontained; stopped 23:12.
- 23:08 pilot B (same 3 sources, `#nothink`, swarm server, contained) — same quality as A
  (Whartonia: 65 concepts, 67 relations, 40 claims, all 213 units covered, 272/282 quotes
  exact within 40 min), writes JSONL directly. Reading waves use `#nothink`; canon and
  synth keep reasoning.
- 23:43 **round 1 launched** (`pipeline.py`, detached): 198 tasks (Cudworth split in two),
  13 keys x 5 workers.
- 23:44 key `tokenrouter-free` rejected (HTTP 401, checked directly) — removed from every
  provider list; its 15 sources rerun as `waves/r1-extract/overflow` on 9 good keys.
  12 working keys = 60 workers.
- 2026-12-13 00:20 dataset upload verified: 172/172 data files on the Hub (166 by sha256).
- 00:23 **v1 map retired** to `archive/concept_map_v1/` (git mv for tracked files; ignore
  rules carried over); 12 readers repointed; chat service restarted (was idle) and
  answering; Ask's concept tools read 202/1099/2072 from the archive.
- 00:45–00:57 **detail raised**. Floors now scale with each source's length
  (`check_extract.floors`: 6·sqrt(tokens/1000) concepts, capped 12–150; 1.5x relations;
  2.5·sqrt claims), 2+ quotes from different units for salience >= 0.5, an argument
  reconstruction for importance >= 0.7 claims, coverage chunks <= 10 units, optional
  `senses_in_source` and relation `qualification`. 95 not-yet-started round-1 folders got
  the new spec in place; the rest are deepened in round 2.
- **Cross-reading:** every worker may leave `comments.jsonl` (concept/relation targets);
  the merge maps targets to map ids; the next review round routes each comment to every
  source attesting the same items (`COMMENTS.jsonl`, <= 40 per source) and the checker
  requires an answer to each (`responses.jsonl`); merge/split/sense comments also reach
  the canonicalisers, and all comments on a concept reach its synthesis batch.
- **Speed:** from round 3, hypotheses only for items new or changed since two rounds back,
  and sources with nothing new (no hypotheses, no comments, no changes) keep their
  extraction without a re-read.
- **One file:** every round ends with `maps/rK/atlas.json` (+ .zst), the final with
  `/store/shuvam/BMoral-kg2/atlas/atlas.json` — sources, works, authors, concepts, relations,
  claims, citations, comments, per-page coverage, taxonomy, metrics (`export_atlas.py`).
- Whole chain rehearsed on pilot output (comments routed correctly; round 3 re-read only
  the one changed source). Driver restarted on the new code at 00:56.
- 01:00–01:28 **the concept council** (workers discuss and argue which words
  name one concept: wise/wisdom, wedding/marriage). Replaces one-pass canonicalisation
  (`council.py`, prompts `council_propose.md` / `council_debate.md`, `check_council.py`):
  1. candidates from meaning (Jasper embeddings of label + definition, cosine >= 0.80 among
     the 8 nearest; CPU, cached), word family (shared stem after derivational endings), and
     readers' merge/split comments; grouped into threads of <= 6 keys;
  2. every thread to two workers on disjoint halves of the keys; each argues merge /
     distinct / mixed / split with >= 2 quotations found by grep in `corpus/` (all 197
     books hard-linked into each folder, read-only; edits under corpus/ denied);
  3. disagreements to a third worker who answers both and rules; agreements adopted;
  4. rulings -> canon.json; kept-apart-but-related pairs become comments for the next
     review round; every thread's arguments in `maps/rK/council.jsonl`.
  Round 1 runs it over all keys; later rounds over new keys and keys a reader asked to
  merge or split. Rehearsed on the pilot: raillery->ridicule, custom->habit merged;
  atheism/religion kept apart with a contrasts_with note. Driver restarted at 01:28.
- 01:30–02:00 live council trial on the pilot's 10 threads: with reasoning, both opinion
  tasks passed (22/22 quotes) in 13–15 min, and the debate resolved both disagreements
  from the books (raillery/ridicule kept apart, "raillery causes ridicule", citing
  Trotter, Shaftesbury, Watts found by grep in corpus/). With reasoning off, opinions took
  6 min but differed on 4/10 threads, including false merges both workers agreed on
  (which would skip debate). Council keeps reasoning; 12 threads per task to spread load.
- 2026-12-13 04:41 round-1 main wave done (~5 h): 222 ok, 15 dead-key, 3 timeouts; 33
  folders failing their own check resumed. Under the new rules 91/95 detailed-spec sources
  pass; 93 original-spec sources lack mainly claim arguments (3,387), second quotes for
  central concepts (1,501) and <=10-unit coverage chunks (1,220) — round 2 fills them.
- **Bug found and fixed:** folder names were the id cut to 70 chars, so the Astell-Norris
  *Letters* scan and its clean edition (ids differ only by a trailing `_0`) shared one
  folder and the scan was never read. `prepare_wave.slug` now appends a hash to long ids;
  the scan was laid out and run as `waves/r1-extract/missing` (driver waits for it).
- `collect.py` sped up (per-character normalisation memoised, each page flattened once):
  round 1 collects in 115 s (was > 10 min). Round 1 (pre-resume): 15,272 concept records,
  18,501 relations, 8,800 claims, 3,029 citations, 876 comments; 67,219 quotes exact,
  266 repaired, 470 dropped.
- Council candidates, measured on the round-1 dry run (6,143 keys): definition embeddings
  alone missed felicity/happiness and virtue_as_own_reward/virtue_as_its_own_reward. Added
  a label signal framed as "the concept of X in moral philosophy" (a bare word embeds by
  its look: felicity sat next to flattery and folly), a same-words signal (equal content
  tokens), threads up to 8 keys, tasks packed to ~60 keys, and each key's strongest
  candidates outside its thread (`near_outside`) so a worker can merge across threads.
  Result: 1,306 threads covering 5,950 keys. Embedding caches pre-seeded in maps/r1/council.
- No rate limiting seen in round 1 (the "429"s were page numbers): jobs raised to 6 per key
  (72 workers). Driver restarted 05:53 with `--jobs 6`.
- 06:04 round-1 stragglers (Berkeley Works 8, Cockburn Love at a Loss, Locke Correspondence 1,
  Locke Law of Nature, the Astell-Norris scan) stopped after 82 min with every page covered;
  round 2 finishes them. Swarm server restarted so no session wrote on. 06:06 round 1
  collected: 197 sources, 15,388 concept records, 18,676 relations, 8,806 claims, 876 comments.
- 06:07 council: 6,199 keys -> 1,303 threads (6,004 keys), 230 opinion tasks, 72 workers.
  First verdicts sound (epicureanism/epicurism/epicurean_philosophy merged; epicurus grounds
  epicureanism; look-alike threads rejected as "accidents of initial letters").
- Full-scale dry run of the rest of the chain on partial opinions (dryrun2): apply 100 s
  (1,047 keys folded in, 6,199 -> 5,192 concepts), merge 3 s, synthesis 1,509 core concepts in
  51 batches, atlas 49.6 MB (6.8 MB zst) in 23 s, round-2 prep 28 s (198 folders, 12,785
  hypotheses, 7,734 comments routed). check_synth now accepts any part of an author's name.
- `tools/kg2/ATLAS_FORMAT.md` documents the single-file atlas.
- 07:52 council opinions: 230/230 tasks ok (2 on resume); 2,606 positions (two per thread):
  673 merge, 704 distinct, 1,132 mixed, 97 split.
- 07:55 council debate: 1,021 threads agreed outright, 282 debated in 37 tasks, 37/37 ok.
- 08:38 apply: 1,295 keys merged, 131 sense splits, 2,084 related-not-merged pairs.
  map0: 4,830 concepts (1,544 in >= 2 works), 16,814 relations, 8,806 claims, 2,960 comments.
  Checks: wedding -> marriage (28 works); felicity -> happiness (61); wisdom (13) kept apart
  from divine_wisdom (9, which absorbed wisdom_god).
- 08:54 synthesis: 1,544 core concepts in 52 batches, 52/52 ok in 16 min, all applied.
  Round-1 atlas: `maps/r1/atlas.json` 52.1 MB, `.zst` 7.2 MB (zstd -t ok), format
  bmoral-concept-atlas/2.
- 08:55 round 2 launched: 198 folders, 12,805 hypotheses, 7,765 comments routed, 72 workers,
  timeout 3 h.
- 13:36 round-2 main wave done (4 h 40 min): 196/198 ok; 50 folders failing their check resumed
  (16:25 done). Answers: 6,922 hypotheses confirmed, 516 contradicted, 5,300 absent from the
  source; comments 4,450 agree, 1,444 disagree, 1,831 not applicable; changes 14,769 add, 3,407
  modify, 264 delete (mostly filling round 1's old-spec gaps); 5,309 new comments.
- **Key `tokenrouter-0` expired at 13:28** ("This API key has expired"): its 5 resume tasks
  failed in 4 s; 2 more folders (Hutcheson Inquiry, Locke Correspondence 7) hit the 3 h cap.
  Fix: `tools/kg2/providers.py` + `/store/shuvam/BMoral-kg2/dead_keys.txt` (every planner reads
  it); `launch_wave.sh` deals a dead key's tasks to the live keys before launch (covers the
  running driver's own retry planner, which still lists 12 keys) and lists a key itself when a
  failed report says it expired. Tested on a fake wave (expired -> listed; ok report quoting the
  phrase -> not; other failure -> not).

## 5. The Concept Atlas UI on the new format (2026-12-13)

- `Concept Maps/graph-ui/prepare_atlas.py` (new) builds the UI's data from `atlas.json`
  (default: `$BMORAL_ATLAS`, else `/store/shuvam/BMoral-kg2/atlas/atlas.json`, else the latest
  round's): `data/atlas-graph.json` (5.8 MB, 1.3 MB gzipped: every concept and relation with the
  fields the map, filters, tooltips and search need; categories; the 42 v1 queries re-answered
  from the new map) and `data/atlas/c/<id>.json` (4,830 files, fetched when a concept is opened).
  Every quotation gets the reader's 1-based page (`p N` -> N+1) or its section (text editions),
  and for scans the box of the OCR blocks it runs through (57,091 of 59,286 placed). Clean-text
  sources without a date take the year of the same work's scan. Both outputs are gitignored.
- `app.js` loads `atlas-graph.json` when present, else the v1 `graph-data.json` (v1 path
  untouched). New format: the rebuilt map's 21 relation types in the legend and styles; the map
  opens on its ~320 most discussed concepts (`meta.default_min_importance`), single-work concepts
  off; each drawn concept keeps its 3 strongest links ("Links per concept": 3/6/12/all) instead
  of one global strength cut (which either made a 5,473-edge hairball or stranded most nodes);
  size by weight; wider spacing so labels fit; opening a hidden concept pins it rather than
  lifting the filters; writer groups from the data.
- `atlas-detail.js` (new): the concept panel (definition, kind, years, aliases, writer-group bar,
  positions, key authors, senses, debate, relations grouped by how they read from the concept
  with "why" = endorsed/rejected/reported + each author's explanation + quotation, sources with
  their own definitions and quotations, claims with arguments, readers' notes) and the relation
  panel. `reader.js` takes highlights from the fetched entry; `landing.js`/`index.html` count
  concepts from the data (were hard-coded 202).
- Verified in a browser on a copy (port 8798), then deployed: map, filters, both panels, "Open in
  PDF" (Chudleigh *Poems* p. 250, quote on the page), "Open text" (Astell ¶26 marked), queries
  with per-group tabs, search by old spelling (felicity -> happiness), pinning a single-work
  concept, 3D. Live :8788 serves it (round-1 atlas).
- (superseded below) The search engine and the chat tools were then still on `archive/concept_map_v1`.

## 6. Chat and search on the new map; the UI follows the pipeline (2026-12-13 evening)

- `tools/atlas_map.py` (new, stdlib only): the server side's reader of the UI data
  (`atlas-graph.json`, `atlas/c/<id>.json`, and `atlas/index.json`, which `prepare_atlas.py` now
  also writes: the sources attesting each concept and every alias). Name resolution by id, label
  or any alias ("wedding" -> marriage), a lexical search for when the embedding service is down,
  relations phrased from either end like the concept panel. Reloads when `atlas-graph.json`
  changes (prepare_atlas.py now writes it last, atomically).
- Chat (`tools/atlas_tools.py`): find_concept falls back to the name search when the search
  server is down (marks `match: name`) and refuses weak guesses; concept_detail gives the new
  map's relations with strength, consensus and works, senses with who holds them, positions,
  writer groups, the debate; concept_passages takes one quotation per source first, each on its
  reader page or marked as a text edition. `compare_ideas` read a key the server never sent
  (`relations`; it is `between`), so map relations between compared ideas were always dropped:
  fixed. `atlas_chat_server.py`: a concept attached as context is written from the new map; the
  system and debate prompts state the live map's size (were "202 concepts and 1,099 relations").
  v1 kept as a fallback in each. Chat service restarted 20:08 (was idle).
- Search server (`tools/jasper_search_server_v2.py`): `load_concept_map` reads the new map (v1 if
  absent); concept vectors ("label. definition", document side, as before) are cached by text in
  `models/jasper_index/atlas_concepts_cache.npz`, so a new round re-embeds only changed concepts
  (all 4,830: 10 s on the GPU, ~10 min on a loaded CPU); a watcher thread swaps in a rebuilt map
  within a minute; concept search uses full aliases and prefers, among near-equal matches, the
  concept more works discuss. `tools/build_concept_vectors.py` now prewarms that cache.
  Tested on a temporary instance (:8797, CPU, since stopped): /concepts, /query_graph,
  /concept_graph, /compare, and the chat tools through it. **The service itself is still
  disabled (since 2026-11-06)**, so semantic search, compare and the query
  graphs on the site, and the chat's search_corpus, wait on it being re-enabled.
- `tools/kg2/ui_follow.sh` (detached, pid in `ps`): rebuilds the UI data from each round's
  `maps/rK/atlas.json` when the driver logs `round K: delta`, and from `atlas/atlas.json` after
  `final map:`, then exits. Built maps listed in `/store/shuvam/BMoral-kg2/ui_built.txt`, log in
  `ui_follow.log`. (An earlier waiter keyed on "round 2 done", which the driver never prints.)

### Round 2, as it went
- Review: 198 tasks, 176 pass the full check after the resume. The other 22 are complete in
  coverage but fail on rules: second quotations for central concepts, quote length, a quote cited
  to the wrong page (the checker names the right one), and in 5 cases the resume never ran (key 0
  expired). Their output is still collected (bad quotes dropped: 708 of 109,848) and round 3
  re-reads them. Collected: 23,200 concept records, 32,517 relations, 10,899 claims (round 1:
  15,388 / 18,676 / 8,806).
- Council: 6,281 keys, 1,892 threads, 317 opinion tasks all ok (3 resumed); 3,784 positions
  (1,598 merge, 1,271 distinct, 762 mixed, 153 split; 3.1 quotations each); 1,637 threads agreed,
  255 debated in 32 tasks.
- Debate 32/32 ok; apply 20:32: 695 keys merged, 187 sense splits, 1,764 related-not-merged pairs.
  Synthesis of the 1,432 changed core concepts: 48/48 batches ok in 23 min.
- 20:56 **round-2 map** `maps/r2/atlas.json` 78.5 MB (10.8 MB zst): 5,554 concepts (1,768 in 2+
  works; round 1: 4,830 / 1,544), 24,316 relations (1,965 in 2+ works; round 1: 836), 10,899
  claims, 7,073 comments. Live on the site at 20:56 (ui_follow): 80,600 of 83,786 quotations placed
  on their OCR page; browser check: map 321 concepts / 845 links, Marriage 33 works (was 28), 173
  related concepts, 43 sources, 155 claims, new definition.
- Driver's delta "relation Jaccard 0.231, 2,984 core relations removed, drift 0.045" was mostly an
  artifact: weights are normalised to the strongest relation, whose raw weight went 14.3 -> 34.0, so
  every single-work relation fell under the 0.05 "core" cut (2,928 of the 2,984 are still in the
  map). Of round 1's 836 multi-work relations 780 stayed, 34 fell to one work, 22 went (renames,
  deletions). `merge.delta` now counts works only (core = 2+ works, concepts and relations alike)
  and measures drift on the previous round's scale; thresholds unchanged; takes effect from round
  3 (merge.py runs as a subprocess). Round 1 -> 2 under the fixed measure: concepts 0.757 (341
  added, 117 removed), relations 0.386 (1,185 added, 56 removed), drift 0.169: still growing.
- 20:56 round 3 launched: all 198 folders active, 12,865 hypotheses, 7,920 comments routed.
  Round 2 took 12 h end to end (review 7.5 h, council 4 h, synthesis 25 min).

### Search service back on (2026-12-13, 23:47)
- `concept-atlas-jasper.service` was renamed back from `.disabled-2026-11-06`, enabled and started. It loads the round-2 map (5,554 concepts, 24,316 relations, 5,554 concept vectors) and uses 1.9 GB of GPU memory.
- Checked through the site's proxy (:8788/book/api/*): device, concepts ("wedding" → marriage), compare (wisdom/prudence → prudence part of wisdom), query_graph, concept_graph and semantic all answer. The chat's find_concept now takes the "meaning" path through it.
- Decided to let the rounds run to convergence (up to 6) rather than stop early.
- Public: https://concept-atlas.shares.zrok.io (`concept-atlas-zrok.service`, up since 2026-12-09) serves :8788. Checked 2026-12-13 23:51: the page shows the round-2 map (5,554 concepts, 24,316 relations), and public search and chat both answer.
- 2026-12-13 ~00:00: Ask and Debate now default to Token Router (DeepSeek V4.1 Flash) on the swarm's eleven live keys, rotated per turn, with a refused key skipped (`key_order`/`bench_key` in `tools/atlas_chat_server.py`). Tested through the public URL: a tool-using turn on the round-2 map, first token 2.4 s, finished in 2.5 min. The KBS settings remain in `.env` as comments.

### Council fixes for leftover duplicates (2026-12-14, 02:00–02:22)
Question: is 5,554 concepts too many, are duplicates slipping through? About 3,774 are
single-work concepts (real, not duplicates); 21 same-name groups were duplicates. Causes and fixes:
- Rounds >= 2 only argued new or reader-flagged keys, so a pair of older keys missed once
  stayed missed. `council.py threads --only` now also adds every candidate pair of older keys
  that no earlier council (maps/r*/council.jsonl) had in one thread, on strong evidence only:
  same name, same words, word family, reader comment, meaning >= .85, label >= .95
  (all signals at once gave 18,589 extra pairs; this gives 2,941).
- New signal "same name": labels equal once case, brackets, articles, plurals and order are
  set aside. Same-name and same-words pairs claim thread places before the label signal.
- A sense id coined in one thread (liberty -> liberty_civil) ignored a merge ruled in another
  (liberty_civil -> civil_liberty). apply now sends by_source_key values through by_key.
- apply settles ids under norm_key where that lands on an id in use (equity_correction_of_law ->
  equity_correction_law, philosophers -> philosopher): 33 ids in the r3 base.
- merge.py names a split-off sense by what sets it apart when its label equals its parent's
  ("Charity (love)").
Rehearsal on r2 (re-apply + re-merge in scratch): 5,554 -> 5,530 concepts, same-name groups 21 -> 5;
the 5 left are in r3's recheck threads. The driver was paused (SIGSTOP) while the r3 threads
were rebuilt with the new code; the old-code threads are in BMoral-kg2/backups/r3-council-oldcode/.
r3 council: 1,593 threads in 266 tasks (r2: 1,892 in 317).

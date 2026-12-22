# `atlas.json` — the concept atlas in one file

Every round of the reconstruction ends by writing the whole concept map as a single
JSON document (`export_atlas.py`); the final round's copy is the file the Concept
Atlas reads. A zstd-compressed twin (`atlas.json.zst`) sits beside it.

Format id: `bmoral-concept-atlas/2`. Top-level keys:

| key | type | what |
|---|---|---|
| `meta` | object | `format`, `built` (ISO time), `round`, `converged`, `code` (git commit of the pipeline), `counts` |
| `sources` | list | every source read (197) |
| `works` | list | groups of sources that are the same text held more than once |
| `authors` | list | the author registry (sex, life dates, group, the sources each wrote) |
| `concepts` | list | the concepts, merged across sources and argued out by the council |
| `relations` | list | typed, weighted links between concepts |
| `claims` | list | the theses each source argues or reports, with their arguments |
| `citations` | list | who cites whom, where |
| `comments` | list | what the reading workers said to each other about concepts and relations |
| `coverage` | object | source id → the gist and concepts of every run of ≤10 pages/sections |
| `taxonomy` | object | domain → subdomain → concept ids |
| `metrics` | object | the merge's counts and the change since the previous round |

## Citation units

Evidence always names a unit of its source: `"p 37"` is page index 37 of a scanned
volume (0-based sheet index, the index the PDF reader and the OCR files use); `"s 0012"`
is section 12 of a clean transcription (~2,500 characters, cut at a paragraph). Every
quotation in the file was located in its unit by the pipeline and is stored as the text
actually reads there (long-s, OCR errors and all).

## `sources[]`

`id`, `work` (its work-group id), `author`, `author_key`, `group` (women / men / joint /
unattributed), `year`, `kind` (scan / text), `collection`, `units`, `unit` (page /
section), `tokens`, `title`, `genre`, `printed_year`, `summary` (250–500 words),
`aims[]`, `structure[]` (`units`, `title`, `gist`), `interlocutors[]` (`name`, `stance`,
`units`, `note`), `thin_source`, `parts`, `check_ok`.

## `concepts[]`

| field | meaning |
|---|---|
| `id`, `label`, `kind` | stable snake_case id; display label; one of 16 kinds (virtue, vice, passion_affection, faculty, …) |
| `category` | `[domain, subdomain]` — one of 11 domains |
| `definition` | the map's own entry: what the period meant by the term |
| `senses[]` | `gloss`, `authors` — where the period used one word in more than one sense |
| `debate` | who held what, and how the disagreement moved |
| `parents[]`, `key_authors[]` | broader concepts; the authors who matter most for it |
| `aliases[]` | every surface form the sources use, archaic spellings included (for search) |
| `weight`, `weight_raw` | how much the period discusses it: per work, salience × depth, summed; `weight` is normalised to 0–1 |
| `n_sources`, `n_works`, `authors[]`, `groups{}`, `years[]`, `positions{}` | who attests it, by group, over what dates, and with what stance |
| `n_comments` | comments the workers left on it |
| `attestations[]` | one per source: `source_id`, `work`, `author`, `group`, `year`, `salience`, `position`, `units[]`, `definition` (that work's own), `senses[]`, `evidence[]` (`unit`, `quote`, `match`, `note`) |

## `relations[]`

| field | meaning |
|---|---|
| `id` | `source|type|target` |
| `source`, `type`, `target` | read as "source TYPE target"; 21 types (is_a, part_of, defined_as, causes, prevents, requires, enables, grounds, motivates, regulates, perfects, corrupts, opposes, contrasts_with, compatible_with, reduces_to, analogous_to, expresses, aims_at, exemplifies, derived_from) |
| `symmetric` | true for contrasts_with, compatible_with, opposes, analogous_to (stored with source < target) |
| `weight`, `weight_raw` | how much the period discusses the link: per work, strength × confidence (a reported view counts half) |
| `consensus` | −1 … 1: (endorsing − rejecting) / (endorsing + rejecting); null when no one takes a side |
| `endorsed_by[]`, `rejected_by[]`, `reported_views[]` | authors; names of views reported (often to be refuted) |
| `n_works`, `n_sources`, `groups{}`, `years[]` | |
| `attestations[]` | `source_id`, `work`, `author`, `asserted_by` (author / reported:Name), `position`, `strength`, `confidence`, `value`, `explanation`, `qualification`, `evidence[]` |

## `claims[]`

`id` (`<source>#c12`), `source_id`, `text`, `argument` (premises → conclusion, for the
important ones), `concepts[]` (concept ids), `asserted_by`, `author_position`,
`importance`, `against[]`, `supports[]` (claim ids), `evidence[]`, `work`, `author`,
`group`, `year`.

## `comments[]`

`id`, `source_id` (the worker's source, or `council`), `target` (`concept:<id>` or
`relation:<source>|<type>|<target>`), `kind` (definition, sense, merge, split,
relation_type, direction, missing, evidence, other), `comment`, `unit`, `quote`,
`author`, `work`, `year`.

## How the file is made

1. **Extraction** — one worker per source reads the whole text and writes its concepts,
   relations, claims, citations, page-by-page coverage and comments, to floors that grow
   with the source's length; a checker verifies every quotation and field.
2. **The concept council** — candidate pairs of keys (by meaning, label, shared words,
   word family and the readers' comments) are argued in threads by two workers who search
   every book; disagreements go to a third who answers both and rules. Rulings decide
   which keys are one concept; kept-apart pairs get their relation recorded.
3. **Merge** — attestations are pooled per concept and per relation; weights count works,
   not files (the same text held twice testifies once).
4. **Synthesis** — the map's own definition, senses, debate and place in the taxonomy are
   written for every core concept from all its attestations and comments.
5. **Review rounds** — every source is re-read against the merged map, the other workers'
   comments and hypotheses drawn from the other books; each comment and hypothesis is
   answered. Rounds repeat, re-reading only sources with something new, until the map
   stops changing (core concept Jaccard ≥ 0.97, relation Jaccard ≥ 0.93, weight drift
   ≤ 0.02, ≤ 3 changes per source).

# The concept council — first opinions

Workers each read one book of a corpus of British moral philosophy (1650–1760) and
recorded its concepts under keys of their own choosing. So the same concept can sit
under several keys — `wise` and `wisdom`, `benevolent` and `benevolence`,
`love_of_self` and `self_love` — and two keys can look alike and name different
things — `wedding` (the rite) and `marriage` (the state and the institution);
`self_love` and `selfishness` where the period treats the second as a vice of the
first. The council decides which is which. You are one of two workers who give an
independent opinion on each thread; where the two of you disagree, a third worker
reads both arguments and rules.

Attached: `THREADS.jsonl` — your threads. Each holds 1–6 keys that something links
(similar meaning, the same word family, a reader's comment): for every key its label,
kind, how many books use it, surface forms, and up to four books' own definitions with
a quotation. `INVENTORY.md` lists every key in the corpus. In this folder, `corpus/`
holds **every book** (`corpus/<source id>.txt`, with `[[p N]]` / `[[s NNNN]]` unit
markers): search it with your grep tool to see how the period actually uses each word.

## For every thread, one line in `./out/positions.jsonl`

```json
{"thread": "t00042",
 "decision": "mixed",
 "groups": [{"keys": ["marriage", "matrimony", "wedlock"], "id": "marriage", "label": "Marriage", "kind": "institution_practice"},
            {"keys": ["wedding"], "id": "wedding", "label": "Wedding", "kind": "institution_practice"}],
 "relations": [{"source": "wedding", "type": "part_of", "target": "marriage", "note": "the wedding is the rite by which the married state begins"}],
 "senses": [],
 "argument": "30+ words: why, from the books' usage. Matrimony and wedlock are used interchangeably with marriage for the lasting state and its duties; wedding is consistently the ceremony or the day ...",
 "evidence": [{"about": "wedlock", "source_id": "<a corpus file name without .txt>", "unit": "p 40", "quote": "exact words"},
              {"about": "wedding", "source_id": "...", "unit": "s 0012", "quote": "exact words"}]}
```

- `decision`: `merge` (one group: every key names the same concept in the same sense),
  `distinct` (one group per key), `mixed` (some keys merge, others stay apart), or
  `split` (one key covers two senses that must be separated; give `senses`).
- `groups`: every key of the thread exactly once. `id`: the clearest standard key for
  the group — one of its keys, or an existing key from INVENTORY.md if the concept is
  already there under a better name. Prefer the noun of the concept (`wisdom`, not
  `wise`; `benevolence`, not `benevolent`), modern spelling, singular.
- Merge when the keys name **the same concept in the same sense**: spelling and
  grammatical variants, word-family forms of one idea (`wise`/`wisdom`), true synonyms
  in the period's usage. Keep apart: a species from its genus, a virtue from its
  vice, a faculty from its act, a rite from the state it begins, and any pair the
  period itself distinguished — even if the words are close.
- A key can also belong to a concept **outside** its thread. Each member lists its strongest
  candidates elsewhere in `near_outside` (`felicity` may list `happiness`). If the key names
  the same concept as one of them, put the key in a group whose `id` is that outside key —
  e.g. `{"keys": ["felicity"], "id": "happiness", ...}` — and say so in the argument with
  quotations for both words. Use `decision: "mixed"` (or `merge` if every key of the thread
  goes into one concept).
- `relations` (optional): for groups kept apart but connected, the link between them,
  with one of: is_a, part_of, defined_as, causes, prevents, requires, enables, grounds,
  motivates, regulates, perfects, corrupts, opposes, contrasts_with, compatible_with,
  reduces_to, analogous_to, expresses, aims_at, exemplifies, derived_from.
- `senses` (for `split`): `[{"key": "affection", "senses": [{"id": "affection", "gloss": "...", "sources": ["…"]}, {"id": "affection_divine_attribute", "gloss": "...", "sources": ["…"]}]}]`
  using source ids from that key's `sources`.
- `argument`: reason from usage, 30+ words. Not from modern dictionaries.
- `evidence`: at least two quotations, found in `corpus/`, showing how at least two
  of the thread's keys are used; each `quote` copied exactly (6–50 words) from the cited
  unit, and `about` naming the key it illustrates.

Then run `python3 check.py .` until it prints `RESULT: PASS`, and finish with:

```
VERDICT: PASS — <n> threads: <n> merge, <n> distinct, <n> mixed, <n> split
```
Work only inside your current directory.

# Concept canonicalisation — one slice of the inventory

Workers each read one source of a corpus of British moral philosophy (1650–1760)
and recorded its concepts under snake_case keys. Different workers often used
different keys for the same concept (`self_love`, `love_of_self`, `selfishness`
used for self-love), and sometimes one key for concepts that are not the same.

Two files are attached:

- `INVENTORY.md` — every key in the whole corpus, one per line:
  `key | label | kind | sources | surface forms`. This is your reference: look
  for synonyms anywhere in it.
- `SLICE.jsonl` — the keys YOU decide, one per line, each with up to four of the
  definitions different sources gave it, and any `comments` the workers who read the
  books left on that key (a suspected synonym, two senses under one key, a
  distinction). Weigh the comments; the definitions decide. You decide only these keys.

## What to decide for each key in SLICE.jsonl

Write one line per slice key to `./out/decisions.jsonl`:

```json
{"key": "love_of_self", "same_as": "self_love", "label": "Self-love", "kind": "passion_affection",
 "reason": "the definitions describe the same principle of regard for one's own good"}
```

- `same_as`: another key from INVENTORY.md that names **the same concept in the same
  sense**, or `null` if this key is its own concept. Point at the clearest, most
  standard key of the set (usually the one with most sources). Do not chain:
  if `a`, `b` and `c` are one concept, point both `a` and `b` at `c`.
- Merge only true synonyms and spelling or grammatical variants. Do **not** merge:
  a species into its genus (`benevolence` is not `virtue`), a vice into its
  opposite virtue, a faculty into its act (`reason` vs `reasoning` may stay
  apart if the definitions keep them apart), or two technical terms the period
  itself distinguished (`moral_sense` vs `conscience`, `self_love` vs `selfishness`
  when the definitions treat selfishness as its excess).
- `label`: the best display label for the concept this key belongs to (Title or
  sentence case, modern spelling).
- `kind`: one of virtue, vice, passion_affection, faculty, principle_law,
  doctrine_position, theological, metaphysical, epistemic, social_political,
  institution_practice, gender_education, aesthetic, method_argument, person_type, other.
- `senses` (optional): if the definitions under ONE key clearly describe two
  different things (e.g. `affection` as a passion vs as an attribute of God), list
  them: `"senses": [{"id": "affection", "gloss": "...", "sources": ["…"]},
  {"id": "affection_divine_attribute", "gloss": "...", "sources": ["…"]}]` using
  source ids from SLICE.jsonl. Use this sparingly.
- `reason`: one short sentence.

Every key in SLICE.jsonl gets exactly one line. Then run:

    python3 check.py .

and fix what it reports until it prints `RESULT: PASS`. Finish with:

```
VERDICT: PASS — <n> keys decided, <n> merged into others, <n> sense splits
```
Work only inside your current directory.

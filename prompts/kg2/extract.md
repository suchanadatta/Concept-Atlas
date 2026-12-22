# Concept-map extraction — one whole source

You are building one part of a scholarly concept map of British moral philosophy,
1650–1760. You have been given ONE source, attached in full as `source.txt` (also
copied into your working directory). Read **all of it**, from the first marker to
the `=== END OF SOURCE` banner. Then record what this source says, in the files
below. Other workers read the other sources; a later stage merges everything, so
record what *this* source says, in *this* author's terms.

## Citation units

The text carries markers. Every piece of evidence cites one:

- scanned volume: `[[p 37 | book pp. 72-73]]` → cite as `"p 37"` (the number right after `p`)
- clean transcription: `[[s 0012]]` → cite as `"s 0012"`

A unit is all the text between its marker and the next marker.

## How much detail — the minimum for THIS source

{TARGETS}

These are floors, not targets: a rich work supports more, and the map is meant to
be detailed — record every concept, distinction, link and thesis the text really
makes. Do not pad: a trivial word recorded to reach a number is worse than none.
If this source genuinely cannot support the floors (an index, a short occasional
piece, a volume that is mostly footnotes or business letters), add to `work.json`
`"thin_source": "<one sentence saying why>"` and the floors are halved.

## Output: write these files into `./out/`

All are UTF-8. `.jsonl` files hold one JSON object per line, no trailing commas,
no comments. Write `work.json` first, then the others. Write the `.jsonl` files
**directly** with your file tools — you cannot run any program except `python3 check.py .`,
so do not write helper scripts or data in another format to convert later. Large
files can be written in several steps: write the first part, then add the rest with
further edits.

### 1. `out/work.json` — the work as a whole

```json
{"source_id": "<exact id from the SOURCE banner>",
 "title": "...", "author": "...", "year": 1728,
 "genre": "treatise",
 "language": "en",
 "summary": "250-500 words: what the work argues, in order, and against whom",
 "aims": ["what the author sets out to establish", "..."],
 "structure": [{"units": "p 3-40", "title": "Section I. Of the Moral Sense", "gist": "one or two sentences"}],
 "interlocutors": [{"name": "Bernard Mandeville", "stance": "opposes", "units": ["p 12", "p 40"],
                    "note": "attacks the claim that virtue is the offspring of flattery"}]}
```
`genre`: treatise, essay, sermon, letters, correspondence, dialogue, poem, play,
pamphlet, translation, commentary, textbook, other. `year`: the year of this
edition if printed in the source, else null. `structure` covers the whole work in
order. `stance`: supports, opposes, engages, cites.

### 2. `out/concepts.jsonl` — every concept the source discusses substantively

```json
{"key": "self_love", "label": "Self-love",
 "surface_forms": ["self-love", "Self-Love", "love of ourselves", "selfe-love"],
 "kind": "passion_affection",
 "definition_in_source": "How THIS author understands it: 2-4 sentences, specific to this text.",
 "author_position": "qualifies",
 "salience": 0.9,
 "units": ["p 12", "p 13", "p 40"],
 "evidence": [{"unit": "p 12", "quote": "exact words copied from that unit", "note": "what this shows"}]}
```

- `key`: snake_case, singular, modern spelling (`virtue` not `vertue`, `self_love`).
  No author names inside keys, except doctrines named after a person (`hobbism`).
  Use the most general standard term; put variants in `surface_forms`.
- `surface_forms`: how the source actually writes it, archaic spellings and OCR
  forms included (`felf-love`, `vertue`, `loue`). These are used for search.
- `kind`, one of: virtue, vice, passion_affection, faculty, principle_law,
  doctrine_position, theological, metaphysical, epistemic, social_political,
  institution_practice, gender_education, aesthetic, method_argument, person_type, other.
- `author_position` toward the concept as this source treats it: endorses,
  rejects, qualifies, reports, neutral.
- `salience` 0–1: how central it is to THIS work (1 = the work is about it).
- `units`: every unit where it is substantively discussed, not mere mentions.
- `evidence`: 1–5 quotes, spread across the work. A concept with salience 0.5 or
  more needs at least two quotes from two different units.
- `senses_in_source` (optional): if this author uses the word in more than one sense,
  `[{"gloss": "...", "units": ["p 3"]}, {"gloss": "...", "units": ["p 90"]}]`.

Record fine distinctions as concepts of their own when the author draws them
(`moral_sense` and `public_sense`; `natural_good` and `moral_good`; `obligation`
and `interested_obligation`), linked by relations.

### 3. `out/relations.jsonl` — how this source connects concepts

```json
{"source": "self_love", "target": "benevolence", "type": "compatible_with",
 "asserted_by": "author", "author_position": "endorses",
 "strength": 0.8, "confidence": 0.9,
 "explanation": "Butler argues self-love and benevolence do not conflict, since...",
 "evidence": [{"unit": "p 40", "quote": "exact words", "note": ""}]}
```

`source` and `target` must both be keys in your concepts.jsonl. `type`, one of
(read the direction as "source TYPE target"):

| type | meaning |
|---|---|
| is_a | source is a kind or species of target |
| part_of | source is a component, branch or element of target |
| defined_as | the author defines source in terms of target ("virtue consists in…") |
| causes | source produces or gives rise to target |
| prevents | source hinders, weakens or destroys target |
| requires | source cannot exist or work without target (necessary condition) |
| enables | source makes target possible or easier (not necessary) |
| grounds | source is the normative foundation or source of obligation of target |
| motivates | source moves the will toward target |
| regulates | source governs, directs or restrains target |
| perfects | source completes or brings target to its proper end |
| corrupts | source depraves, distorts or perverts target |
| opposes | source and target are in practical or motivational conflict |
| contrasts_with | the author draws a conceptual distinction between them |
| compatible_with | the author argues they are consistent or reconcilable |
| reduces_to | source is claimed to be nothing but target |
| analogous_to | source is modelled on or compared with target |
| expresses | source is the outward sign or exercise of target |
| aims_at | source has target as its object or end |
| exemplifies | source is an instance or illustration of target |
| derived_from | source is historically or intellectually derived from target |

- `asserted_by`: `"author"` if this author holds it; `"reported:<Name>"` if the
  author reports someone else's view (e.g. `"reported:Hobbes"`), even to refute it.
- `author_position`: endorses, rejects, qualifies (toward the relation as stated).
  A reported view the author refutes is `asserted_by: "reported:X"`, `author_position: "rejects"`.
- `strength` 0–1: how central and emphatic the link is in this text.
- `confidence` 0–1: how sure you are the text really makes this link.
- `evidence`: 1–3 quotes.
- `qualification` (optional): the conditions or limits under which the author holds
  the link ("only when the affection is calm", "in the state of nature").

### 4. `out/claims.jsonl` — the theses the source argues or reports

```json
{"id": "c1", "text": "Virtue consists in benevolence directed to the public good.",
 "concepts": ["virtue", "benevolence", "public_good"],
 "asserted_by": "author", "author_position": "endorses", "importance": 0.9,
 "against": ["Bernard Mandeville"], "supports": ["c3"],
 "evidence": [{"unit": "p 120", "quote": "exact words", "note": ""}]}
```
Ids `c1, c2, …` in order of appearance. `concepts` must be keys from concepts.jsonl.
`supports` lists other claim ids this claim argues for.
Every claim with `importance` 0.7 or more also needs `"argument"`: 1–3 sentences
reconstructing how the author argues for it (premises, then conclusion), 15+ words.

### 5. `out/coverage.jsonl` — proof that you read every unit

Consecutive chunks covering **every** unit from the first to the last, in order,
with no gaps and no overlaps, at most 10 units per chunk:

```json
{"units": "p 0-11", "gist": "Title page, preface: why friendship needs a treatise of its own.", "concepts": ["friendship"]}
```
`concepts` lists keys from concepts.jsonl discussed in that chunk (may be empty
for front matter, indexes, adverts).

### Optional 6. `out/citations.jsonl` — other authors and works this source cites

```json
{"target_author": "Shaftesbury", "target_work": "Characteristicks", "unit": "p 5",
 "kind": "quotes", "quote": "exact words", "note": ""}
```
`kind`: quotes, cites, alludes, attacks, defends.

### Optional 7. `out/comments.jsonl` — notes for the other workers

Other workers read the other sources, and in the next round every worker reads the
comments left on the concepts it handles. Leave a comment wherever your source shows
something the others should know: a sense of a word peculiar to this author, a
distinction the period draws, a likely confusion between two concepts, a link the
text makes that a reader of other books might type differently.

```json
{"target": "concept:sympathy", "kind": "sense",
 "comment": "Turnbull uses sympathy for the physical correspondence of parts of the body, not a moral passion.",
 "unit": "p 88", "quote": "exact words from that unit"}
```
`target`: `concept:<key>` or `relation:<source key>|<type>|<target key>`.
`kind`: definition, sense, merge, split, relation_type, direction, missing, evidence, other.

## Quotes — the rule that matters most

Every `quote` is copied **exactly** from the cited unit: same words, same
spelling, same OCR errors (`felf`, `vertue`, long-s), 6–50 words, contiguous, no
ellipses, nothing added. A quote that does not occur in its unit is rejected.
Use your `grep` tool on `source.txt` to find and copy exact wording.

## Check, fix, finish

Run the checker early, once `work.json` and a first part of `concepts.jsonl` exist
(it prints this source's floors and how far you are), and again at the end:

    python3 check.py .

Fix everything it reports and repeat until it prints `RESULT: PASS`. It checks every quote against the text,
every key reference, the coverage tiling and the field values. Then finish with a
short report:

```
VERDICT: PASS — <n> concepts, <n> relations, <n> claims, <units covered>/<total units>
NOTES: anything a reviewer should know (damaged pages, untranslated Latin, two works in one volume…)
```

Work only inside your current directory. Do not edit any other file.

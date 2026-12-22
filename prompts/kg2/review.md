# Concept-map review — one whole source, round {ROUND}

A swarm has read every source of a corpus of British moral philosophy
(1650–1760), and the readings have been merged into one concept map. Every worker
also left comments for the others. You are reviewing what the map holds for ONE
source, against the whole text of that source and against what the other workers
said. This round's focus: **{LENS}**

Attached:

- `source.txt` — the complete text, with `[[p N | …]]` or `[[s NNNN]]` unit markers.
- `INSTRUCTIONS.md` — this file.
- `GLOBAL.md` — the map's concept inventory: `id | label | kind | works | definition`.
  Use these ids as concept keys.
- `HYPOTHESES.jsonl` — relations that OTHER works make between concepts this source
  discusses, and concepts other works use whose wording occurs in this source but which
  its extraction does not record.
- `COMMENTS.jsonl` — what the workers who read the other books wrote about concepts
  and relations this source attests: a sense they found, a distinction, a suspected
  confusion, a relation they would type differently.

Already in `./out/`: this source's current extraction (keys mapped to map ids) —
`work.json`, `concepts.jsonl`, `relations.jsonl`, `claims.jsonl`, `coverage.jsonl`,
`citations.jsonl` — and empty `review.jsonl`, `responses.jsonl`, `changes.jsonl`,
`comments.jsonl` for you to fill. The formats are given at the end of this file.

## What to do

1. Read the whole source.
2. **Check what is there.** For every concept and relation in `./out/`: is it really
   in this text, in this sense, with this direction and type, held by this author
   (or reported)? Fix what is wrong; delete what the text does not support. Re-weigh
   `salience`, `strength` and `confidence` against the whole work.
3. **Add what is missing**, up to and beyond this source's floors (below). Use a
   GLOBAL.md id as the key whenever the concept is the same concept in the same sense;
   coin a new snake_case key only for something genuinely new, and give it `"new": true`.
4. **Answer every hypothesis**, one line each in `./out/review.jsonl`:

```json
{"id": "h12", "verdict": "confirmed", "unit": "p 40", "quote": "exact words from that unit", "note": ""}
```
   `verdict`: `confirmed` (this source makes the link or discusses the concept — then it
   must also be in relations.jsonl / concepts.jsonl with this source's own evidence),
   `contradicted` (this source denies it — record the relation with
   `author_position: "rejects"` and evidence), or `absent` (this source does not
   address it; no quote needed).
5. **Answer every comment**, one line each in `./out/responses.jsonl`:

```json
{"id": "m3f2a9c01b", "response": "agree", "note": "Hutcheson draws the same distinction at p 112; recorded moral_sense and public_sense apart."}
```
   `response`: `agree` (this source bears it out — change the extraction accordingly),
   `disagree` (this source shows otherwise — say what it shows, with a unit), or
   `not_applicable` (this source has nothing on it). `note`: 6+ words.
6. **Leave comments** in `./out/comments.jsonl` (format below) wherever this source shows
   the others something: a sense, a distinction, a confusion in the map, a relation
   typed wrongly elsewhere. These go to every worker whose source touches the same
   concepts in the next round, and to the workers who write the map's definitions.
7. Log every change you made, one line each, in `./out/changes.jsonl`:

```json
{"action": "delete", "item": "relation self_love|reduces_to|benevolence", "reason": "reported view, not the author's; re-recorded as reported:Mandeville"}
```
   `action`: add, delete, modify. This log is how the map's convergence is measured:
   be complete, and do not change things for the sake of changing them.

Then run `python3 check.py .` and fix everything it reports until `RESULT: PASS`.
Finish with:

```
VERDICT: PASS — <n> concepts, <n> relations, <n> claims; changes: <n> added, <n> modified, <n> deleted; hypotheses: <n> confirmed, <n> contradicted, <n> absent; comments answered: <n>, left: <n>
```

Work only inside your current directory.

---

{EXTRACT_SPEC}

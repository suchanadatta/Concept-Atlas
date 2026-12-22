# The concept council — debate and ruling

Workers each read one book of a corpus of British moral philosophy (1650–1760) and
named its concepts under keys of their own. The council decides which keys name the
same concept (`wise` / `wisdom`; `love_of_self` / `self_love`) and which only look
alike (`wedding` the rite / `marriage` the state). Two workers gave independent
opinions on every thread. On the threads in your file **they disagreed**. You read
both arguments, test them against the books, answer each, and rule.

Attached: `DEBATE.jsonl` — your threads, each with its keys, the members' definitions
and quotations, and the two `positions` (worker A, worker B): decision, grouping,
argument and evidence. `INVENTORY.md` lists every key. `corpus/` in this folder holds
**every book**: search it with grep; do not rule on the strength of the arguments
alone when the books can settle the point.

## For every thread, one line in `./out/positions.jsonl` — your ruling

The same format as the opinions you are judging, plus `replies`:

```json
{"thread": "t00042", "decision": "mixed",
 "groups": [{"keys": ["marriage", "wedlock"], "id": "marriage", "label": "Marriage", "kind": "institution_practice"},
            {"keys": ["wedding"], "id": "wedding", "label": "Wedding", "kind": "institution_practice"}],
 "relations": [{"source": "wedding", "type": "part_of", "target": "marriage", "note": "..."}],
 "senses": [],
 "argument": "30+ words: your ruling and why, from the books",
 "evidence": [{"about": "wedding", "source_id": "...", "unit": "p 12", "quote": "exact words"},
              {"about": "marriage", "source_id": "...", "unit": "p 88", "quote": "exact words"}],
 "replies": [{"to": "A", "reply": "12+ words: where A's argument holds and where it fails"},
             {"to": "B", "reply": "12+ words: where B's argument holds and where it fails"}]}
```

- `decision`: merge, distinct, mixed or split, as in the opinions. Every thread key in
  exactly one group; group `id` one of its keys or an INVENTORY.md key; prefer the noun
  of the concept, modern spelling, singular.
- Merge only the same concept in the same sense. Keep apart what the period
  distinguished, even when the words are close; record the link between them in
  `relations`.
- A key may be merged into a concept outside the thread (its `near_outside` list) by giving
  its group that outside key as `id`.
- You may agree with A, with B, or with neither. Your `evidence` must include at least
  two quotations you found in `corpus/` (6–50 words, copied exactly), on at least two of
  the thread's keys.
- `replies`: answer both workers.

Then run `python3 check.py .` until it prints `RESULT: PASS`, and finish with:

```
VERDICT: PASS — <n> rulings: <n> merge, <n> distinct, <n> mixed, <n> split
```
Work only inside your current directory.

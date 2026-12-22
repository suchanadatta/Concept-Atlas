# Concept synthesis — one batch of concepts across the whole corpus

The concept map of a corpus of British moral philosophy (1650–1760) has been built
from every source, read in full by separate workers. Each concept now carries many
attestations: how each work defines and uses it, with verbatim evidence, and the
relations the works draw. Your job is to write the map's own entry for each concept
in your batch — what the period meant by it, where the works disagree, and where it
belongs in the map's taxonomy.

Attached: `BATCH.jsonl`, one concept per line, with its attestations (author, year,
the work's own definition, the author's position, evidence) and its strongest
relations (with who holds and who rejects them), and the `comments` the workers who
read the books left on it — senses they found, distinctions, suspected confusions. Weigh
the comments: where one names a sense or a distinction the attestations bear out, the
entry must reflect it; where comments conflict, the attestations decide.

## Write `./out/entries.jsonl`, one line per concept in BATCH.jsonl

```json
{"id": "self_love", "label": "Self-love",
 "definition": "3-6 sentences: what writers of this period meant by the term, grounded in the attestations — not a modern dictionary gloss.",
 "senses": [{"gloss": "regard for one's own happiness as such", "authors": ["Butler", "Hutcheson"]},
            {"gloss": "selfishness, the vicious excess of that regard", "authors": ["Mandeville"]}],
 "debate": "2-5 sentences: who held what, where they disagreed, and how the disagreement moved over the period. Name authors.",
 "domain": "Moral Psychology", "subdomain": "Passions and affections",
 "parents": ["passion"],
 "key_authors": ["Butler", "Hutcheson", "Mandeville"],
 "confidence": 0.9}
```

- `definition` and `debate` must be supported by the attestations in BATCH.jsonl. Do not
  add authors, dates or positions that are not there.
- `senses`: list two or more only when the attestations really use the word in different
  senses; otherwise give one sense or an empty list.
- `domain`, exactly one of: Moral Psychology; Virtues and Vices; Metaethics and Moral
  Epistemology; Natural Theology and Religion; Natural Law, Politics and Society;
  Metaphysics and Mind; Epistemology and Logic; Aesthetics and Taste; Women, Education
  and Marriage; Persons, Types and Exemplars; Method, Argument and Genre.
- `subdomain`: a short heading of your own within the domain.
- `parents`: ids (from BATCH.jsonl or the attestations' relations) of broader concepts
  this one falls under, if any.
- `confidence` 0–1: how well the attestations support your entry.

Then run `python3 check.py .` until it prints `RESULT: PASS`, and finish with:

```
VERDICT: PASS — <n> entries
```
Work only inside your current directory.

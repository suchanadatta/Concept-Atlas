#!/usr/bin/env python3
"""Check one worker's extraction against its source text.

    python3 check_extract.py <workdir>          # human report, exit 0 = PASS
    python3 check_extract.py <workdir> --json   # also print the JSON result

<workdir> holds source.txt (the reading text with [[p N]] / [[s NNNN]] markers),
TASK.json ({"source_id": ...}) and out/ with work.json, concepts.jsonl,
relations.jsonl, claims.jsonl, coverage.jsonl and optionally citations.jsonl.

Every quote is located in the text of the unit it cites (or that unit run on
into the next, for a quote across a page break). Matching ignores case,
punctuation, whitespace, line-break hyphenation and long-s; a quote that is
not there word for word but is a near match (>= 90% of its words, in order) is
accepted with a warning, and the merger later replaces it with the exact span.
Standard library only: workers run it with the system python3.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

GENRES = {"treatise", "essay", "sermon", "letters", "correspondence", "dialogue", "poem", "play",
          "pamphlet", "translation", "commentary", "textbook", "other"}
KINDS = {"virtue", "vice", "passion_affection", "faculty", "principle_law", "doctrine_position",
         "theological", "metaphysical", "epistemic", "social_political", "institution_practice",
         "gender_education", "aesthetic", "method_argument", "person_type", "other"}
CPOS = {"endorses", "rejects", "qualifies", "reports", "neutral"}
RPOS = {"endorses", "rejects", "qualifies"}
RTYPES = {"is_a", "part_of", "defined_as", "causes", "prevents", "requires", "enables", "grounds",
          "motivates", "regulates", "perfects", "corrupts", "opposes", "contrasts_with",
          "compatible_with", "reduces_to", "analogous_to", "expresses", "aims_at", "exemplifies",
          "derived_from"}
STANCES = {"supports", "opposes", "engages", "cites"}
CITE_KINDS = {"quotes", "cites", "alludes", "attacks", "defends"}
KEY_RE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
MARK_RE = re.compile(r"^\[\[([ps]) (\d+)[^\]]*\]\]\s*$")
UNIT_RE = re.compile(r"^\s*([ps])\s*(\d+)\s*$")
RANGE_RE = re.compile(r"^\s*([ps])\s*(\d+)\s*(?:[-–]\s*(?:[ps]\s*)?(\d+))?\s*$")
CHUNK_MAX = 10
COMMENT_KINDS = {"definition", "sense", "merge", "split", "relation_type", "direction", "missing", "evidence", "other"}


def floors(tokens: int, thin: bool = False) -> dict:
    """Minimum detail for a source of this length (tokens of reading text).

    Grows with the square root of length: a 20k-token pamphlet owes ~27 concepts,
    a 100k-token treatise ~60, a 550k-token volume the cap of 150. A source that
    says why it is thin (work.json "thin_source") owes half.
    """
    import math
    k = math.sqrt(max(int(tokens or 0), 1000) / 1000)
    f = dict(concepts=max(12, min(150, round(6 * k))), claims=max(6, min(60, round(2.5 * k))))
    f["relations"] = round(1.5 * f["concepts"])
    if thin:
        f = {key: max(4, v // 2) for key, v in f.items()}
    return f


def targets_text(tokens: int) -> str:
    f = floors(tokens)
    return (f"- at least **{f['concepts']} concepts**, **{f['relations']} relations** and **{f['claims']} claims**\n"
            f"- every concept with salience 0.5 or more: quotes from at least two different units\n"
            f"- every claim with importance 0.7 or more: an `argument` reconstruction\n"
            f"- coverage chunks of at most {CHUNK_MAX} units, each with a gist and its concepts")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace("ſ", "s").lower()
    s = re.sub(r"[­]", "", s)
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def flat(s: str) -> str:
    """Letters and digits only: spacing, line breaks and hyphenation cannot break a match."""
    return norm(s).replace(" ", "")


def load_units(text: str):
    """[(prefix, number, text)], in file order."""
    units, cur, buf = [], None, []
    for line in text.split("\n"):
        m = MARK_RE.match(line)
        if m:
            if cur:
                units.append((cur[0], cur[1], "\n".join(buf)))
            cur, buf = (m.group(1), int(m.group(2))), []
        elif line.startswith("=== END OF SOURCE"):
            break
        elif cur:
            buf.append(line)
    if cur:
        units.append((cur[0], cur[1], "\n".join(buf)))
    return units


def near(qw: list[str], tw: list[str]) -> float:
    """Best in-order word overlap of the quote against any window of the text."""
    n = len(qw)
    if not n or not tw:
        return 0.0
    first = {w for w in qw[:3]} | {w for w in qw[-3:]}
    best = 0.0
    starts = [i for i, w in enumerate(tw) if w in first] or range(0, max(1, len(tw) - n + 1))
    for i in starts:
        lo = max(0, i - n)
        win = tw[lo:i + n + 2]
        # LCS length between qw and win
        prev = [0] * (len(win) + 1)
        for a in qw:
            cur = [0]
            for j, b in enumerate(win):
                cur.append(prev[j] + 1 if a == b else max(prev[j + 1], cur[j]))
            prev = cur
        best = max(best, prev[-1] / n)
        if best >= 0.999:
            break
    return best


class Checker:
    def __init__(self, wd: Path):
        self.wd = wd
        self.errors: list[str] = []
        self.warnings: list[str] = []
        task = json.loads((wd / "TASK.json").read_text(encoding="utf-8")) if (wd / "TASK.json").exists() else {}
        self.source_id = task.get("source_id")
        self.units = load_units((wd / "source.txt").read_text(encoding="utf-8"))
        self.prefix = self.units[0][0] if self.units else "p"
        self.order = [n for _, n, _ in self.units]
        self.pos = {n: i for i, n in enumerate(self.order)}
        self.norm_text = {n: norm(t) for _, n, t in self.units}
        self.flat_text = {n: t.replace(" ", "") for n, t in self.norm_text.items()}
        self.quotes = {"checked": 0, "exact": 0, "near": 0, "failed": 0}

    def err(self, where, msg):
        self.errors.append(f"{where}: {msg}")

    def warn(self, where, msg):
        self.warnings.append(f"{where}: {msg}")

    def unit(self, s, where) -> int | None:
        m = UNIT_RE.match(str(s or ""))
        if not m:
            self.err(where, f"unit {s!r} is not like '{self.prefix} 12'")
            return None
        if m.group(1) != self.prefix:
            self.err(where, f"unit {s!r} uses '{m.group(1)}' but this source is cited with '{self.prefix}'")
            return None
        n = int(m.group(2))
        if n not in self.pos:
            self.err(where, f"unit {s!r} does not exist (units run {self.prefix} {self.order[0]}–{self.order[-1]})")
            return None
        return n

    def quote(self, ev, where, required=True):
        if not isinstance(ev, dict):
            self.err(where, "evidence item must be an object {unit, quote, note}")
            return
        n = self.unit(ev.get("unit"), where)
        q = ev.get("quote")
        if not isinstance(q, str) or not q.strip():
            if required:
                self.err(where, "evidence has no quote")
            return
        words = len(q.split())
        if words < 6 or words > 50:
            self.err(where, f"quote has {words} words; use 6-50")
        if "..." in q or "…" in q:
            self.err(where, "quote contains an ellipsis; quote one contiguous passage")
        if n is None:
            return
        self.quotes["checked"] += 1
        nq = norm(q)
        hay = self.norm_text[n]
        i = self.pos[n]
        if i + 1 < len(self.order):
            hay2 = hay + " " + self.norm_text[self.order[i + 1]]
        else:
            hay2 = hay
        fq = nq.replace(" ", "")
        fh = self.flat_text[n] + (self.flat_text[self.order[i + 1]] if i + 1 < len(self.order) else "")
        if nq and (nq in hay or nq in hay2 or (len(fq) >= 20 and fq in fh)):
            self.quotes["exact"] += 1
            return
        score = near(nq.split(), hay2.split())
        if score >= 0.9:
            self.quotes["near"] += 1
            self.warn(where, f"quote is a near match ({score:.0%}) in {ev.get('unit')}; copy it exactly")
            return
        # is it in some other unit?
        other = next((f"{self.prefix} {m}" for m, t in self.flat_text.items() if len(fq) >= 20 and fq in t), None)
        self.quotes["failed"] += 1
        hint = f" — it occurs in {other}" if other else ""
        self.err(where, f"quote not found in {ev.get('unit')}{hint}: \"{q[:90]}\"")

    def num(self, v, where, field):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not (0 <= v <= 1):
            self.err(where, f"{field} must be a number from 0 to 1, got {v!r}")

    def read_jsonl(self, name, required=True):
        p = self.wd / "out" / name
        if not p.exists():
            if required:
                self.err(name, "file missing")
            return []
        rows = []
        for i, line in enumerate(p.read_text(encoding="utf-8").split("\n"), 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError as e:
                self.err(f"{name}:{i}", f"not valid JSON ({e.msg} at col {e.colno})")
                continue
            if not isinstance(r, dict):
                self.err(f"{name}:{i}", "each line must be one JSON object")
                continue
            r["_line"] = i
            rows.append(r)
        return rows

    def run(self):
        out = self.wd / "out"
        # work.json
        try:
            work = json.loads((out / "work.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.err("work.json", "file missing"); work = {}
        except json.JSONDecodeError as e:
            self.err("work.json", f"not valid JSON ({e.msg} line {e.lineno})"); work = {}
        if work:
            if self.source_id and work.get("source_id") != self.source_id:
                self.err("work.json", f"source_id must be exactly {self.source_id!r}")
            if work.get("genre") not in GENRES:
                self.err("work.json", f"genre {work.get('genre')!r} not one of {sorted(GENRES)}")
            sw = len(str(work.get("summary") or "").split())
            if sw < 120:
                self.err("work.json", f"summary has {sw} words; write 250-500")
            elif sw < 250:
                self.warn("work.json", f"summary has {sw} words; 250-500 expected")
            for k in ("title", "author", "aims", "structure", "interlocutors"):
                if k not in work:
                    self.err("work.json", f"missing field {k!r}")
            for j, s in enumerate(work.get("structure") or []):
                self.range_(s.get("units") if isinstance(s, dict) else None, f"work.json structure[{j}]")
            for j, it in enumerate(work.get("interlocutors") or []):
                if not isinstance(it, dict) or it.get("stance") not in STANCES:
                    self.err(f"work.json interlocutors[{j}]", f"stance must be one of {sorted(STANCES)}")
        # concepts
        concepts = self.read_jsonl("concepts.jsonl")
        keys = {}
        for c in concepts:
            w = f"concepts.jsonl:{c['_line']}"
            k = c.get("key")
            if not isinstance(k, str) or not KEY_RE.match(k):
                self.err(w, f"key {k!r} must be snake_case ascii like 'self_love'"); continue
            if k in keys:
                self.err(w, f"duplicate key {k!r} (also line {keys[k]})")
            keys[k] = c["_line"]
            w = f"concepts.jsonl:{c['_line']} ({k})"
            if not c.get("label"):
                self.err(w, "missing label")
            sf = c.get("surface_forms")
            if not isinstance(sf, list) or not sf or not all(isinstance(x, str) and x.strip() for x in sf):
                self.err(w, "surface_forms must be a non-empty list of strings")
            if c.get("kind") not in KINDS:
                self.err(w, f"kind {c.get('kind')!r} not one of {sorted(KINDS)}")
            if c.get("author_position") not in CPOS:
                self.err(w, f"author_position {c.get('author_position')!r} not one of {sorted(CPOS)}")
            if len(str(c.get("definition_in_source") or "").split()) < 15:
                self.err(w, "definition_in_source must be 2-4 sentences (15+ words)")
            self.num(c.get("salience"), w, "salience")
            us = c.get("units")
            if not isinstance(us, list) or not us:
                self.err(w, "units must be a non-empty list like ['p 12', 'p 13']")
            else:
                for u in us:
                    self.unit(u, w)
            ev = c.get("evidence")
            if not isinstance(ev, list) or not (1 <= len(ev) <= 5):
                self.err(w, "evidence must be a list of 1-5 items")
            else:
                for e in ev:
                    self.quote(e, w)
                sal = c.get("salience")
                if isinstance(sal, (int, float)) and sal >= 0.5 and isinstance(us, list) and len(us) >= 2:
                    distinct = {str(e.get("unit")).replace(" ", "") for e in ev if isinstance(e, dict)}
                    if len(distinct) < 2:
                        self.err(w, "salience 0.5+ needs quotes from at least two different units")
            for sv in c.get("senses_in_source") or []:
                if not isinstance(sv, dict) or not str(sv.get("gloss") or "").strip():
                    self.err(w, "senses_in_source items need a gloss")
        # relations
        rels = self.read_jsonl("relations.jsonl")
        seen = {}
        for r in rels:
            w = f"relations.jsonl:{r['_line']} ({r.get('source')} {r.get('type')} {r.get('target')})"
            for end in ("source", "target"):
                if r.get(end) not in keys:
                    self.err(w, f"{end} {r.get(end)!r} is not a key in concepts.jsonl")
            if r.get("source") == r.get("target"):
                self.err(w, "source and target are the same")
            if r.get("type") not in RTYPES:
                self.err(w, f"type {r.get('type')!r} not one of {sorted(RTYPES)}")
            ab = r.get("asserted_by")
            if not isinstance(ab, str) or not (ab == "author" or re.match(r"^reported:\S", ab)):
                self.err(w, "asserted_by must be 'author' or 'reported:<Name>'")
            if r.get("author_position") not in RPOS:
                self.err(w, f"author_position {r.get('author_position')!r} not one of {sorted(RPOS)}")
            self.num(r.get("strength"), w, "strength")
            self.num(r.get("confidence"), w, "confidence")
            if not str(r.get("explanation") or "").strip():
                self.err(w, "missing explanation")
            sig = (r.get("source"), r.get("type"), r.get("target"), ab)
            if sig in seen:
                self.err(w, f"duplicate of line {seen[sig]}; merge their evidence")
            seen[sig] = r["_line"]
            ev = r.get("evidence")
            if not isinstance(ev, list) or not (1 <= len(ev) <= 3):
                self.err(w, "evidence must be a list of 1-3 items")
            else:
                for e in ev:
                    self.quote(e, w)
        # claims
        claims = self.read_jsonl("claims.jsonl")
        cids = {c.get("id") for c in claims}
        for c in claims:
            w = f"claims.jsonl:{c['_line']} ({c.get('id')})"
            if not re.match(r"^c\d+$", str(c.get("id"))):
                self.err(w, "id must be like 'c12'")
            if len(str(c.get("text") or "").split()) < 5:
                self.err(w, "text must state the thesis in a full sentence")
            cs = c.get("concepts")
            if not isinstance(cs, list) or not cs:
                self.err(w, "concepts must list at least one key")
            else:
                for k in cs:
                    if k not in keys:
                        self.err(w, f"concept {k!r} is not a key in concepts.jsonl")
            for s in c.get("supports") or []:
                if s not in cids:
                    self.err(w, f"supports {s!r}: no such claim id")
            ab = c.get("asserted_by")
            if not isinstance(ab, str) or not (ab == "author" or re.match(r"^reported:\S", ab)):
                self.err(w, "asserted_by must be 'author' or 'reported:<Name>'")
            if c.get("author_position") not in RPOS:
                self.err(w, f"author_position must be one of {sorted(RPOS)}")
            self.num(c.get("importance"), w, "importance")
            imp = c.get("importance")
            if isinstance(imp, (int, float)) and imp >= 0.7 and len(str(c.get("argument") or "").split()) < 15:
                self.err(w, "importance 0.7+ needs an argument: 1-3 sentences, premises then conclusion (15+ words)")
            ev = c.get("evidence")
            if not isinstance(ev, list) or not ev:
                self.err(w, "evidence must list at least one quote")
            else:
                for e in ev[:4]:
                    self.quote(e, w)
        # coverage
        cov = self.read_jsonl("coverage.jsonl")
        expect = 0
        for c in cov:
            w = f"coverage.jsonl:{c['_line']}"
            rg = self.range_(c.get("units"), w)
            if not rg:
                continue
            a, b = rg
            if a != expect:
                want = f"{self.prefix} {self.order[expect]}" if expect < len(self.order) else "nothing (already complete)"
                self.err(w, f"chunk starts at {self.prefix} {self.order[a]} but the next uncovered unit is {want}")
            if b - a + 1 > CHUNK_MAX:
                self.err(w, f"chunk spans {b - a + 1} units; at most {CHUNK_MAX}")
            if not str(c.get("gist") or "").strip():
                self.err(w, "missing gist")
            for k in c.get("concepts") or []:
                if k not in keys:
                    self.err(w, f"concept {k!r} is not a key in concepts.jsonl")
            expect = max(expect, b + 1)
        if cov and expect < len(self.order):
            self.err("coverage.jsonl", f"stops before the end: units {self.prefix} {self.order[expect]}–"
                                       f"{self.order[-1]} are not covered")
        # citations (optional)
        for c in self.read_jsonl("citations.jsonl", required=False):
            w = f"citations.jsonl:{c['_line']}"
            if c.get("kind") not in CITE_KINDS:
                self.err(w, f"kind must be one of {sorted(CITE_KINDS)}")
            if not c.get("target_author"):
                self.err(w, "missing target_author")
            if c.get("quote"):
                self.quote(c, w)
            else:
                self.unit(c.get("unit"), w)
        # comments for the other workers (optional)
        for c in self.read_jsonl("comments.jsonl", required=False):
            w = f"comments.jsonl:{c['_line']}"
            t = str(c.get("target") or "")
            if t.startswith("concept:"):
                pass
            elif t.startswith("relation:") and len(t[9:].split("|")) == 3:
                if t[9:].split("|")[1] not in RTYPES:
                    self.err(w, f"relation type in {t!r} is not one of the 21 types")
            else:
                self.err(w, "target must be 'concept:<key>' or 'relation:<source>|<type>|<target>'")
            if c.get("kind") not in COMMENT_KINDS:
                self.err(w, f"kind must be one of {sorted(COMMENT_KINDS)}")
            if len(str(c.get("comment") or "").split()) < 8:
                self.err(w, "comment must say something a reader of another book can use (8+ words)")
            if c.get("quote"):
                self.quote(c, w)
        # review rounds: keys are map ids, hypotheses answered, changes logged
        task = json.loads((self.wd / "TASK.json").read_text(encoding="utf-8")) if (self.wd / "TASK.json").exists() else {}
        if task.get("mode") == "review":
            self.review_checks(concepts, rels, keys)
        # quantity: floors from the source's length (see floors())
        n_units = len(self.order)
        tokens = task.get("tokens") or len((self.wd / "source.txt").read_text(encoding="utf-8")) // 3
        thin = len(str((work or {}).get("thin_source") or "").split()) >= 6
        need = floors(tokens, thin)
        self.need = need
        if len(keys) < need["concepts"]:
            self.err("concepts.jsonl", f"{len(keys)} concepts; this source owes at least {need['concepts']}")
        if len(rels) < need["relations"]:
            self.err("relations.jsonl", f"{len(rels)} relations; this source owes at least {need['relations']}")
        if len(claims) < need["claims"]:
            self.err("claims.jsonl", f"{len(claims)} claims; this source owes at least {need['claims']}")
        self.counts = dict(concepts=len(keys), relations=len(rels), claims=len(claims),
                           coverage_chunks=len(cov), units=n_units,
                           units_covered=min(expect, n_units))

    def review_checks(self, concepts, rels, keys):
        gids = set()
        gp = self.wd / "GLOBAL.md"
        if gp.exists():
            for line in gp.read_text(encoding="utf-8").split("\n"):
                m = re.match(r"^([a-z0-9_]+) \|", line)
                if m:
                    gids.add(m.group(1))
        for c in concepts:
            k = c.get("key")
            if gids and k not in gids and not c.get("new"):
                self.err(f"concepts.jsonl:{c['_line']} ({k})",
                         "key is not a GLOBAL.md id; use the map id for this concept, or mark a genuinely new "
                         "concept with \"new\": true")
        hyps = []
        hp = self.wd / "HYPOTHESES.jsonl"
        if hp.exists():
            hyps = [json.loads(l) for l in hp.read_text(encoding="utf-8").split("\n") if l.strip()]
        answers = {}
        for r in self.read_jsonl("review.jsonl"):
            w = f"review.jsonl:{r['_line']} ({r.get('id')})"
            if r.get("id") in answers:
                self.err(w, f"hypothesis answered twice (also line {answers[r['id']]['_line']})")
            answers[r.get("id")] = r
            v = r.get("verdict")
            if v not in ("confirmed", "contradicted", "absent"):
                self.err(w, "verdict must be confirmed, contradicted or absent")
            elif v != "absent":
                self.quote(r, w)
        rel_sigs = {}
        for r in rels:
            rel_sigs.setdefault((r.get("source"), r.get("type"), r.get("target")), []).append(r)
            if r.get("type") in ("contrasts_with", "compatible_with", "opposes", "analogous_to"):
                rel_sigs.setdefault((r.get("target"), r.get("type"), r.get("source")), []).append(r)
        for h in hyps:
            hid = h.get("id")
            a = answers.get(hid)
            if a is None:
                self.err("review.jsonl", f"hypothesis {hid} not answered")
                continue
            v = a.get("verdict")
            if h.get("kind") == "relation" and v in ("confirmed", "contradicted"):
                found = rel_sigs.get((h.get("source"), h.get("type"), h.get("target")), [])
                if not found:
                    self.err(f"review.jsonl ({hid})", f"{v}, but relations.jsonl has no "
                             f"{h.get('source')} {h.get('type')} {h.get('target')} with this source's evidence")
                elif v == "contradicted" and not any(x.get("author_position") == "rejects" for x in found):
                    self.err(f"review.jsonl ({hid})", "contradicted, but the relation is not recorded with "
                                                      "author_position \"rejects\"")
            if h.get("kind") == "concept" and v == "confirmed" and h.get("concept") not in keys:
                self.err(f"review.jsonl ({hid})", f"confirmed, but concept {h.get('concept')!r} is not in concepts.jsonl")
        extra = [k for k in answers if k not in {h.get("id") for h in hyps}]
        if extra:
            self.err("review.jsonl", f"answers for unknown hypothesis ids: {extra[:8]}")
        # every comment from the other workers answered
        coms = []
        cp = self.wd / "COMMENTS.jsonl"
        if cp.exists():
            coms = [json.loads(l) for l in cp.read_text(encoding="utf-8").split("\n") if l.strip()]
        resp = {}
        for r in self.read_jsonl("responses.jsonl"):
            w = f"responses.jsonl:{r['_line']} ({r.get('id')})"
            if r.get("id") in resp:
                self.err(w, "comment answered twice")
            resp[r.get("id")] = r
            if r.get("response") not in ("agree", "disagree", "not_applicable"):
                self.err(w, "response must be agree, disagree or not_applicable")
            if len(str(r.get("note") or "").split()) < 6:
                self.err(w, "note must say what this source shows (6+ words)")
        want = {c.get("id") for c in coms}
        missing = [i for i in want if i not in resp]
        if missing:
            self.err("responses.jsonl", f"{len(missing)} comments not answered, e.g. {missing[:6]}")
        unknown = [i for i in resp if i not in want]
        if unknown:
            self.err("responses.jsonl", f"answers for unknown comment ids: {unknown[:6]}")
        self.comment_counts = dict(received=len(want), answered=len(want) - len(missing))
        for r in self.read_jsonl("changes.jsonl"):
            if r.get("action") not in ("add", "delete", "modify"):
                self.err(f"changes.jsonl:{r['_line']}", "action must be add, delete or modify")
            if not str(r.get("item") or "").strip():
                self.err(f"changes.jsonl:{r['_line']}", "missing item")
        self.review_counts = dict(hypotheses=len(hyps), answered=len(answers),
                                  confirmed=sum(1 for a in answers.values() if a.get("verdict") == "confirmed"),
                                  contradicted=sum(1 for a in answers.values() if a.get("verdict") == "contradicted"),
                                  absent=sum(1 for a in answers.values() if a.get("verdict") == "absent"))

    def range_(self, s, where):
        m = RANGE_RE.match(str(s or ""))
        if not m:
            self.err(where, f"units {s!r} must look like '{self.prefix} 0-11' or '{self.prefix} 12'")
            return None
        if m.group(1) != self.prefix:
            self.err(where, f"units {s!r} must use '{self.prefix}'")
            return None
        a, b = int(m.group(2)), int(m.group(3) or m.group(2))
        if a not in self.pos or b not in self.pos:
            self.err(where, f"units {s!r} outside {self.prefix} {self.order[0]}–{self.order[-1]}")
            return None
        if self.pos[b] < self.pos[a]:
            self.err(where, f"units {s!r} run backwards")
            return None
        return self.pos[a], self.pos[b]


def main():
    wd = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    ck = Checker(wd)
    ck.run()
    q = ck.quotes
    ok = not ck.errors
    print(f"source {ck.source_id}: {ck.counts}")
    if getattr(ck, "need", None):
        print(f"floors for this source: {ck.need['concepts']} concepts, {ck.need['relations']} relations, "
              f"{ck.need['claims']} claims")
    print(f"quotes: {q['checked']} checked, {q['exact']} exact, {q['near']} near, {q['failed']} not found")
    if ck.errors:
        print(f"\nERRORS ({len(ck.errors)}), fix all of them:")
        for e in ck.errors[:80]:
            print(" -", e)
        if len(ck.errors) > 80:
            print(f" ... and {len(ck.errors) - 80} more; run again after fixing these")
    if ck.warnings:
        print(f"\nwarnings ({len(ck.warnings)}):")
        for w in ck.warnings[:25]:
            print(" -", w)
    print(f"\nRESULT: {'PASS' if ok else 'FAIL'}" + ("" if ok else f" ({len(ck.errors)} errors)"))
    res = dict(source_id=ck.source_id, ok=ok, counts=ck.counts, quotes=q,
               errors=ck.errors, warnings=ck.warnings)
    try:
        (wd / "out" / "_check.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

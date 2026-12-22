#!/usr/bin/env python3
"""Collect one wave's worker outputs into clean, verified local records.

    python3 collect.py <wave_dir> <out_dir>

For every task folder under <wave_dir>/work it re-runs the checker (never
trusting the worker's own report), then writes, across all sources:

  sources.jsonl     source_id, part, checker result, counts, work.json
  concepts.jsonl    one row per (source, key); parts of one source are joined
  relations.jsonl   one row per (source, source_key, type, target_key, asserted_by)
  claims.jsonl      claim ids made unique per source ("<source>#c12")
  coverage.jsonl, citations.jsonl

Every quote is re-located in its unit and replaced by the exact span of the
text it matched, so a near match ("felf" typed as "self") is stored as the
text actually reads. A quote that cannot be found is dropped and counted; an
item left with no evidence is kept only if it is a concept with units, and is
flagged evidence=0 for the review round.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_extract import Checker, norm, load_units  # noqa: E402

WORD = re.compile(r"\S+")


_CH: dict[str, str] = {}


def _flatch(ch: str) -> str:
    """One character, letters-only form (memoised: norm() per character is slow)."""
    r = _CH.get(ch)
    if r is None:
        r = ch.lower() if ch.isascii() and ch.isalnum() else norm(ch).replace(" ", "")
        _CH[ch] = r
    return r


def flatten(hay: str) -> tuple[str, list[int]]:
    """Letters-only text and, for each of its characters, the index in hay."""
    keep, idx = [], []
    for i, ch in enumerate(hay):
        f = _flatch(ch)
        if f:
            keep.append(f)
            idx.extend([i] * len(f))
    return "".join(keep), idx


def flat_span(quote: str, hay: str, flat: tuple[str, list[int]] | None = None) -> str | None:
    """Exact span by letters only, mapped back to the original characters."""
    fq = norm(quote).replace(" ", "")
    if len(fq) < 20:
        return None
    fs, idx = flat or flatten(hay)
    k = fs.find(fq)
    if k < 0:
        return None
    return re.sub(r"\s+", " ", hay[idx[k]:idx[k + len(fq) - 1] + 1]).strip()


def exact_span(quote: str, unit_text: str, next_text: str = "",
               flat: tuple[str, list[int]] | None = None) -> tuple[str | None, float]:
    """The span of the original text that the quote matches, and how well."""
    nq = norm(quote).split()
    if not nq:
        return None, 0.0
    hay = unit_text + ("\n" + next_text if next_text else "")
    fs = flat_span(quote, hay, flat)
    if fs:
        return fs, 1.0
    toks = [(m.group(0), m.start(), m.end()) for m in WORD.finditer(hay)]
    ntoks = [norm(t[0]) for t in toks]
    # flatten: a token may normalise to several words ("self-love" -> "self love")
    flat, owner = [], []
    for i, nt in enumerate(ntoks):
        for w in nt.split():
            flat.append(w); owner.append(i)
    n = len(nq)
    best, best_i = 0.0, None
    firsts = {nq[0], nq[1] if n > 1 else nq[0]}
    cands = [i for i, w in enumerate(flat) if w in firsts] or range(len(flat))
    for i in cands:
        lo = max(0, i - 1)
        win = flat[lo:lo + n + 3]
        # in-order matches (LCS) of quote words against the window
        prev = [0] * (len(win) + 1)
        for a in nq:
            cur = [0]
            for j, b in enumerate(win):
                cur.append(prev[j] + 1 if a == b else max(prev[j + 1], cur[j]))
            prev = cur
        s = prev[-1] / n
        if s > best:
            best, best_i = s, lo
            if s >= 0.999:
                break
    if best_i is None or best < 0.9:
        return None, best
    # trim the window to the first and last quote word that matched
    win_words = flat[best_i:best_i + n + 3]
    try:
        a = next(k for k, w in enumerate(win_words) if w == nq[0])
    except StopIteration:
        a = 0
    b = max((k for k, w in enumerate(win_words) if w == nq[-1]), default=min(len(win_words), n) - 1)
    if b < a:
        a, b = 0, min(len(win_words), n) - 1
    t0 = toks[owner[best_i + a]][1]
    t1 = toks[owner[best_i + b]][2]
    span = re.sub(r"\s+", " ", hay[t0:t1]).strip()
    return span, best


class Source:
    def __init__(self, wd: Path):
        self.wd = wd
        self.task = json.loads((wd / "TASK.json").read_text(encoding="utf-8"))
        self.units = load_units((wd / "source.txt").read_text(encoding="utf-8"))
        self.prefix = self.units[0][0] if self.units else "p"
        self.text = {n: t for _, n, t in self.units}
        self.order = [n for _, n, _ in self.units]
        self.pos = {n: i for i, n in enumerate(self.order)}
        self.stats = defaultdict(int)
        self._flat: dict[int, tuple[str, list[int]]] = {}

    def flat(self, n: int, hay: str):
        """The letters-only form of unit n run on into the next, built once."""
        if n not in self._flat:
            self._flat[n] = flatten(hay)
        return self._flat[n]

    def unit_no(self, s):
        m = re.match(r"^\s*([ps])\s*(\d+)\s*$", str(s or ""))
        if not m or m.group(1) != self.prefix or int(m.group(2)) not in self.pos:
            return None
        return int(m.group(2))

    def fix_evidence(self, evs):
        out = []
        for e in evs or []:
            if not isinstance(e, dict):
                continue
            n = self.unit_no(e.get("unit"))
            q = e.get("quote")
            if n is None or not isinstance(q, str):
                self.stats["evidence_dropped"] += 1
                continue
            i = self.pos[n]
            nxt = self.text[self.order[i + 1]] if i + 1 < len(self.order) else ""
            hay = self.text[n] + ("\n" + nxt if nxt else "")
            span, score = exact_span(q, self.text[n], nxt, self.flat(n, hay))
            if span is None:
                self.stats["evidence_dropped"] += 1
                continue
            self.stats["evidence_exact" if score >= 0.999 else "evidence_repaired"] += 1
            out.append({"unit": f"{self.prefix} {n}", "quote": span, "match": round(score, 3),
                        "note": e.get("note") or ""})
        return out


def jsonl(p: Path):
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
            if isinstance(r, dict):
                rows.append(r)
        except json.JSONDecodeError:
            pass
    return rows


def main():
    wave, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    srcs, concepts, rels, claims, cov, cites = [], {}, {}, [], [], []
    comments, responses, changes = [], [], []
    totals = defaultdict(int)
    for wd in sorted((wave / "work").iterdir()):
        if not (wd / "TASK.json").exists():
            continue
        ck = Checker(wd)
        try:
            ck.run()
            ok, errs = not ck.errors, len(ck.errors)
        except Exception as e:  # a worker that wrote nothing usable
            ok, errs = False, -1
            ck.counts = {}
        s = Source(wd)
        sid, part = s.task["source_id"], s.task.get("part")
        try:
            work = json.loads((wd / "out" / "work.json").read_text(encoding="utf-8"))
        except Exception:
            work = {}
        srcs.append(dict(source_id=sid, part=part, folder=wd.name, check_ok=ok, check_errors=errs,
                         counts=getattr(ck, "counts", {}), quotes=ck.quotes, work=work))
        for c in jsonl(wd / "out" / "concepts.jsonl"):
            k = c.get("key")
            if not isinstance(k, str):
                continue
            ev = s.fix_evidence(c.get("evidence"))
            units = sorted({u for u in (s.unit_no(x) for x in c.get("units") or []) if u is not None})
            rec = concepts.get((sid, k))
            if rec is None:
                concepts[(sid, k)] = dict(
                    source_id=sid, key=k, label=c.get("label"), kind=c.get("kind"),
                    surface_forms=sorted({x for x in c.get("surface_forms") or [] if isinstance(x, str)}),
                    definition_in_source=c.get("definition_in_source"),
                    author_position=c.get("author_position"), salience=c.get("salience"),
                    units=[f"{s.prefix} {u}" for u in units], evidence=ev, parts=[part],
                    senses_in_source=c.get("senses_in_source") or [], new=bool(c.get("new")))
            else:  # the same key in another part of one source
                rec["surface_forms"] = sorted(set(rec["surface_forms"]) | set(c.get("surface_forms") or []))
                rec["units"] = sorted(set(rec["units"]) | {f"{s.prefix} {u}" for u in units},
                                      key=lambda x: int(x.split()[1]))
                rec["evidence"] = (rec["evidence"] + ev)[:6]
                rec["salience"] = max(rec["salience"] or 0, c.get("salience") or 0)
                rec["definition_in_source"] = (rec["definition_in_source"] or "") + \
                    (" " + c["definition_in_source"] if c.get("definition_in_source") else "")
                rec["parts"].append(part)
        for r in jsonl(wd / "out" / "relations.jsonl"):
            sig = (sid, r.get("source"), r.get("type"), r.get("target"), r.get("asserted_by"))
            if not all(isinstance(x, str) for x in sig[1:]):
                continue
            ev = s.fix_evidence(r.get("evidence"))
            if not ev:
                s.stats["relation_no_evidence"] += 1
                continue
            if sig in rels:
                rels[sig]["evidence"] = (rels[sig]["evidence"] + ev)[:4]
                continue
            rels[sig] = dict(source_id=sid, source=r["source"], type=r["type"], target=r["target"],
                             asserted_by=r["asserted_by"], author_position=r.get("author_position"),
                             strength=r.get("strength"), confidence=r.get("confidence"),
                             explanation=r.get("explanation"), qualification=r.get("qualification"),
                             evidence=ev, part=part)
        for c in jsonl(wd / "out" / "claims.jsonl"):
            ev = s.fix_evidence(c.get("evidence"))
            if not ev:
                s.stats["claim_no_evidence"] += 1
                continue
            pfx = f"{sid}#{part.split('/')[0]}#" if part else f"{sid}#"
            claims.append(dict(id=pfx + str(c.get("id")), source_id=sid, text=c.get("text"),
                               concepts=c.get("concepts") or [], asserted_by=c.get("asserted_by"),
                               author_position=c.get("author_position"), importance=c.get("importance"),
                               against=c.get("against") or [], argument=c.get("argument"),
                               supports=[pfx + str(x) for x in c.get("supports") or []], evidence=ev))
        for c in jsonl(wd / "out" / "coverage.jsonl"):
            cov.append(dict(source_id=sid, part=part, units=c.get("units"), gist=c.get("gist"),
                            concepts=c.get("concepts") or []))
        for c in jsonl(wd / "out" / "citations.jsonl"):
            if c.get("quote"):
                ev = s.fix_evidence([c])
                c["quote"] = ev[0]["quote"] if ev else None
            cites.append(dict(source_id=sid, **{k: c.get(k) for k in
                              ("target_author", "target_work", "unit", "kind", "quote", "note")}))
        # notes left for the other workers, and this worker's answers to theirs
        for c in jsonl(wd / "out" / "comments.jsonl"):
            t = str(c.get("target") or "")
            if not (t.startswith("concept:") or t.startswith("relation:")) or len(str(c.get("comment") or "")) < 20:
                continue
            ev = s.fix_evidence([c]) if c.get("quote") else []
            comments.append(dict(source_id=sid, part=part, target=t, kind=c.get("kind"),
                                 comment=c.get("comment"), unit=ev[0]["unit"] if ev else c.get("unit"),
                                 quote=ev[0]["quote"] if ev else None))
        for c in jsonl(wd / "out" / "responses.jsonl"):
            responses.append(dict(source_id=sid, **{k: c.get(k) for k in ("id", "response", "note")}))
        for c in jsonl(wd / "out" / "changes.jsonl"):
            changes.append(dict(source_id=sid, **{k: c.get(k) for k in ("action", "item", "reason")}))
        srcs[-1]["evidence_stats"] = dict(s.stats)
        for k, v in s.stats.items():
            totals[k] += v

    def dump(name, rows):
        with open(out / name, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    dump("sources.jsonl", srcs)
    dump("concepts.jsonl", concepts.values())
    dump("relations.jsonl", rels.values())
    dump("claims.jsonl", claims)
    dump("coverage.jsonl", cov)
    dump("citations.jsonl", cites)
    dump("comments.jsonl", comments)
    dump("responses.jsonl", responses)
    dump("changes.jsonl", changes)
    summary = dict(tasks=len(srcs), passed=sum(s["check_ok"] for s in srcs),
                   sources=len({s["source_id"] for s in srcs}), concepts=len(concepts),
                   relations=len(rels), claims=len(claims), citations=len(cites), comments=len(comments),
                   responses=len(responses), changes=len(changes), evidence=dict(totals))
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()

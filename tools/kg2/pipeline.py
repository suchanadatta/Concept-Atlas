#!/usr/bin/env python3
"""Drive the concept-map reconstruction to convergence, unattended.

    nohup setsid python3 tools/kg2/pipeline.py [--max-rounds 6] [--variant nothink] \
        >> $BMORAL_KG2/pipeline.log 2>&1 &

Round 1   extract every source -> retry failures -> collect -> canonicalise ->
          merge -> synthesise core concepts -> merge with entries
Round k   review every source against map k-1 -> retry -> collect ->
          canonicalise new keys -> merge (delta vs k-1) -> re-synthesise changed
          concepts -> merge -> converged?

Every step is idempotent (it checks for its output first), so a crash or a
restart resumes where it stopped. State: <KG>/state.json; log: stdout.

Convergence (all must hold, on the map's core — items held by 2+ works or
carrying real weight):
  concept Jaccard >= 0.97, relation Jaccard >= 0.93, mean weight drift <= 0.02,
  and reviewers' logged changes <= 3 per source. Stops at --max-rounds anyway.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from paths import KG, KG2  # noqa: E402
from providers import ALL as PROVIDERS  # noqa: E402

PY = sys.executable
STATE = KG / "state.json"
CONV = dict(concept_jaccard=0.97, relation_jaccard=0.93, relation_weight_drift=0.02, changes_per_source=3.0)


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def sh(cmd, **kw):
    log("$", " ".join(map(str, cmd)))
    return subprocess.run(list(map(str, cmd)), check=True, **kw)


def state():
    return json.loads(STATE.read_text()) if STATE.exists() else {"rounds": {}}


def save(st):
    STATE.write_text(json.dumps(st, indent=1))


def wave_run(wave: Path, agent: str, jobs: int, timeout: int, variant: str | None):
    """Launch a wave unless it already finished; then one resume pass over failures."""
    if (wave / "DONE").exists():
        log("wave already done:", wave.name); return
    env = dict(**__import__("os").environ)
    if variant:
        env["KG_VARIANT"] = variant
    if not (wave / "LAUNCHED").exists():
        (wave / "LAUNCHED").write_text(time.strftime("%c"))
        sh(["bash", KG2 / "launch_wave.sh", wave, jobs, timeout, agent], env=env)
    else:
        # a restart after a crash: the wave's detached workers may still be running;
        # never put a second worker in a folder that has one
        while subprocess.run(["pgrep", "-f", f"swarm.sh .* -o {wave}/"], capture_output=True).returncode == 0:
            log("waiting for the running wave to finish:", wave.name)
            time.sleep(60)
    retry = make_retry(wave)
    if retry:
        log(f"{retry} tasks failed their check; resume pass")
        sh(["bash", KG2 / "launch_wave.sh", wave / "retry", jobs, timeout, agent], env=env)
    (wave / "DONE").write_text(time.strftime("%c"))


def make_retry(wave: Path) -> int:
    """Tasks whose output fails its checker get a second run in the same folder."""
    rdir = wave / "retry"
    if rdir.exists():
        return 0
    lines = []
    # the wave's own task files and any overflow wave nested in it; never the retry itself
    for f in sorted(p for p in wave.rglob("tasks-*.txt") if "retry" not in p.relative_to(wave).parts):
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            wd = Path(line.split("@@dir=", 1)[1].split("@@", 1)[0])
            r = subprocess.run([PY, wd / "check.py", wd], capture_output=True, text=True, cwd=wd)
            if r.returncode != 0:
                msg = ("Your earlier run on this task stopped before it was finished; ./out/ holds what it wrote. "
                       "Run `python3 check.py .`, complete whatever is missing and fix every error until it prints "
                       "RESULT: PASS. The attached INSTRUCTIONS.md is still your specification. "
                       "End with the VERDICT line.")
                head = line.split(" ", 1)[0]
                attach = " ".join(t for t in line.split() if t.startswith("@@attach="))
                lines.append(f"{head} {attach} {msg}")
    if not lines:
        return 0
    rdir.mkdir()
    provs = PROVIDERS
    plan = {}
    for i, l in enumerate(lines):
        plan.setdefault(provs[i % len(provs)], []).append(l)
    for p, ls in plan.items():
        (rdir / f"tasks-{p}.txt").write_text("\n".join(ls) + "\n")
    return len(lines)


def changes_per_source(wave: Path) -> float:
    n, k = 0, 0
    for wd in (wave / "work").iterdir():
        p = wd / "out" / "changes.jsonl"
        if p.exists():
            k += 1
            n += sum(1 for l in p.read_text().splitlines() if l.strip())
    return n / max(1, k)


def merge(collected, out, canon, meta=None, prev=None):
    cmd = [PY, KG2 / "merge.py", collected, out, "--canon", canon]
    if meta:
        cmd += ["--meta", meta]
    if prev:
        cmd += ["--prev", prev]
    sh(cmd, stdout=subprocess.DEVNULL)
    return json.loads((Path(out) / "metrics.json").read_text())


def round1(a, st):
    W, M = KG / "waves", KG / "maps" / "r1"
    M.mkdir(parents=True, exist_ok=True)
    ex = W / "r1-extract"
    if not ex.exists():
        sh([PY, KG2 / "prepare_wave.py", ex, "--kind", "extract"])
    wave_run(ex, "kg-extractor", a.jobs, a.timeout, a.variant)
    if not (M / "collected" / "summary.json").exists():
        sh([PY, KG2 / "collect.py", ex, M / "collected"])
    council(M, W, "r1", a)
    merge(M / "collected", M / "map0", M / "canon.json")
    sw = W / "r1-synth"
    if not sw.exists():
        sh([PY, KG2 / "synth.py", "prep", M / "map0", sw])
    wave_run(sw, "kg-worker", a.jobs, 3600, a.judge_variant)
    if not (M / "meta.json").exists():
        sh([PY, KG2 / "synth.py", "apply", sw, M / "meta.json"])
    m = merge(M / "collected", M / "map", M / "canon.json", M / "meta.json")
    export(M, 1)
    st["rounds"]["1"] = dict(metrics=m, wave=str(ex), map=str(M / "map"), canon=str(M / "canon.json"),
                             meta=str(M / "meta.json"))
    save(st)


def round_k(k, a, st):
    prev = st["rounds"][str(k - 1)]
    W, M = KG / "waves", KG / "maps" / f"r{k}"
    M.mkdir(parents=True, exist_ok=True)
    rw = W / f"r{k}-review"
    if not rw.exists():
        cmd = [PY, KG2 / "prepare_review.py", k, prev["wave"], prev["map"], rw]
        if k >= 3:
            # only new or changed items become hypotheses again, and a source with
            # nothing new to consider keeps its extraction without a re-read
            cmd += ["--since", st["rounds"][str(k - 2)]["map"], "--active-only"]
        sh(cmd)
    wave_run(rw, "kg-worker", a.jobs, a.timeout, a.variant)
    if not (M / "collected" / "summary.json").exists():
        sh([PY, KG2 / "collect.py", rw, M / "collected"])
    # the council argues out the keys reviewers coined that the map does not know,
    # and every key a reader has since asked to merge or split
    canon = M / "canon.json"
    if not canon.exists():
        known = {json.loads(l)["id"] for l in open(Path(prev["map"]) / "concepts.jsonl")}
        keys = {json.loads(l)["key"] for l in open(M / "collected" / "concepts.jsonl")}
        asked = set()
        for l in open(M / "collected" / "comments.jsonl"):
            c = json.loads(l)
            if c.get("kind") in ("merge", "split") and str(c.get("target", "")).startswith("concept:"):
                asked.add(c["target"][8:])
        base = json.loads(Path(prev["canon"]).read_text())
        for g in known:
            base["by_key"].setdefault(g, g)
        base["comments"] = []      # last round's council notes were routed already
        (M / "canon_base.json").write_text(json.dumps(base, ensure_ascii=False))
        only = sorted((keys - known) | (asked & keys))
        if only:
            council(M, W, f"r{k}", a, only=only, base=M / "canon_base.json")
        else:
            canon.write_text(json.dumps(base, ensure_ascii=False))
    m0 = merge(M / "collected", M / "map0", canon, prev["meta"], prev["map"])
    # re-synthesise concepts whose evidence moved
    meta = M / "meta.json"
    if not meta.exists():
        shutil.copy2(prev["meta"], meta)
        changed = changed_concepts(Path(prev["map"]), M / "map0")
        (M / "changed.json").write_text(json.dumps(sorted(changed)))
        if changed:
            sw = W / f"r{k}-synth"
            if not sw.exists():
                sh([PY, KG2 / "synth.py", "prep", M / "map0", sw, "--only-changed", M / "changed.json"])
            if any(sw.glob("tasks-*.txt")):
                wave_run(sw, "kg-worker", a.jobs, 3600, a.judge_variant)
                sh([PY, KG2 / "synth.py", "apply", sw, meta])
    m = merge(M / "collected", M / "map", canon, meta, prev["map"])
    export(M, k)
    cps = changes_per_source(rw)
    m["delta"]["changes_per_source"] = round(cps, 2)
    st["rounds"][str(k)] = dict(metrics=m, wave=str(rw), map=str(M / "map"), canon=str(canon), meta=str(meta))
    save(st)
    d = m["delta"]
    ok = (d["concept_jaccard"] >= CONV["concept_jaccard"] and d["relation_jaccard"] >= CONV["relation_jaccard"]
          and d["relation_weight_drift"] <= CONV["relation_weight_drift"] and cps <= CONV["changes_per_source"])
    log(f"round {k}: delta {d} -> {'CONVERGED' if ok else 'not yet'}")
    return ok


def council(M: Path, W: Path, tag: str, a, only=None, base=None):
    """Concept identity, argued: candidates -> two opinions per thread -> debate
    where they disagree -> rulings -> M/canon.json (+ M/council.jsonl)."""
    C = M / "council"
    if not (C / "threads.jsonl").exists():
        cmd = [PY, KG2 / "council.py", "threads", M / "collected", C]
        if only is not None:
            cmd += ["--only", ",".join(only)]
        sh(cmd)
    pw, dw = W / f"{tag}-council-opinions", W / f"{tag}-council-debate"
    if not pw.exists():
        sh([PY, KG2 / "council.py", "propose", C, M / "collected", pw])
    wave_run(pw, "kg-worker", a.jobs, 3600, a.judge_variant)
    if not dw.exists():
        sh([PY, KG2 / "council.py", "debate", pw, dw, C])
    wave_run(dw, "kg-worker", a.jobs, 3600, a.judge_variant)
    if not (M / "canon.json").exists():
        cmd = [PY, KG2 / "council.py", "apply", C, pw, dw, M / "canon.json"]
        if base:
            cmd += ["--base", base]
        sh(cmd)


def export(M: Path, k: int, converged: bool = False, dest: Path | None = None):
    """The round's whole map as the single file the system reads (atlas.json)."""
    dest = dest or M / "atlas.json"
    cmd = [PY, KG2 / "export_atlas.py", M / "map", M / "collected", dest, "--round", k]
    if converged:
        cmd.append("--converged")
    sh(cmd)


def changed_concepts(prev_map: Path, new_map: Path) -> set[str]:
    def sig(c):
        return (c["n_works"], round(c["weight"], 2), tuple(sorted(x["source_id"] for x in c["attestations"])))
    p = {json.loads(l)["id"]: sig(json.loads(l)) for l in open(prev_map / "concepts.jsonl")}
    out = set()
    for l in open(new_map / "concepts.jsonl"):
        c = json.loads(l)
        if (c["n_works"] >= 2 or c["weight"] >= 0.05) and p.get(c["id"]) != sig(c):
            out.add(c["id"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-rounds", type=int, default=6)
    # reading waves (extract, review): long contexts, many tool calls — reasoning off is
    # as accurate in the pilot and several times faster. Judgement waves (canon,
    # synth) are short and keep the default reasoning.
    ap.add_argument("--variant", default="nothink")
    ap.add_argument("--judge-variant", default=None)
    ap.add_argument("--jobs", type=int, default=5)
    ap.add_argument("--timeout", type=int, default=10800)
    a = ap.parse_args()
    st = state()
    log("pipeline start", vars(a))
    if "1" not in st["rounds"]:
        round1(a, st)
        log("round 1 done:", json.dumps(st["rounds"]["1"]["metrics"])[:400])
    for k in range(2, a.max_rounds + 1):
        if str(k) in st["rounds"] and st["rounds"][str(k)].get("converged"):
            break
        if str(k) in st["rounds"]:
            continue
        ok = round_k(k, a, st)
        if ok:
            st["rounds"][str(k)]["converged"] = True
            st["final"] = st["rounds"][str(k)]["map"]
            save(st)
            log("CONVERGED at round", k)
            break
    else:
        st["final"] = st["rounds"][str(max(map(int, st["rounds"])))]["map"]
        save(st)
        log("stopped at max rounds")
    final = Path(st["final"]).parent
    export(final, int(final.name[1:]), converged=any(r.get("converged") for r in st["rounds"].values()),
           dest=KG / "atlas" / "atlas.json")
    log("final map:", st.get("final"), "-> one file:", KG / "atlas" / "atlas.json")


if __name__ == "__main__":
    main()

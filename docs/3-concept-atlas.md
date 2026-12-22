# 3. How the concept atlas was made, and how to rebuild it

The finished atlas is in the dataset (`scripts/fetch_data.py atlas`). This page explains how it
was built, and how to build one yourself.

## In short

A Python driver, `tools/kg2/pipeline.py`, runs a swarm of language-model agents over the corpus in
rounds. In round 1 each agent reads one whole source and writes down its concepts, relations and
claims, with quotations. In rounds 2–6 every source is read again against the merged map and
against what the other readers said. After each round a *council* of agents argues out which names
mean the same concept. Programs, not agents, check every quotation, merge the results and
measure what changed.

| | |
|---|---|
| Model | DeepSeek V4.1 Flash (`deepseek/deepseek-v4.1-flash-1017-free` on Token Router), 1M-token context |
| Agent harness | [OpenCode](https://opencode.ai) v2, one process per task |
| Parallel workers | up to 72: 12 API keys × 6 workers (round 1 reading: × 5) |
| Input | 197 sources, about 26.9 million tokens, each given to its agent in full |
| Rounds | 6, from 12 to 15 December 2026, about 50 hours |
| Reasoning | off for reading and review, the model's default for council and synthesis |
| Temperature | 0.3 |

## One round

```
 1 read      one agent per source           extract.md (round 1), review.md (rounds 2–6)
      │      reads the whole text, writes ./out/*.jsonl, runs check.py until it passes
 2 collect   collect.py                     re-checks everything; every quotation is found in its
      │                                     page or dropped
 3 council   council.py                     which names are one concept?
      │        threads   candidates from meaning, wording, word family and readers' comments
      │        opinions  two agents per thread, independently     council_propose.md
      │        debate    a third agent rules where they differ    council_debate.md
 4 merge     merge.py                       one weighted map; weights count works, not files
 5 synthesis synth.py                       definition, senses, debate, domain     synth.md
      │                                     for each core concept that changed
 6 export    export_atlas.py                maps/rN/atlas.json, and the change since the last round
```

**What an agent gets.** Each task has a folder of its own with `INSTRUCTIONS.md` (the prompt),
its inputs (for a reader, `source.txt`), and `check.py`. The agent may read and search that
folder, write in `./out/`, and run one command: `python3 check.py .`. Everything else is denied in
its [definition](../prompts/agents/). It repeats until the checker prints `RESULT: PASS`.
A task that still fails is resumed once.

**What the checker enforces.** Every quotation must occur, word for word, in the page it cites.
Every page must be covered. Each source owes a minimum of detail that grows with its length:
6·√(tokens/1000) concepts, between 12 and 150, and 1.5 times as many relations.

**How the agents talk.** A reader can leave comments on any concept or relation. The next round
sends each comment to every source that has the same item, and its reader must answer. Council
agents can search all 197 books and must quote them.

## What came out

| round | concepts | in 2+ works | relations | in 2+ works | claims | concepts kept¹ | relations kept¹ | changes per source |
|---|---|---|---|---|---|---|---|---|
| 1 | 4,830 | 1,544 | 16,814 | 836 | 8,806 | | | |
| 2 | 5,554 | 1,768 | 24,316 | 1,965 | 10,899 | 0.757 | 0.231² | 93.2 |
| 3 | 5,417 | 1,761 | 25,119 | 2,060 | 11,302 | 0.863 | 0.658 | 60.7 |
| 4 | 5,357 | 1,741 | 25,991 | 2,278 | 11,418 | 0.921 | 0.820 | 46.0 |
| 5 | 5,334 | 1,743 | 26,970 | 2,476 | 11,568 | 0.911 | 0.820 | 42.2 |
| **6** | **5,343** | **1,770** | **28,140** | **2,683** | **11,675** | 0.911 | 0.828 | 38.8 |

¹ Jaccard overlap of the core map with the previous round's. ² Measured by an earlier definition of
"core"; under the later one it is 0.386.

The driver stops early if concepts reach 0.97, relations 0.93, weight drift falls to 0.02 and
changes to 3 per source. **That did not happen: the run stopped at its limit of six rounds**, and
round 6 is the published atlas. All six rounds and every council ruling are in the dataset under
`atlas/rounds/` and `atlas/council/`.

## Rebuild it

You need the OCR and texts (`scripts/fetch_data.py ocr texts model`), [OpenCode](https://opencode.ai) v2 on your `PATH`, and one or more
keys for an OpenAI-compatible endpoint that serves a model with a long context: the largest single
input is about 580,000 tokens.

> On 22 December 2026 Token Router no longer offered the exact model release above. Set
> `KG_MODEL` to a release your provider has. The result will differ in any case: two
> readings of one book by the same model do not pick the same concepts.

```bash
export BMORAL_KG2=$PWD/../my-atlas                            # a new working folder, several GB
export KG_BASE_URL=https://api.tokenrouter.com/v1             # your endpoint
export KG_MODEL=deepseek/deepseek-v4.1-flash-1017-free        # your model id
export KG_API_KEYS=key1,key2                                  # one or more
.venv/bin/python tools/kg2/setup_opencode.py                  # writes the agents' own configuration
export KG_KEYS=2                                              # the number of keys

.venv/bin/python tools/kg2/make_reading_texts.py              # 197 texts with page markers
.venv/bin/python tools/kg2/work_groups.py                     # which files are the same work
```

Try one short source first:

```bash
.venv/bin/python tools/kg2/prepare_wave.py $BMORAL_KG2/waves/try --only POPE_1733_0_An-Essay-on-Man-Epistle-II
KG_VARIANT=nothink bash tools/kg2/launch_wave.sh $BMORAL_KG2/waves/try 1
cat $BMORAL_KG2/waves/try/work/*/out/concepts.jsonl
```

Then the whole run. It is resumable: start it again after a crash and it continues.

```bash
nohup setsid .venv/bin/python tools/kg2/pipeline.py --max-rounds 6 --jobs 6 >> $BMORAL_KG2/pipeline.log 2>&1 &
tools/kg2/progress.sh                                         # one line on the current wave
```

Show the result in the app:

```bash
cd "concept_maps/graph-ui" && ../../.venv/bin/python prepare_atlas.py
```

| setting | default | |
|---|---|---|
| `BMORAL_KG2` | `<checkout>-kg2` | the working folder |
| `KG_KEYS` | 12 | how many keys were configured |
| `KG_MODEL`, `KG_BASE_URL`, `KG_API_KEYS` | as above | |
| `KG_PORT` | 4799 | port of the agents' own OpenCode server |
| `--jobs` | 5 | workers per key |
| `--variant` | `nothink` | reasoning for reading waves; `--judge-variant` for the council and synthesis |

The variant `nothink` sends `thinking: {type: disabled}`. If your model does not take that setting,
edit it in `setup_opencode.py`.

## The engine, file by file

| `tools/kg2/` | |
|---|---|
| `pipeline.py` | the driver: all rounds, resumable |
| `setup_opencode.py`, `swarm_server.sh` | the agents' own OpenCode configuration and server |
| `launch_wave.sh`, `swarm.sh`, `swarm-worker.sh` | run one wave: keys → workers → one agent process per task |
| `make_reading_texts.py`, `work_groups.py` | the texts agents read; which files are the same work |
| `prepare_wave.py`, `prepare_review.py` | lay out the task folders of a reading or a review wave |
| `check_extract.py`, `check_council.py`, `check_synth.py` | the checkers, copied into task folders as `check.py` |
| `collect.py`, `merge.py` | verified records; the weighted map and its change since the last round |
| `council.py`, `synth.py` | the council; the synthesis |
| `export_atlas.py`, `ATLAS_FORMAT.md` | the single-file atlas and its format |
| `canon.py`, `check_canon.py` | an earlier one-pass alternative to the council, not used in the final run |

[plans/kg2-STATE.md](../plans/kg2-STATE.md) is the log kept during the run, with its problems and fixes.

# Prompts

Every prompt the project's agents were given.

| folder | what | used by |
|---|---|---|
| [`kg2/`](kg2/) | the **templates** for the agents that built the concept atlas | read by `tools/kg2/` at run time |
| [`agents/`](agents/) | the two **agent definitions** (system prompt, permissions, temperature) | OpenCode; installed by `tools/kg2/setup_opencode.py` |
| [`tasks/`](tasks/) | the **messages sent**, one task per line, one file per wave | a record; written by `scripts/export_prompts.py tasks` |
| [`chat/`](chat/) | the prompts of the Ask and Debate agents in the app | a copy; the source is `tools/atlas_chat_server.py` |

An agent received three things: its definition, one message from `tasks/`, and the files
named in that message, first of all its `INSTRUCTIONS.md`, which is a template with the blanks filled in.

## The templates

| file | stage | agent | reasoning | filled in |
|---|---|---|---|---|
| `kg2/extract.md` | round 1: read a source, record concepts, relations, claims | `kg-extractor` | off | `{TARGETS}`: the minimum detail for this source, from its length |
| `kg2/review.md` | rounds 2–6: read it again against the map and the others' comments | `kg-worker` | off | `{ROUND}`, `{LENS}` (the round's focus), `{EXTRACT_SPEC}` (from `extract.md`) |
| `kg2/council_propose.md` | council: first opinions on which names are one concept | `kg-worker` | default | nothing |
| `kg2/council_debate.md` | council: answer both opinions and rule | `kg-worker` | default | nothing |
| `kg2/synth.md` | write the definition, senses and debate of a concept | `kg-worker` | default | nothing |
| `kg2/canon.md` | one-pass merging of names; replaced by the council | | | not used in the final run |

The model was DeepSeek V4.1 Flash, release 1017, at temperature 0.3.
[docs/3-concept-atlas.md](../docs/3-concept-atlas.md) explains the stages.

## The messages

`tasks/r3-review.txt` holds the messages of round 3's review wave, for example. `.retry` files are second
attempts at tasks that had failed their check. `r1-extract.overflow` and `.missing` are tasks moved to other keys
or added late. `x-rerun-r1` is a later test of how far a second reading agrees with the first, not part of the atlas.

`@@dir=…@@` is the folder the agent worked in and each `@@attach=…@@` a file put in its first message; the
runner (`tools/kg2/swarm-worker.sh`) takes both out before sending.

## The filled-in instructions

The [dataset](https://huggingface.co/datasets/ShuvBan/bmoral-corpus) has the same folder, and also
`prompts/rendered.parquet`: for each of the 3,387 tasks, the exact `INSTRUCTIONS.md`, task record and message.
It is the more exact record for round 1, whose template was made stricter while the round was running: some
sources were read under the earlier wording and brought up to the final one in round 2.

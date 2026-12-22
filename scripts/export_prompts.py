#!/usr/bin/env python3
"""Refresh the parts of prompts/ that are copies of something else.

    python scripts/export_prompts.py chat               # prompts/chat/*.txt
    python scripts/export_prompts.py tasks              # prompts/tasks/*.txt
    python scripts/export_prompts.py rendered OUT.parquet

chat      the system prompts of the Ask and Debate agents, out of
          tools/atlas_chat_server.py (that file is the source)
tasks     the message every worker of the atlas build was sent, one per line,
          one file per wave, out of $BMORAL_KG2/waves
rendered  every worker's INSTRUCTIONS.md exactly as it was given, with its
          TASK.json and message, as one Parquet table (goes on Hugging Face)

prompts/kg2 and prompts/agents are not copies: the pipeline reads them.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
KG = Path(os.environ.get("BMORAL_KG2") or REPO.parent / f"{REPO.name}-kg2")
OUT = REPO / "prompts"


def chat():
    src = REPO / "tools" / "atlas_chat_server.py"
    (OUT / "chat").mkdir(parents=True, exist_ok=True)
    for node in ast.parse(src.read_text(encoding="utf-8")).body:
        if not (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)):
            continue
        name = node.targets[0].id
        if not (name.endswith("_PROMPT") or name.startswith("DEBATE_")):
            continue
        try:
            val = ast.literal_eval(node.value)
        except ValueError:
            continue
        for k, v in (val.items() if isinstance(val, dict) else [("", val)]):
            if isinstance(v, str) and len(v) > 80:
                f = OUT / "chat" / (f"{name}_{k}".strip("_").lower() + ".txt")
                f.write_text(v.strip() + "\n", encoding="utf-8")
                print(f.relative_to(REPO), len(v))


def portable(s: str) -> str:
    return s.replace(str(KG), "$BMORAL_KG2")


def waves():
    """(wave, pass, message) for every task sent, in wave order."""
    for w in sorted((KG / "waves").iterdir()):
        for f in sorted(w.rglob("*.txt")):
            rel = f.relative_to(w)
            if len(rel.parts) > 2 or not re.match(r"(tasks|dead)-tokenrouter", f.name):
                continue
            # tasks dealt out from a dead key are already in the live keys' files
            if f.name.startswith("dead-"):
                continue
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    yield w.name, rel.parts[0] if len(rel.parts) == 2 else "main", portable(line)


def tasks():
    (OUT / "tasks").mkdir(parents=True, exist_ok=True)
    by: dict[str, list[str]] = {}
    for wave, pas, line in waves():
        by.setdefault(wave if pas == "main" else f"{wave}.{pas}", []).append(line)
    for name, lines in by.items():
        (OUT / "tasks" / f"{name}.txt").write_text("\n".join(sorted(lines)) + "\n", encoding="utf-8")
        print(f"prompts/tasks/{name}.txt", len(lines))


def rendered(dest: str):
    import pyarrow as pa
    import pyarrow.parquet as pq
    rows = []
    for wave, pas, line in waves():
        wd = Path(line.split("@@dir=", 1)[1].split("@@", 1)[0].replace("$BMORAL_KG2", str(KG)))
        ins, task = wd / "INSTRUCTIONS.md", wd / "TASK.json"
        rows.append(dict(
            wave=wave, attempt=pas, task=wd.name,
            attachments=[Path(a).name for a in re.findall(r"@@attach=([^@]+)@@", line)],
            message=re.sub(r"@@\w+=[^@]+@@ ?", "", line),
            instructions=ins.read_text(encoding="utf-8") if ins.exists() else None,
            task_json=json.dumps(json.loads(task.read_text(encoding="utf-8")), ensure_ascii=False) if task.exists() else None))
    pq.write_table(pa.Table.from_pylist(rows), dest, compression="zstd", compression_level=19)
    print(dest, len(rows), "rows,", sum(r["instructions"] is None for r in rows), "without instructions")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["chat"]:
        chat()
    elif args == ["tasks"]:
        tasks()
    elif len(args) == 2 and args[0] == "rendered":
        rendered(args[1])
    else:
        sys.exit(__doc__)

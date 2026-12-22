#!/usr/bin/env python3
"""Write the swarm's own OpenCode configuration.

    python tools/kg2/setup_opencode.py [--keys k1,k2,...] [--force]

Creates $BMORAL_KG2/xdg-config/opencode/ with
  opencode.json   one provider per API key (tokenrouter-0, tokenrouter-1, ...),
                  each offering the model the atlas was built with and its
                  "nothink" variant (reasoning off, used for the reading waves)
  agent/          kg-extractor.md and kg-worker.md, from prompts/agents/

Keys come from --keys, else $KG_API_KEYS, else ATLAS_API_KEY in .env (comma-
separated). Any OpenAI-compatible endpoint works: $KG_BASE_URL and $KG_MODEL
override the endpoint and the model id. Set KG_KEYS to the number of keys when
you run the pipeline; this script prints the line to use.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from paths import KG, REPO

sys.path.insert(0, str(REPO / "tools"))
import atlas_env  # noqa: E402,F401  loads .env; real environment variables win


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keys", default=os.environ.get("KG_API_KEYS") or os.environ.get("ATLAS_API_KEY", ""))
    ap.add_argument("--force", action="store_true", help="replace an existing opencode.json")
    a = ap.parse_args()
    keys = [k.strip() for k in a.keys.split(",") if k.strip()]
    if not keys:
        sys.exit("no API key: pass --keys, or set KG_API_KEYS, or ATLAS_API_KEY in .env")
    base = os.environ.get("KG_BASE_URL", "https://api.tokenrouter.com/v1")
    model = os.environ.get("KG_MODEL", "deepseek/deepseek-v4.1-flash-1017-free")
    dest = KG / "xdg-config" / "opencode"
    cfg = dest / "opencode.json"
    if cfg.exists() and not a.force:
        sys.exit(f"{cfg} exists; --force replaces it")
    (dest / "agent").mkdir(parents=True, exist_ok=True)
    for f in (REPO / "prompts" / "agents").glob("kg-*.md"):
        shutil.copy2(f, dest / "agent" / f.name)
    conf = {
        "$schema": "https://opencode.ai/config.json",
        "autoupdate": False, "lsp": False, "formatter": False,
        "provider": {f"tokenrouter-{i}": {
            "npm": "@ai-sdk/openai-compatible", "name": f"Key {i}",
            "options": {"baseURL": base, "apiKey": k},
            "models": {model: {"name": model, "limit": {"context": 1048576, "output": 384000},
                               "variants": {"nothink": {"thinking": {"type": "disabled"}}}}},
        } for i, k in enumerate(keys)},
    }
    fd = os.open(cfg, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(conf, f, indent=1)
    print(f"wrote {cfg} ({len(keys)} keys, {model} at {base})")
    print(f"now: export KG_KEYS={len(keys)}")


if __name__ == "__main__":
    main()

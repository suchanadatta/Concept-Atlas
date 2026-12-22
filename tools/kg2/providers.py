"""The Token Router keys a wave may use.

Every provider is configured as tokenrouter-0 .. tokenrouter-<n-1> (n = $KG_KEYS, default 12) in the swarm
server's opencode.json. A key that has expired or been revoked is listed, one
name per line, in <KG>/dead_keys.txt (launch_wave.sh adds a key there itself
when a worker's report says the key has expired) and is left out of every plan.
"""
from __future__ import annotations

import os

from paths import KG  # noqa: E402

DEAD_FILE = KG / "dead_keys.txt"
ALL = [f"tokenrouter-{i}" for i in range(int(os.environ.get("KG_KEYS", "12")))]


def dead() -> set[str]:
    if not DEAD_FILE.exists():
        return set()
    return {l.strip() for l in DEAD_FILE.read_text().splitlines() if l.strip()}


def live() -> list[str]:
    d = dead()
    keys = [p for p in ALL if p not in d]
    if not keys:
        raise SystemExit(f"no live Token Router keys (all listed in {DEAD_FILE})")
    return keys

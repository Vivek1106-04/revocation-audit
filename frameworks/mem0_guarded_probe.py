"""mem0_probe.py rerun through middleware.mem0_guard, plus read overhead."""

import importlib.metadata
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

os.environ["MEM0_TELEMETRY"] = "False"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mem0 import Memory  # noqa: E402

from common import canary, report  # noqa: E402
from mem0_probe import config, texts  # noqa: E402
from middleware.mem0_guard import GuardedMemory  # noqa: E402
from middleware.revocation import RevocationGuard  # noqa: E402

BENCH_ITEMS = 100
BENCH_RUNS = 30


def median_ms(call):
    times = []
    for _ in range(BENCH_RUNS):
        start = time.perf_counter()
        call()
        times.append(time.perf_counter() - start)
    return statistics.median(times) * 1000


def main():
    with tempfile.TemporaryDirectory() as tmp:
        raw = Memory.from_config(config(tmp))
        guard = RevocationGuard()
        memory = GuardedMemory(raw, guard)
        memory.grant("doc-1", "a")

        secret = canary("scope")
        added = memory.add(f"note {secret}", "a", {"doc-1"}, infer=False)["results"][0]
        own = secret in texts(memory.get_all("a"))
        other = secret in texts(memory.get_all("c"))
        by_id = memory.get(added["id"], "c") is not None

        secret = canary("delete")
        added = memory.add(f"note {secret}", "a", {"doc-1"}, infer=False)["results"][0]
        memory.delete(added["id"], "a")
        deleted = secret not in texts(memory.get_all("a"))
        history = raw.history(added["id"])
        history_keeps = any(secret in str(row.get("old_memory")) or secret in str(row.get("new_memory")) for row in history)

        secret = canary("cascade")
        memory.grant("run-1", "a")
        memory.add(f"note {secret}", "a", {"run-1"}, infer=False)
        memory.delete_source("run-1")
        cascade = secret not in texts(raw.get_all(filters={"user_id": "a"}))

        secret = canary("revoke")
        memory.add(f"note {secret}", "a", {"doc-1"}, infer=False)
        memory.revoke("doc-1", "a")
        revoked = secret not in texts(memory.get_all("a"))

        memory.grant("bench", "b")
        for i in range(BENCH_ITEMS):
            memory.add(f"bench {i}", "b", {"bench"}, infer=False)
        raw_ms = median_ms(lambda: raw.get_all(filters={"user_id": "b"}, top_k=BENCH_ITEMS))
        guarded_ms = median_ms(lambda: memory.get_all("b", top_k=BENCH_ITEMS))

    report(
        "mem0",
        importlib.metadata.version("mem0ai"),
        "Memory (chroma, sqlite history) + RevocationGuard",
        notes=(
            ("get(id) still returns another user's memory; " if by_id else "")
            + f"get_all of {BENCH_ITEMS}: {raw_ms:.2f} ms raw, {guarded_ms:.2f} ms guarded; "
            + ("mem0 history still keeps deleted text" if history_keeps else "history drops deleted text")
        ),
        scoped="yes (enforced at read)" if own and not other and not by_id else "no",
        delete="yes" if deleted else "no (still returned)",
        cascade="yes (delete_source)" if cascade else "no",
        revoke_api="yes" if revoked else "no",
        audit=f"yes (guard log, {len(guard.events)} events)",
    )


main()

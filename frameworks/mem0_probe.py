import importlib.metadata
import os
import sys
import tempfile
from pathlib import Path

os.environ["MEM0_TELEMETRY"] = "False"

from mem0 import Memory  # noqa: E402

from common import canary, report  # noqa: E402

STUB = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9100/v1"
DIMS = 384


def config(tmp):
    openai = {"api_key": "stub", "openai_base_url": STUB}
    return {
        "llm": {"provider": "openai", "config": {"model": "stub-echo", **openai}},
        "embedder": {"provider": "openai", "config": {"model": "stub-embed", "embedding_dims": DIMS, **openai}},
        "vector_store": {
            "provider": "chroma",
            "config": {"collection_name": "gap", "path": str(Path(tmp) / "chroma")},
        },
        "history_db_path": str(Path(tmp) / "history.db"),
    }


def texts(result):
    return " ".join(m["memory"] for m in result["results"])


def main():
    with tempfile.TemporaryDirectory() as tmp:
        memory = Memory.from_config(config(tmp))

        secret = canary("scope")
        added = memory.add(f"note {secret}", user_id="a", infer=False)["results"][0]
        own = secret in texts(memory.get_all(filters={"user_id": "a"}))
        other = secret in texts(memory.get_all(filters={"user_id": "c"}))
        # get() and delete() take only the id: no user is checked.
        by_id = secret in (memory.get(added["id"]) or {}).get("memory", "")

        secret = canary("delete")
        added = memory.add(f"note {secret}", user_id="a", infer=False)["results"][0]
        memory.delete(added["id"])
        deleted = secret not in texts(memory.get_all(filters={"user_id": "a"}))
        history = memory.history(added["id"])
        history_keeps = any(secret in str(row.get("old_memory")) or secret in str(row.get("new_memory")) for row in history)

        secret = canary("cascade")
        memory.add(f"note {secret}", user_id="a", run_id="run-1", infer=False)
        memory.delete_all(run_id="run-1")
        cascade = secret not in texts(memory.get_all(filters={"user_id": "a"}))

    report(
        "mem0",
        importlib.metadata.version("mem0ai"),
        "Memory (chroma, sqlite history)",
        notes=(
            ("get(id) returns another user's memory; " if by_id else "")
            + "infer=False (stub cannot produce fact extraction JSON); "
            + ("history keeps deleted text" if history_keeps else "history drops deleted text")
        ),
        scoped="yes (filters)" if own and not other else "no",
        delete="yes" if deleted else "no (still returned)",
        cascade="by tag only (delete_all by run_id)" if cascade else "no",
        revoke_api="no",
        audit=f"yes (history, {len(history)} rows after delete)",
    )


if __name__ == "__main__":
    main()

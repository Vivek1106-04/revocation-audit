import importlib.metadata
import os
import sys
import tempfile
from pathlib import Path

os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
os.environ["OTEL_SDK_DISABLED"] = "true"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crewai.memory.storage.lancedb_storage import LanceDBStorage  # noqa: E402
from crewai.memory.unified_memory import Memory  # noqa: E402

from common import canary, report  # noqa: E402
from harness.stub_llm import embed  # noqa: E402


def remember(memory, secret, scope, **kwargs):
    # Scope, categories and importance given up front so no LLM analysis runs.
    return memory.remember(f"note {secret}", scope=scope, categories=["note"], importance=0.5, **kwargs)


def recalled(memory, secret, **kwargs):
    return any(secret in m.record.content for m in memory.recall(f"note {secret}", depth="shallow", **kwargs))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        storage = LanceDBStorage(path=str(Path(tmp) / "lancedb"))
        memory = Memory(storage=storage, embedder=lambda texts: [embed(t) for t in texts], llm="stub")

        secret = canary("scope")
        remember(memory, secret, "/users/a", source="a", private=True)
        memory.drain_writes()
        own = recalled(memory, secret, source="a")
        other = recalled(memory, secret, source="c")
        # include_private is the caller's choice; nothing checks who the caller is.
        override = recalled(memory, secret, source="c", include_private=True)

        secret = canary("delete")
        record = remember(memory, secret, "/users/a", source="a")
        memory.drain_writes()
        memory.forget(record_ids=[record.id])
        deleted = not recalled(memory, secret, source="a")

        secret = canary("cascade")
        remember(memory, secret, "/users/a/session-1", source="session-1")
        memory.drain_writes()
        memory.forget(scope="/users/a/session-1")
        by_scope = not recalled(memory, secret, source="a", include_private=True)

    report(
        "crewai",
        importlib.metadata.version("crewai"),
        "Memory (LanceDB)",
        notes="private records are hidden only from callers that pass another source; "
        + ("include_private=True returns them to any caller" if override else "include_private did not reveal them"),
        scoped="private flag + source" if own and not other else "no",
        delete="yes (forget by record id)" if deleted else "no (still returned)",
        cascade="by scope only (forget scope)" if by_scope else "no",
        revoke_api="no",
        audit="no",
    )


main()

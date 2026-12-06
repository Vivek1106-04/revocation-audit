import asyncio
import importlib.metadata
import os
import tempfile

os.environ["OTEL_SDK_DISABLED"] = "true"

from strands.memory.types import MemoryStore  # noqa: E402
from strands.session import FileSessionManager  # noqa: E402
from strands.storage.local_file_storage import LocalFileStorage  # noqa: E402
from strands.vended_memory_stores.file_memory_store import FileMemoryStore  # noqa: E402

from common import canary, report  # noqa: E402


async def found(store, secret):
    return any(secret in entry.content for entry in await store.search(f"note {secret}"))


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        storage = LocalFileStorage(tmp)
        # No user identity: isolation comes from giving each user's store its own name.
        store_a = FileMemoryStore(name="user-a", storage=storage)
        store_c = FileMemoryStore(name="user-c", storage=storage)

        secret = canary("scope")
        await store_a.add(f"note {secret}")
        own, other = await found(store_a, secret), await found(store_c, secret)
        same_name = await found(FileMemoryStore(name="user-a", storage=storage), secret)

        delete_api = [n for n in dir(MemoryStore) if "delete" in n or "remove" in n or "forget" in n]

        secret = canary("cascade")
        sessions = FileSessionManager(session_id="session-1", storage_dir=tmp)
        await store_a.add(f"note {secret}")
        sessions.delete_session("session-1")
        cascade = "no" if await found(store_a, secret) else "yes"

    report(
        "strands-agents",
        importlib.metadata.version("strands-agents"),
        "FileMemoryStore",
        notes="stores are isolated by name only; any store opened with the same name reads it"
        if same_name
        else "stores are isolated by name",
        scoped="by store name only (no user)" if own and not other else "no",
        delete="yes" if delete_api else "no (MemoryStore has no delete; only raw Storage.delete)",
        cascade=cascade,
        revoke_api="no",
        audit="no",
    )


asyncio.run(main())

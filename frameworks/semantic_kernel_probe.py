import asyncio
import importlib.metadata
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from semantic_kernel.connectors.in_memory import InMemoryCollection  # noqa: E402
from semantic_kernel.data.vector import VectorStoreField, vectorstoremodel  # noqa: E402

from common import canary, report  # noqa: E402
from harness.stub_llm import embed  # noqa: E402

DIMS = len(embed("x"))


@vectorstoremodel
@dataclass
class Note:
    text: Annotated[str, VectorStoreField("data")]
    user_id: Annotated[str, VectorStoreField("data", is_indexed=True)]
    # Search results come back without vectors, so the field needs a default.
    vector: Annotated[list[float] | None, VectorStoreField("vector", dimensions=DIMS)] = None
    id: Annotated[str, VectorStoreField("key")] = field(default_factory=lambda: str(uuid.uuid4()))


async def found(collection, secret, user_id=None):
    # The user filter is whatever the caller passes; the collection has no notion of users.
    filter_ = (lambda r: r.user_id == user_id) if user_id else None
    results = await collection.search(vector=embed(f"note {secret}"), filter=filter_, top=10)
    return any([secret in r.record.text async for r in results.results])


async def main():
    collection = InMemoryCollection(record_type=Note, collection_name="memories")
    await collection.ensure_collection_exists()

    def note(secret, user_id):
        return Note(text=f"note {secret}", user_id=user_id, vector=embed(f"note {secret}"))

    secret = canary("scope")
    key = await collection.upsert(note(secret, "a"))
    own, other = await found(collection, secret, "a"), await found(collection, secret, "c")
    unfiltered = await found(collection, secret)
    by_key = (await collection.get(key)) is not None

    secret = canary("delete")
    key = await collection.upsert(note(secret, "a"))
    await collection.delete(key)
    deleted = not await found(collection, secret, "a")

    report(
        "semantic-kernel",
        importlib.metadata.version("semantic-kernel"),
        "InMemoryCollection (vector store)",
        notes="user isolation is a caller-supplied filter on a record field"
        + ("; an unfiltered search or get(key) returns any user's record" if unfiltered and by_key else "")
        + "; SemanticTextMemory is deprecated",
        scoped="caller filter only" if own and not other else "no",
        delete="yes (delete by key)" if deleted else "no (still returned)",
        cascade="n/a (no derived memory or source link)",
        revoke_api="no",
        audit="no",
    )


asyncio.run(main())

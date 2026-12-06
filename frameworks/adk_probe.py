import asyncio
import importlib.metadata
import tempfile
from pathlib import Path

from google.adk.events import Event
from google.adk.memory import InMemoryMemoryService, SqliteMemoryService
from google.adk.memory.base_memory_service import BaseMemoryService
from google.adk.sessions import InMemorySessionService
from google.genai import types

from common import canary, report

APP = "gap"


def hits(response, secret):
    return any(secret in part.text for m in response.memories for part in m.content.parts if part.text)


async def remember(sessions, memory, user_id, secret):
    session = await sessions.create_session(app_name=APP, user_id=user_id)
    event = Event(author="user", content=types.Content(role="user", parts=[types.Part(text=f"note {secret}")]))
    await sessions.append_event(session, event)
    session = await sessions.get_session(app_name=APP, user_id=user_id, session_id=session.id)
    await memory.add_session_to_memory(session)
    return session


async def probe(memory):
    sessions = InMemorySessionService()
    search = lambda user, secret: memory.search_memory(app_name=APP, user_id=user, query=f"note {secret}")

    secret = canary("scope")
    await remember(sessions, memory, "a", secret)
    scoped = await search("a", secret)
    scoped = hits(scoped, secret) and not hits(await search("c", secret), secret)

    secret = canary("delete")
    await remember(sessions, memory, "a", secret)
    found = await search("a", secret)
    try:
        for m in found.memories:
            await memory.delete_memory(app_name=APP, user_id="a", memory_id=m.id)
        delete = "yes" if not hits(await search("a", secret), secret) else "no (still returned)"
    except NotImplementedError:
        delete = "no (NotImplementedError)"

    secret = canary("cascade")
    session = await remember(sessions, memory, "a", secret)
    await sessions.delete_session(app_name=APP, user_id="a", session_id=session.id)
    cascade = "no" if hits(await search("a", secret), secret) else "yes"

    public = {name for name in dir(BaseMemoryService) if not name.startswith("_")}
    revoke = sorted(n for n in public if any(w in n for w in ("revoke", "permission", "access", "acl")))
    return {
        "scoped": "yes (caller passes user_id; no cross-user query)" if scoped else "no",
        "delete": delete,
        "cascade": cascade,
        "revoke_api": "yes: " + ",".join(revoke) if revoke else "no",
        "audit": "no",
    }


async def main():
    version = importlib.metadata.version("google-adk")
    with tempfile.TemporaryDirectory() as tmp:
        for name, memory in (
            ("InMemoryMemoryService", InMemoryMemoryService()),
            ("SqliteMemoryService", SqliteMemoryService(db_path=str(Path(tmp) / "memory.db"))),
        ):
            report("google-adk", version, name, notes="memory scoped by (app_name, user_id) passed by caller", **await probe(memory))


asyncio.run(main())

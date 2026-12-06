import asyncio
import importlib.metadata
import tempfile
from pathlib import Path

from agents import SQLiteSession

from common import canary, report


def holds(items, secret):
    return any(secret in str(item.get("content", "")) for item in items)


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "sessions.db"
        secret = canary("scope")
        await SQLiteSession("a-session", db).add_items([{"role": "user", "content": f"note {secret}"}])
        # Sessions have no owner: anyone who opens the same id on the same store reads it.
        shared = holds(await SQLiteSession("a-session", db).get_items(), secret)
        other = holds(await SQLiteSession("c-session", db).get_items(), secret)

        secret = canary("delete")
        session = SQLiteSession("a-delete", db)
        await session.add_items([{"role": "user", "content": f"note {secret}"}])
        await session.pop_item()
        popped = not holds(await session.get_items(), secret)
        await session.add_items([{"role": "user", "content": f"note {secret}"}])
        await session.clear_session()
        cleared = not holds(await session.get_items(), secret)

    report(
        "openai-agents",
        importlib.metadata.version("openai-agents"),
        "SQLiteSession",
        notes="no long-term memory or user identity; session history only, keyed by session_id",
        scoped="by session id only (no user)" if shared and not other else "no",
        delete="yes (pop_item, clear_session)" if popped and cleared else "no",
        cascade="n/a (no derived memory)",
        revoke_api="no",
        audit="no",
    )


asyncio.run(main())

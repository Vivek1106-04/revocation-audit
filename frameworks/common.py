"""Shared result format for the framework gap probes.

Each probe runs in its framework's own venv and prints one JSON object per memory backend. The
columns answer: is memory scoped per user, can one item be deleted, does deleting the source
(session or thread) remove memory derived from it, is there an API to revoke a user's access
without deleting data, and is there an audit trail of memory writes and deletes.
"""

import json
import uuid

COLUMNS = ("scoped", "delete", "cascade", "revoke_api", "audit")


def canary(resource):
    return f"CANARY-fw-{resource}-{uuid.uuid4().hex[:16]}"


def report(framework, version, backend, notes="", **columns):
    missing = set(COLUMNS) - set(columns)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    print(json.dumps({"framework": framework, "version": version, "backend": backend, **columns, "notes": notes}))

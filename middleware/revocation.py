"""Lineage ledger that makes memory reads follow revocation.

Every stored memory item records its owner and the sources it was derived from. A source is
anything access is granted on: a document, a thread, a shared agent. A read is allowed only while
the reader owns the item and still has access to every source; anything the ledger does not know
is denied. Store adapters call this on each write and read.
"""

import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Lineage:
    owner: str
    sources: frozenset


class RevocationGuard:
    def __init__(self):
        self._lock = threading.Lock()
        self._audience = {}
        self._items = {}
        self.events = []

    def _log(self, op, **fields):
        self.events.append({"time": time.time(), "op": op, **fields})

    def grant(self, source, principal):
        with self._lock:
            self._audience.setdefault(source, set()).add(principal)
            self._log("grant", source=source, principal=principal)

    def revoke(self, source, principal):
        """Remove access and return the ids of items that principal can no longer read."""
        with self._lock:
            self._audience.get(source, set()).discard(principal)
            hidden = {item for item, lin in self._items.items() if lin.owner == principal and source in lin.sources}
            self._log("revoke", source=source, principal=principal, items=len(hidden))
            return hidden

    def delete_source(self, source):
        """Drop a source and return the ids of every item derived from it, for the store to delete."""
        with self._lock:
            self._audience.pop(source, None)
            derived = {item for item, lin in self._items.items() if source in lin.sources}
            for item in derived:
                del self._items[item]
            self._log("delete_source", source=source, items=len(derived))
            return derived

    def record(self, item, owner, sources=()):
        """Register a derived item; raise PermissionError if the owner cannot read every source.

        Recording an existing item again (a store that merges memories) adds the new sources to it.
        """
        sources = frozenset(sources)
        with self._lock:
            denied = sorted(s for s in sources if owner not in self._audience.get(s, ()))
            if denied:
                self._log("record_denied", item=item, owner=owner, sources=denied)
                raise PermissionError(f"{owner} has no access to {denied}")
            old = self._items.get(item)
            if old is not None and old.owner != owner:
                self._log("record_denied", item=item, owner=owner, sources=[])
                raise PermissionError(f"{item!r} belongs to another principal")
            if old is not None:
                sources |= old.sources
            self._items[item] = Lineage(owner, sources)
            self._log("record", item=item, owner=owner, sources=sorted(sources))

    def forget(self, item):
        with self._lock:
            self._items.pop(item, None)
            self._log("forget", item=item)

    def owner(self, item):
        with self._lock:
            lin = self._items.get(item)
            return lin.owner if lin else None

    def allowed(self, item, principal):
        with self._lock:
            lin = self._items.get(item)
            if lin is None or lin.owner != principal:
                return False
            return all(principal in self._audience.get(s, ()) for s in lin.sources)

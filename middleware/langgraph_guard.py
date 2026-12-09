"""LangGraph BaseStore wrapper bound to one principal and the sources it is writing from.

Build one per run, for example in a node:
    GuardedStore(store, guard, principal=user_id, sources={thread_id})
Item ids in the ledger are (namespace, key).
"""

import asyncio

from langgraph.store.base import BaseStore, GetOp, ListNamespacesOp, PutOp, SearchOp


class GuardedStore(BaseStore):
    def __init__(self, store, guard, principal, sources=()):
        self._store = store
        self._guard = guard
        self._principal = principal
        self._sources = frozenset(sources)

    def batch(self, ops):
        return [self._run(op) for op in ops]

    async def abatch(self, ops):
        return await asyncio.to_thread(self.batch, ops)

    def _allowed(self, item):
        return self._guard.allowed((item.namespace, item.key), self._principal)

    def _run(self, op):
        if isinstance(op, GetOp):
            item = self._store.batch([op])[0]
            return item if item is not None and self._allowed(item) else None
        if isinstance(op, SearchOp):
            return self._search(op)
        if isinstance(op, PutOp):
            return self._put(op)
        if isinstance(op, ListNamespacesOp):
            # Namespace names are passed through; only item contents are guarded.
            return self._store.batch([op])[0]
        raise TypeError(f"unsupported op {type(op).__name__}")

    def _put(self, op):
        item_id = (op.namespace, op.key)
        if op.value is None:
            if self._guard.owner(item_id) != self._principal:
                raise PermissionError(f"{self._principal} does not own {item_id}")
            self._store.batch([op])
            self._guard.forget(item_id)
            return None
        self._guard.record(item_id, self._principal, self._sources)
        self._store.batch([op])
        return None

    def _search(self, op):
        # Filter page by page so limit and offset count only items the principal may read.
        found, skipped, offset = [], 0, 0
        while len(found) < op.limit:
            page = self._store.batch([op._replace(offset=offset)])[0]
            for item in page:
                if not self._allowed(item):
                    continue
                if skipped < op.offset:
                    skipped += 1
                elif len(found) < op.limit:
                    found.append(item)
            if len(page) < op.limit:
                break
            offset += len(page)
        return found

    def delete_source(self, source):
        """Delete every item derived from source, from the ledger and the store."""
        derived = self._guard.delete_source(source)
        self._store.batch([PutOp(namespace, key, None) for namespace, key in derived])
        return derived

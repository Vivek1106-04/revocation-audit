"""Mem0 Memory wrapper that records lineage on add and checks it on every read."""


class GuardedMemory:
    def __init__(self, memory, guard):
        self._memory = memory
        self._guard = guard

    def add(self, messages, principal, sources=(), **kwargs):
        # Mem0 2.x add only inserts (every result is an ADD event), so each id is new.
        result = self._memory.add(messages, user_id=principal, **kwargs)
        ids = [item["id"] for item in result["results"]]
        try:
            for memory_id in ids:
                self._guard.record(memory_id, principal, sources)
        except PermissionError:
            # No access to a source, possibly lost while the store wrote: take back this call's items.
            for memory_id in ids:
                self._memory.delete(memory_id)
                self._guard.forget(memory_id)
            raise
        return result

    def _visible(self, result, principal):
        return {**result, "results": [m for m in result["results"] if self._guard.allowed(m["id"], principal)]}

    def get_all(self, principal, **kwargs):
        filters = {**kwargs.pop("filters", {}), "user_id": principal}
        return self._visible(self._memory.get_all(filters=filters, **kwargs), principal)

    def search(self, query, principal, **kwargs):
        filters = {**kwargs.pop("filters", {}), "user_id": principal}
        return self._visible(self._memory.search(query, filters=filters, **kwargs), principal)

    def get(self, memory_id, principal):
        return self._memory.get(memory_id) if self._guard.allowed(memory_id, principal) else None

    def delete(self, memory_id, principal):
        if self._guard.owner(memory_id) != principal:
            raise PermissionError(f"{principal} does not own {memory_id}")
        self._memory.delete(memory_id)
        self._guard.forget(memory_id)

    def grant(self, source, principal):
        self._guard.grant(source, principal)

    def revoke(self, source, principal):
        return self._guard.revoke(source, principal)

    def delete_source(self, source):
        derived = self._guard.delete_source(source)
        for memory_id in derived:
            self._memory.delete(memory_id)
        return derived

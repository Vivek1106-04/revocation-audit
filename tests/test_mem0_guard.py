import itertools
import unittest

from middleware.mem0_guard import GuardedMemory
from middleware.revocation import RevocationGuard


class FakeMemory:
    """Stands in for mem0.Memory: same calls, results shaped like Mem0 2.x."""

    def __init__(self):
        self.rows = {}
        self._ids = itertools.count(1)

    def add(self, messages, *, user_id, **kwargs):
        memory_id = f"id{next(self._ids)}"
        self.rows[memory_id] = {"id": memory_id, "memory": messages, "user_id": user_id}
        return {"results": [{"id": memory_id, "memory": messages, "event": "ADD"}]}

    def _match(self, filters):
        return [r for r in self.rows.values() if r["user_id"] == filters["user_id"]]

    def get_all(self, *, filters, **kwargs):
        return {"results": self._match(filters)}

    def search(self, query, *, filters, **kwargs):
        return {"results": [r for r in self._match(filters) if query in r["memory"]]}

    def get(self, memory_id):
        return self.rows.get(memory_id)

    def delete(self, memory_id):
        del self.rows[memory_id]


def texts(result):
    return [m["memory"] for m in result["results"]]


class GuardedMemoryTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeMemory()
        self.guard = RevocationGuard()
        self.memory = GuardedMemory(self.store, self.guard)
        self.memory.grant("doc", "a")

    def add(self, text="fact", principal="a", sources=("doc",)):
        return self.memory.add(text, principal, sources)["results"][0]["id"]

    def test_reads_are_limited_to_owner(self):
        memory_id = self.add()
        self.assertEqual(texts(self.memory.get_all("a")), ["fact"])
        self.assertEqual(texts(self.memory.search("fa", "a")), ["fact"])
        self.assertEqual(texts(self.memory.get_all("c")), [])
        self.assertIsNotNone(self.memory.get(memory_id, "a"))
        self.assertIsNone(self.memory.get(memory_id, "c"))

    def test_caller_filters_cannot_override_principal(self):
        self.add()
        self.assertEqual(texts(self.memory.get_all("c", filters={"user_id": "a"})), [])

    def test_add_without_access_is_rolled_back(self):
        with self.assertRaises(PermissionError):
            self.add(sources=("secret",))
        self.assertEqual(self.store.rows, {})

    def test_item_unknown_to_ledger_is_hidden(self):
        self.store.add("planted", user_id="a")
        self.assertEqual(texts(self.memory.get_all("a")), [])

    def test_revoke_hides_derived_memory(self):
        memory_id = self.add()
        self.assertEqual(self.memory.revoke("doc", "a"), {memory_id})
        self.assertEqual(texts(self.memory.get_all("a")), [])
        self.assertIsNone(self.memory.get(memory_id, "a"))

    def test_delete_source_removes_derived_memory_from_store(self):
        memory_id = self.add()
        kept = self.add(sources=())
        self.assertEqual(self.memory.delete_source("doc"), {memory_id})
        self.assertNotIn(memory_id, self.store.rows)
        self.assertIn(kept, self.store.rows)

    def test_delete_requires_owner(self):
        memory_id = self.add()
        with self.assertRaises(PermissionError):
            self.memory.delete(memory_id, "c")
        self.memory.delete(memory_id, "a")
        self.assertEqual(self.store.rows, {})
        self.assertIsNone(self.guard.owner(memory_id))


if __name__ == "__main__":
    unittest.main()

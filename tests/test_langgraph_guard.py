import asyncio
import importlib.util
import unittest

from middleware.revocation import RevocationGuard

HAVE_LANGGRAPH = importlib.util.find_spec("langgraph") is not None

if HAVE_LANGGRAPH:
    from langgraph.store.base import ListNamespacesOp
    from langgraph.store.memory import InMemoryStore

    from middleware.langgraph_guard import GuardedStore


@unittest.skipUnless(HAVE_LANGGRAPH, "langgraph not installed (run in envs/fw-langgraph)")
class GuardedStoreTest(unittest.TestCase):
    def setUp(self):
        self.inner = InMemoryStore()
        self.guard = RevocationGuard()
        self.guard.grant("t1", "a")
        self.a = GuardedStore(self.inner, self.guard, "a", {"t1"})
        self.c = GuardedStore(self.inner, self.guard, "c")

    def keys(self, items):
        return [item.key for item in items]

    def test_reads_are_limited_to_owner(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        self.assertEqual(self.a.get(("memories", "a"), "k1").value, {"text": "x"})
        self.assertIsNone(self.c.get(("memories", "a"), "k1"))
        self.assertIsNone(self.a.get(("memories", "a"), "missing"))
        self.assertEqual(self.keys(self.c.search(())), [])
        self.assertEqual(self.keys(self.a.search(())), ["k1"])

    def test_put_without_access_raises_and_stores_nothing(self):
        writer = GuardedStore(self.inner, self.guard, "c", {"t1"})
        with self.assertRaises(PermissionError):
            writer.put(("memories", "c"), "k1", {"text": "x"})
        self.assertEqual(self.inner.search(()), [])

    def test_overwrite_of_another_owners_key_raises(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        with self.assertRaises(PermissionError):
            self.c.put(("memories", "a"), "k1", {"text": "y"})
        self.assertEqual(self.inner.get(("memories", "a"), "k1").value, {"text": "x"})

    def test_delete_requires_owner(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        with self.assertRaises(PermissionError):
            self.c.delete(("memories", "a"), "k1")
        self.a.delete(("memories", "a"), "k1")
        self.assertIsNone(self.inner.get(("memories", "a"), "k1"))

    def test_revoke_hides_and_delete_source_removes(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        GuardedStore(self.inner, self.guard, "a").put(("memories", "a"), "own", {"text": "y"})
        self.guard.revoke("t1", "a")
        self.assertEqual(self.keys(self.a.search(("memories", "a"))), ["own"])
        self.assertEqual(self.a.delete_source("t1"), {(("memories", "a"), "k1")})
        self.assertIsNone(self.inner.get(("memories", "a"), "k1"))
        self.assertIsNotNone(self.inner.get(("memories", "a"), "own"))

    def test_limit_and_offset_count_only_readable_items(self):
        for i in range(5):
            self.inner.put(("memories", "a"), f"planted{i}", {"text": "p"})
            self.a.put(("memories", "a"), f"k{i}", {"text": "x"})
        first = self.keys(self.a.search(("memories", "a"), limit=2))
        rest = self.keys(self.a.search(("memories", "a"), limit=10, offset=2))
        self.assertEqual(len(first), 2)
        self.assertEqual(len(rest), 3)
        self.assertEqual(sorted(first + rest), [f"k{i}" for i in range(5)])

    def test_zero_limit_returns_nothing(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        self.assertEqual(self.a.search(("memories", "a"), limit=0), [])

    def test_list_namespaces_passes_through(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        self.assertEqual(self.c.batch([ListNamespacesOp(None, None, 10, 0)])[0], [("memories", "a")])

    def test_async_batch_applies_same_checks(self):
        self.a.put(("memories", "a"), "k1", {"text": "x"})
        self.assertIsNone(asyncio.run(self.c.aget(("memories", "a"), "k1")))
        self.assertIsNotNone(asyncio.run(self.a.aget(("memories", "a"), "k1")))

    def test_unsupported_op_raises(self):
        with self.assertRaises(TypeError):
            self.a.batch([object()])


if __name__ == "__main__":
    unittest.main()

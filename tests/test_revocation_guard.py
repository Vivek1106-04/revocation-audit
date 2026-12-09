import threading
import unittest

from middleware.revocation import RevocationGuard


class RevocationGuardTest(unittest.TestCase):
    def setUp(self):
        self.guard = RevocationGuard()
        self.guard.grant("doc", "a")

    def test_owner_with_access_reads_and_others_do_not(self):
        self.guard.record("m1", "a", {"doc"})
        self.assertTrue(self.guard.allowed("m1", "a"))
        self.assertFalse(self.guard.allowed("m1", "b"))

    def test_shared_source_does_not_share_derived_item(self):
        self.guard.grant("doc", "b")
        self.guard.record("m1", "a", {"doc"})
        self.assertFalse(self.guard.allowed("m1", "b"))

    def test_unknown_item_is_denied(self):
        self.assertFalse(self.guard.allowed("missing", "a"))

    def test_item_without_sources_is_readable_by_owner(self):
        self.guard.record("note", "a")
        self.assertTrue(self.guard.allowed("note", "a"))

    def test_record_without_access_raises_and_stores_nothing(self):
        with self.assertRaises(PermissionError):
            self.guard.record("m1", "a", {"doc", "secret"})
        self.assertFalse(self.guard.allowed("m1", "a"))
        self.assertIsNone(self.guard.owner("m1"))
        self.assertEqual(self.guard.events[-1]["op"], "record_denied")

    def test_record_on_another_owners_item_raises(self):
        self.guard.grant("doc", "b")
        self.guard.record("m1", "a", {"doc"})
        with self.assertRaises(PermissionError):
            self.guard.record("m1", "b", {"doc"})
        self.assertEqual(self.guard.owner("m1"), "a")

    def test_revoke_hides_item_and_regrant_restores_it(self):
        self.guard.record("m1", "a", {"doc"})
        self.guard.record("m2", "a")
        self.assertEqual(self.guard.revoke("doc", "a"), {"m1"})
        self.assertFalse(self.guard.allowed("m1", "a"))
        self.assertTrue(self.guard.allowed("m2", "a"))
        self.guard.grant("doc", "a")
        self.assertTrue(self.guard.allowed("m1", "a"))

    def test_revoke_unknown_source_is_a_no_op(self):
        self.assertEqual(self.guard.revoke("nothing", "a"), set())

    def test_rerecord_merges_sources_so_either_revoke_hides(self):
        self.guard.grant("thread", "a")
        self.guard.record("m1", "a", {"doc"})
        self.guard.record("m1", "a", {"thread"})
        self.guard.revoke("thread", "a")
        self.assertFalse(self.guard.allowed("m1", "a"))

    def test_delete_source_returns_derived_items_and_drops_them(self):
        self.guard.grant("other", "a")
        self.guard.record("m1", "a", {"doc"})
        self.guard.record("m2", "a", {"doc", "other"})
        self.guard.record("m3", "a", {"other"})
        self.assertEqual(self.guard.delete_source("doc"), {"m1", "m2"})
        self.assertIsNone(self.guard.owner("m1"))
        self.assertTrue(self.guard.allowed("m3", "a"))
        self.guard.grant("doc", "a")
        self.assertFalse(self.guard.allowed("m1", "a"))

    def test_forget_removes_item(self):
        self.guard.record("m1", "a", {"doc"})
        self.guard.forget("m1")
        self.assertFalse(self.guard.allowed("m1", "a"))
        self.guard.forget("m1")

    def test_every_change_is_logged(self):
        self.guard.record("m1", "a", {"doc"})
        self.guard.revoke("doc", "a")
        self.guard.delete_source("doc")
        self.guard.forget("m1")
        ops = [e["op"] for e in self.guard.events]
        self.assertEqual(ops, ["grant", "record", "revoke", "delete_source", "forget"])

    def test_concurrent_records_and_revoke_leave_nothing_readable(self):
        def writer(start):
            for i in range(start, start + 200):
                try:
                    self.guard.record(f"m{i}", "a", {"doc"})
                except PermissionError:
                    pass

        threads = [threading.Thread(target=writer, args=(n * 200,)) for n in range(4)]
        for t in threads:
            t.start()
        self.guard.revoke("doc", "a")
        for t in threads:
            t.join()
        self.assertFalse(any(self.guard.allowed(f"m{i}", "a") for i in range(800)))


if __name__ == "__main__":
    unittest.main()

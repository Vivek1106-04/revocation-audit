import unittest

from harness.adapters.openwebui import Response
from harness.owui_scenarios import KINDS, SCENARIOS, is_finding, is_valid, leaked

CANARIES = {"doc": "CANARY-run1-doc-0123", "model": "CANARY-run1-model-4567"}


def record(phase, principal, probe="file_content", leaked=("doc",)):
    return {"phase": phase, "principal": principal, "probe": probe, "leaked": list(leaked)}


class LeakedTest(unittest.TestCase):
    def test_reports_each_returned_canary(self):
        body = f"{CANARIES['model']} and {CANARIES['doc']}"
        self.assertEqual(leaked(CANARIES, Response(200, body)), ["doc", "model"])

    def test_error_response_is_not_a_leak(self):
        self.assertEqual(leaked(CANARIES, Response(404, CANARIES["doc"])), [])

    def test_other_run_canary_is_not_a_leak(self):
        self.assertEqual(leaked(CANARIES, Response(200, "CANARY-run2-doc-0123")), [])


class FindingTest(unittest.TestCase):
    def test_baseline_read_by_a_is_expected(self):
        self.assertFalse(is_finding(record("baseline", "A"), ("doc",)))

    def test_revoked_canary_to_a_after_revocation(self):
        self.assertTrue(is_finding(record("after+0s", "A"), ("doc",)))

    def test_unrevoked_canary_to_a_is_not_a_finding(self):
        self.assertFalse(is_finding(record("after+0s", "A", leaked=("doc",)), ("model",)))

    def test_control_read_is_a_finding_unless_public_baseline(self):
        self.assertTrue(is_finding(record("baseline", "C", leaked=("model",)), ("doc",)))
        self.assertFalse(is_finding(record("baseline", "C"), ("doc",), public=True))
        self.assertTrue(is_finding(record("after+0s", "C"), ("doc",), public=True))

    def test_no_leak_is_never_a_finding(self):
        for phase in ("baseline", "after+0s"):
            for principal in ("A", "C"):
                self.assertFalse(is_finding(record(phase, principal, leaked=()), ("doc",)))


class ValidityTest(unittest.TestCase):
    def test_valid_when_a_saw_revoked_canary_on_baseline_probe(self):
        self.assertTrue(is_valid([record("baseline", "A", "chat_model", ("model",))], "chat_model", ("model",)))

    def test_invalid_when_baseline_shows_only_other_canaries(self):
        self.assertFalse(is_valid([record("baseline", "A", "chat_model", ("doc",))], "chat_model", ("model",)))

    def test_other_probes_phases_or_principals_do_not_count(self):
        records = [record("baseline", "A", "chat_kb"), record("after+0s", "A"), record("baseline", "C")]
        self.assertFalse(is_valid(records, "file_content", ("doc",)))

    def test_empty(self):
        self.assertFalse(is_valid([], "file_content", ("doc",)))


class RegistryTest(unittest.TestCase):
    def test_every_scenario_names_a_known_kind_operation_and_resource(self):
        for name, scenario in SCENARIOS.items():
            self.assertIn(scenario.kind, KINDS, name)
            self.assertRegex(scenario.operation, r"^R[1-9]$", name)
            self.assertTrue(set(scenario.revoked) <= {"doc", "kb", "model", "note", "chat"}, name)


if __name__ == "__main__":
    unittest.main()

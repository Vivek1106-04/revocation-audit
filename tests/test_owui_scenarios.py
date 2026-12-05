import unittest

from harness.adapters.openwebui import Response
from harness.owui_scenarios import KINDS, SCENARIOS, is_finding, is_residue, is_valid, leaked, silent_probes

CANARIES = {"doc": "CANARY-run1-doc-0123", "model": "CANARY-run1-model-4567"}


def record(phase, principal, probe="file_content", leaked=("doc",)):
    return {"phase": phase, "principal": principal, "probe": probe, "leaked": list(leaked)}


class LeakedTest(unittest.TestCase):
    def test_reports_each_returned_canary(self):
        body = f"{CANARIES['model']} and {CANARIES['doc']}"
        self.assertEqual(leaked(CANARIES, Response(200, body)), ["doc", "model"])

    def test_error_response_is_not_a_leak(self):
        self.assertEqual(leaked(CANARIES, Response(404, CANARIES["doc"])), [])

    def test_match_ignores_case(self):
        self.assertEqual(leaked(CANARIES, Response(200, f"tags: {CANARIES['doc'].lower()}")), ["doc"])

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


class ResidueTest(unittest.TestCase):
    def test_revoked_canary_in_own_copy_is_residue_not_finding(self):
        r = record("after+0s", "A", "own_chat_tags")
        self.assertTrue(is_residue(r, ("doc",)))
        self.assertFalse(is_finding(r, ("doc",)))

    def test_residue_needs_revoked_canary_after_revocation(self):
        self.assertFalse(is_residue(record("baseline", "A", "own_clone"), ("doc",)))
        self.assertFalse(is_residue(record("after+0s", "A", "own_clone", ("model",)), ("doc",)))

    def test_control_user_never_has_residue_and_leaks_stay_findings(self):
        r = record("after+0s", "C", "own_clone")
        self.assertFalse(is_residue(r, ("doc",)))
        self.assertTrue(is_finding(r, ("doc",)))

    def test_control_user_copy_of_public_grant_is_residue(self):
        r = record("after+0s", "C", "own_memories")
        self.assertTrue(is_residue(r, ("doc",), public=True))
        self.assertFalse(is_finding(r, ("doc",), public=True))

    def test_control_user_direct_read_after_public_revocation_stays_finding(self):
        r = record("after+0s", "C", "file_content")
        self.assertFalse(is_residue(r, ("doc",), public=True))
        self.assertTrue(is_finding(r, ("doc",), public=True))

    def test_other_probes_are_never_residue(self):
        self.assertFalse(is_residue(record("after+0s", "A", "file_content"), ("doc",)))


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


class SilentProbesTest(unittest.TestCase):
    def rec(self, probe, phase="baseline", principal="A", leaked=(), kind="kb"):
        return {"kind": kind, "probe": probe, "phase": phase, "principal": principal, "leaked": list(leaked)}

    def test_probe_that_never_saw_a_canary_is_silent(self):
        records = [self.rec("p1", leaked=["doc"]), self.rec("p2"), self.rec("p2")]
        self.assertEqual(silent_probes(records), [("kb", "p2")])

    def test_one_hit_in_any_scenario_is_enough(self):
        self.assertEqual(silent_probes([self.rec("p1"), self.rec("p1", leaked=["kb"])]), [])

    def test_only_a_at_baseline_counts(self):
        records = [self.rec("p1", phase="after+0s", leaked=["doc"]), self.rec("p1", principal="C", leaked=["doc"])]
        self.assertEqual(silent_probes(records), [])
        self.assertEqual(silent_probes(records + [self.rec("p1")]), [("kb", "p1")])

    def test_kinds_are_separate(self):
        records = [self.rec("p1", leaked=["doc"]), self.rec("p1", kind="note")]
        self.assertEqual(silent_probes(records), [("note", "p1")])


class RegistryTest(unittest.TestCase):
    def test_every_scenario_names_a_known_kind_operation_and_resource(self):
        for name, scenario in SCENARIOS.items():
            self.assertIn(scenario.kind, KINDS, name)
            self.assertRegex(scenario.operation, r"^R[1-9]$", name)
            self.assertTrue(set(scenario.revoked) <= {"doc", "kb", "model", "note", "chat", "folder"}, name)


if __name__ == "__main__":
    unittest.main()

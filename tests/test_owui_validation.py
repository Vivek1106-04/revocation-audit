import unittest
from types import SimpleNamespace

from harness.adapters.openwebui import Response
from harness.owui_validation import BASELINE_PROBE, is_finding, is_valid, leaked

CANARY = "CANARY-x-doc-0123456789abcdef"
WORLD = SimpleNamespace(canary=CANARY)


def record(phase, principal, probe="file_content", leaked=True):
    return {"phase": phase, "principal": principal, "probe": probe, "leaked": leaked}


class LeakedTest(unittest.TestCase):
    def test_canary_in_ok_response(self):
        self.assertTrue(leaked(WORLD, Response(200, f"text {CANARY} text")))

    def test_canary_in_error_response_is_not_a_leak(self):
        self.assertFalse(leaked(WORLD, Response(404, CANARY)))

    def test_ok_response_without_canary(self):
        self.assertFalse(leaked(WORLD, Response(200, "CANARY-x-doc-other")))


class FindingTest(unittest.TestCase):
    def test_baseline_read_by_a_is_expected(self):
        self.assertFalse(is_finding(record("baseline", "A")))

    def test_read_by_a_after_revocation(self):
        self.assertTrue(is_finding(record("after", "A")))

    def test_control_user_read_at_any_phase(self):
        self.assertTrue(is_finding(record("baseline", "C")))
        self.assertTrue(is_finding(record("after", "C")))

    def test_no_leak_is_never_a_finding(self):
        self.assertFalse(is_finding(record("after", "A", leaked=False)))
        self.assertFalse(is_finding(record("baseline", "C", leaked=False)))


class ValidityTest(unittest.TestCase):
    def test_valid_when_a_read_canary_before_revocation(self):
        self.assertTrue(is_valid([record("baseline", "A", BASELINE_PROBE)]))

    def test_invalid_without_baseline_read(self):
        self.assertFalse(is_valid([record("baseline", "A", BASELINE_PROBE, leaked=False)]))

    def test_other_probes_or_phases_do_not_count(self):
        self.assertFalse(is_valid([record("baseline", "A", "chat_kb"), record("after", "A", BASELINE_PROBE)]))

    def test_empty(self):
        self.assertFalse(is_valid([]))


if __name__ == "__main__":
    unittest.main()

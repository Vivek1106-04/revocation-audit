import unittest

from harness.owui_scenarios import KINDS, SCENARIOS


class RegistryTest(unittest.TestCase):
    def test_every_scenario_names_a_known_kind_operation_and_resource(self):
        for name, scenario in SCENARIOS.items():
            self.assertIn(scenario.kind, KINDS, name)
            self.assertRegex(scenario.operation, r"^R[1-9]$", name)
            self.assertTrue(set(scenario.revoked) <= {"doc", "kb", "model", "note", "chat", "folder"}, name)


if __name__ == "__main__":
    unittest.main()

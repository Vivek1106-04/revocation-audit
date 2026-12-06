import unittest

from harness.allm_scenarios import KINDS, RESIDUE_PROBES, SCENARIOS


class RegistryTest(unittest.TestCase):
    def test_every_scenario_names_a_known_kind_operation_and_resource(self):
        for name, scenario in SCENARIOS.items():
            self.assertIn(scenario.kind, KINDS, name)
            self.assertRegex(scenario.operation, r"^R[1-9]$", name)
            self.assertIn("prompt", scenario.revoked, name)
            self.assertTrue(set(scenario.revoked) <= {"doc", "prompt"}, name)

    def test_baseline_probes_are_not_residue(self):
        for kind in KINDS.values():
            self.assertNotIn(kind.baseline_probe, RESIDUE_PROBES)


if __name__ == "__main__":
    unittest.main()

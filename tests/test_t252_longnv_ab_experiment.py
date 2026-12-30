import unittest

from experiments.t252_longnv_ab_experiment import run_experiment


class T252ExperimentTests(unittest.TestCase):
    def test_fixed_seed_is_reproducible(self):
        first = run_experiment(20261230, 300, 0.62, 0.08, 0.05)
        second = run_experiment(20261230, 300, 0.62, 0.08, 0.05)
        first_payload = {k: v for k, v in first.items() if k != "rows"}
        second_payload = {k: v for k, v in second.items() if k != "rows"}
        self.assertEqual(first_payload, second_payload)
        self.assertEqual(first["rows"], second["rows"])

    def test_two_arms_have_exact_sample_count(self):
        result = run_experiment(20261230, 300, 0.62, 0.08, 0.05)
        self.assertEqual(len(result["rows"]), 600)
        self.assertEqual(
            sum(row["arm"] == "A_baseline" for row in result["rows"]), 300
        )
        self.assertEqual(
            sum(row["arm"] == "B_checklist" for row in result["rows"]), 300
        )

    def test_verdict_matches_required_gate(self):
        result = run_experiment(20261230, 300, 0.62, 0.08, 0.05)
        gate_passed = (
            result["difference_percentage_points"] > 5.0
            and result["p_value"] < 0.05
        )
        self.assertEqual(result["verdict"] == "PASS", gate_passed)

    def test_invalid_arm_size_is_rejected(self):
        with self.assertRaises(ValueError):
            run_experiment(20261230, 19, 0.62, 0.08, 0.05)


if __name__ == "__main__":
    unittest.main()

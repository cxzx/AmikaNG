import csv
import tempfile
import unittest
from pathlib import Path

from scripts.kaggle_voicegender_baseline import (
    paired_bootstrap,
    read_pairs,
    stratified_ids,
)


class KaggleVoicegenderBaselineTests(unittest.TestCase):
    def test_stratified_split_is_complete_disjoint_and_deterministic(self):
        rows = [
            {"id": f"id-{index}", "label": "female" if index < 20 else "male"}
            for index in range(40)
        ]
        first = stratified_ids(rows, "id", "label", 340)
        second = stratified_ids(rows, "id", "label", 340)
        self.assertEqual(first, second)
        self.assertEqual(set(first), {row["id"] for row in rows})

        counts = {
            name: sum(value == name for value in first.values())
            for name in ("train", "validation", "frozen-test")
        }
        self.assertEqual(
            counts,
            {"train": 28, "validation": 6, "frozen-test": 6},
        )

    def test_duplicate_ids_are_rejected(self):
        rows = [
            {"id": "same", "label": "female"},
            {"id": "same", "label": "male"},
        ]
        with self.assertRaises(ValueError):
            stratified_ids(rows, "id", "label", 340)

    def test_paired_bootstrap_is_reproducible(self):
        pairs = [("female", "female"), ("male", "female")]
        first = paired_bootstrap(pairs, 1000, 340)
        second = paired_bootstrap(pairs, 1000, 340)
        self.assertEqual(first, second)
        self.assertEqual(first["n"], 2)
        self.assertEqual(first["metric"], "accuracy")
        self.assertEqual(first["point_estimate"], 0.5)

    def test_read_pairs_requires_truth_and_prediction_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pairs.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["truth", "prediction"])
                writer.writeheader()
                writer.writerow({"truth": "female", "prediction": "male"})
            self.assertEqual(read_pairs(path), [("female", "male")])


if __name__ == "__main__":
    unittest.main()

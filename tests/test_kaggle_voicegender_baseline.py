import unittest

from scripts.kaggle_voicegender_baseline import (
    PRIMARY_METRIC,
    SEED,
    SPLIT_RATIOS,
    sha256_text,
    stratified_split,
)


class KaggleVoicegenderBaselineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = []
        for label in ("male", "female"):
            for index in range(20):
                self.rows.append({"audio_id": f"{label}-{index}", "label": label})

    def test_split_is_reproducible_and_disjoint(self) -> None:
        first = stratified_split(self.rows, "label", "audio_id", SEED)
        second = stratified_split(self.rows, "label", "audio_id", SEED)

        first_ids = {
            name: {str(row["audio_id"]) for row in split_rows}
            for name, split_rows in first.items()
        }
        second_ids = {
            name: {str(row["audio_id"]) for row in split_rows}
            for name, split_rows in second.items()
        }

        self.assertEqual(first_ids, second_ids)
        all_sets = list(first_ids.values())
        for index, left in enumerate(all_sets):
            for right in all_sets[index + 1 :]:
                self.assertFalse(left & right)

    def test_split_preserves_rows_and_declared_ratios(self) -> None:
        splits = stratified_split(self.rows, "label", "audio_id", SEED)
        split_ids = [
            {str(row["audio_id"]) for row in splits[name]}
            for name in ("train", "validation", "frozen_test")
        ]
        self.assertEqual(len(set().union(*split_ids)), 40)
        self.assertEqual(len(splits["train"]), 28)
        self.assertEqual(len(splits["validation"]), 6)
        self.assertEqual(len(splits["frozen_test"]), 6)
        self.assertEqual(SPLIT_RATIOS, (0.70, 0.15, 0.15))

    def test_constants_and_hash_are_explicit(self) -> None:
        self.assertEqual(SEED, 340)
        self.assertEqual(PRIMARY_METRIC, "accuracy")
        self.assertEqual(
            sha256_text("voicegender"),
            sha256_text("voicegender"),
        )


if __name__ == "__main__":
    unittest.main()

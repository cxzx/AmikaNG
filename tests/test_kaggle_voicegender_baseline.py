import unittest

from scripts.kaggle_voicegender_baseline import sha256_text, stratified_split


class KaggleVoicegenderBaselineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = []
        for label in ("male", "female"):
            for index in range(20):
                self.rows.append({
                    "audio_id": f"{label}-{index}",
                    "label": label,
                })

    def test_stratified_split_is_deterministic_and_disjoint(self) -> None:
        first = stratified_split(self.rows, "label", "audio_id", 340)
        second = stratified_split(self.rows, "label", "audio_id", 340)

        first_ids = {
            name: {row["audio_id"] for row in split_rows}
            for name, split_rows in first.items()
        }
        second_ids = {
            name: {row["audio_id"] for row in split_rows}
            for name, split_rows in second.items()
        }
        self.assertEqual(first_ids, second_ids)

        for left_name in first:
            for right_name in first:
                if left_name != right_name:
                    self.assertTrue(
                        first_ids[left_name].isdisjoint(first_ids[right_name])
                    )

        self.assertEqual(
            sorted(len(rows) for rows in first.values()),
            [6, 6, 28],
        )

    def test_rejects_duplicate_ids_and_sparse_labels(self) -> None:
        duplicate = list(self.rows)
        duplicate[1]["audio_id"] = duplicate[0]["audio_id"]
        with self.assertRaisesRegex(ValueError, "duplicate stable ID"):
            stratified_split(duplicate, "label", "audio_id", 340)

        sparse = [
            {"audio_id": f"m-{index}", "label": "male"}
            for index in range(6)
        ]
        with self.assertRaisesRegex(ValueError, "at least 7"):
            stratified_split(sparse, "label", "audio_id", 340)

    def test_sha256_is_stable(self) -> None:
        text = "Classify the named audio clip\n"
        self.assertEqual(sha256_text(text), sha256_text(text))


if __name__ == "__main__":
    unittest.main()

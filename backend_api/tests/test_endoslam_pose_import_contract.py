import unittest

from tools.import_endoslam_pose_sample import to_research_record


class EndoSlamPoseImportContractTests(unittest.TestCase):
    def test_pose_only_record_keeps_research_boundaries(self) -> None:
        record = to_research_record([[1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3]], 7)
        self.assertEqual(record["clinical_scope"], "research_only_not_for_patient_claims")
        self.assertIn("pixel_depth", record["not_included"])
        self.assertEqual(record["poses"][0]["source_row"], 7)
        self.assertEqual(record["poses"][0]["translation_source_units"], [1, 2, 3])


if __name__ == "__main__":
    unittest.main()

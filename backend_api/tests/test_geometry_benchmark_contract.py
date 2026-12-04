import unittest

from backend_api.geometry_benchmark import GeometryBenchmarkError, evaluate_geometry_package


class GeometryBenchmarkContractTests(unittest.TestCase):
    def test_missing_truth_fails_closed(self) -> None:
        result = evaluate_geometry_package({"provenance": {"independent_from_candidate": True, "truth_modality": "calibrated_phantom", "truth_reference": "phantom-scan"}, "cases": [{"case_id": "missing", "truth_reference_id": "phantom-001", "prediction": {}, "ground_truth": {}}]})
        self.assertEqual(result.status, "insufficient_ground_truth")
        self.assertEqual(result.valid_case_count, 0)

    def test_complete_truth_produces_research_evidence(self) -> None:
        case = {
            "case_id": "phantom-001",
            "truth_reference_id": "scanner-phantom-001",
            "prediction": {
                "depth_mm": [10.0, 12.0],
                "trajectory_mm": [[0, 0, 0], [1, 0, 0]],
                "surface_points_mm": [[0, 0, 0], [1, 1, 1]],
                "lesion_centers_mm": [[2, 2, 2]],
                "reconstruction_valid": True,
            },
            "ground_truth": {
                "depth_mm": [11.0, 11.0],
                "trajectory_mm": [[0, 0, 0], [1, 0, 0]],
                "surface_points_mm": [[0, 0, 0], [1, 1, 1]],
                "lesion_centers_mm": [[2, 2, 2]],
                "reconstruction_expected": True,
            },
        }
        result = evaluate_geometry_package({"provenance": {"independent_from_candidate": True, "truth_modality": "calibrated_phantom", "truth_reference": "scanner-phantom-v1"}, "cases": [case]})
        self.assertEqual(result.status, "research_evidence_ready")
        self.assertEqual(result.metrics["depth_error_mm"], 1.0)
        self.assertEqual(result.metrics["valid_reconstruction_rate"], 1.0)

    def test_missing_cases_is_rejected(self) -> None:
        with self.assertRaises(GeometryBenchmarkError):
            evaluate_geometry_package({"provenance": {"independent_from_candidate": True, "truth_modality": "calibrated_phantom", "truth_reference": "scanner-phantom-v1"}})

    def test_candidate_generated_truth_is_rejected(self) -> None:
        with self.assertRaises(GeometryBenchmarkError):
            evaluate_geometry_package({"provenance": {"independent_from_candidate": False, "truth_modality": "validated_simulator", "truth_reference": "candidate-output"}, "cases": []})


if __name__ == "__main__":
    unittest.main()

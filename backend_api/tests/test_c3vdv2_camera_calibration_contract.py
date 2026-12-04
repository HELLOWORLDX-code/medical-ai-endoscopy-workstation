import hashlib
import tempfile
import unittest
from pathlib import Path

from backend_api.c3vdv2_camera_calibration import C3VDv2CalibrationError, inspect_camera_intrinsics, register_camera_intrinsics


class C3VDv2CameraCalibrationContractTests(unittest.TestCase):
    def _write_intrinsics(self, path: Path, *, omit: str | None = None) -> str:
        values = {
            "width": "1350",
            "height": "1080",
            "cx": "675",
            "cy": "540",
            "a0": "0.1",
            "a1": "0",
            "a2": "0",
            "a3": "0",
            "a4": "0",
            "c": "1",
            "d": "0",
            "e": "0",
        }
        if omit:
            values.pop(omit)
        path.write_text("\n".join(f"{key} = {value}" for key, value in values.items()), encoding="utf-8")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_complete_calibration_registers_official_formula_parameters_for_research(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "camera_intrinsics.txt"
            digest = self._write_intrinsics(source)
            record = inspect_camera_intrinsics(source, expected_sha256=digest).public_dict()
            self.assertEqual(record["camera_model"], "spherical_omnidirectional")
            self.assertEqual(record["projection_state"], "parameters_registered_official_formula_available_research_validation_required")
            output = Path(temporary) / "camera_manifest.json"
            register_camera_intrinsics(source, output, expected_sha256=digest)
            self.assertTrue(output.is_file())

    def test_missing_parameter_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "camera_intrinsics.txt"
            self._write_intrinsics(source, omit="a4")
            with self.assertRaises(C3VDv2CalibrationError):
                inspect_camera_intrinsics(source)

    def test_wrong_hash_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "camera_intrinsics.txt"
            self._write_intrinsics(source)
            with self.assertRaises(C3VDv2CalibrationError):
                inspect_camera_intrinsics(source, expected_sha256="0" * 64)

    def test_legacy_ao_alias_is_normalized_to_official_a0(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "camera_intrinsics.txt"
            digest = self._write_intrinsics(source)
            source.write_text(source.read_text(encoding="utf-8").replace("a0 =", "ao ="), encoding="utf-8")
            record = inspect_camera_intrinsics(source).public_dict()
            self.assertIn("a0", record["parameters"])
            self.assertNotIn("ao", record["parameters"])


if __name__ == "__main__":
    unittest.main()

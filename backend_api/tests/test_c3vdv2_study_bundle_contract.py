import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from backend_api.c3vdv2_study_bundle import (
    C3VDv2BundleError,
    inspect_registered_archive,
    load_registered_truth_frame,
    register_study_bundle,
)


class C3VDv2StudyBundleContractTests(unittest.TestCase):
    def _create_bundle(self, path: Path, *, include_depth: bool = True) -> str:
        with ZipFile(path, "w") as archive:
            archive.writestr("rgb/0000.png", b"rgb")
            archive.writestr("rgb/0001.png", b"rgb")
            if include_depth:
                archive.writestr("depth/0000_depth.tiff", b"depth")
                archive.writestr("depth/0001_depth.tiff", b"depth")
            pose = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1\n"
            archive.writestr("pose.txt", pose + pose)
            archive.writestr("coverage_mesh.obj", "v 0 0 0\n")
        return hashlib.md5(path.read_bytes()).hexdigest()

    def _create_decodable_bundle(self, path: Path) -> str:
        rgb = np.zeros((4, 6, 3), dtype=np.uint8)
        rgb[:, :, 2] = 128
        depth = np.full((4, 6), 32768, dtype=np.uint16)
        _, rgb_bytes = cv2.imencode(".png", rgb)
        _, depth_bytes = cv2.imencode(".tiff", depth)
        pose = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1\n"
        with ZipFile(path, "w") as archive:
            archive.writestr("rgb/0000.png", rgb_bytes.tobytes())
            archive.writestr("depth/0000_depth.tiff", depth_bytes.tobytes())
            archive.writestr("pose.txt", pose)
            archive.writestr("coverage_mesh.obj", "v 0 0 0\n")
        return hashlib.md5(path.read_bytes()).hexdigest()

    def test_complete_truth_bundle_is_registered_as_research_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "c1_cecum_t1_v1.zip"
            expected_md5 = self._create_bundle(archive)
            inspection = inspect_registered_archive(archive, expected_md5=expected_md5)
            self.assertEqual(inspection.status, "registered_truth_bundle_pending_pose_validation")
            self.assertEqual(inspection.pose_layout, "unverified_matrix_16")
            self.assertEqual(inspection.depth_frame_count, 2)
            manifest = Path(temporary) / "manifest.json"
            record = register_study_bundle(archive, manifest, expected_md5=expected_md5)
            self.assertEqual(record["clinical_scope"], "research_benchmark_only_not_for_patient_claims")
            self.assertEqual(record["archive_sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertTrue(manifest.is_file())

    def test_incomplete_bundle_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "incomplete.zip"
            expected_md5 = self._create_bundle(archive, include_depth=False)
            with self.assertRaises(C3VDv2BundleError):
                inspect_registered_archive(archive, expected_md5=expected_md5)

    def test_wrong_checksum_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "c1_cecum_t1_v1.zip"
            self._create_bundle(archive)
            with self.assertRaises(C3VDv2BundleError):
                inspect_registered_archive(archive, expected_md5="0" * 32)

    def test_truth_frame_refuses_unverified_pose_values_before_decoding(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "c1_cecum_t1_v1.zip"
            expected_md5 = self._create_decodable_bundle(archive)
            with self.assertRaisesRegex(C3VDv2BundleError, "pose values remain unavailable"):
                load_registered_truth_frame(archive, 0, expected_md5=expected_md5)

    def test_truth_frame_rejects_out_of_range_index(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "c1_cecum_t1_v1.zip"
            expected_md5 = self._create_decodable_bundle(archive)
            with self.assertRaises(C3VDv2BundleError):
                load_registered_truth_frame(archive, 2, expected_md5=expected_md5)


if __name__ == "__main__":
    unittest.main()

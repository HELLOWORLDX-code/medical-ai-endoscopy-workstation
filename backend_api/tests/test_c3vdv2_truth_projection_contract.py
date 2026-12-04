from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from backend_api.c3vdv2_truth_projection import (
    C3VDv2TruthProjectionError,
    generate_omnidirectional_ray_map,
    project_registered_truth_frame,
)


class C3VDv2TruthProjectionContractTests(unittest.TestCase):
    def _write_bundle(self, target: Path) -> str:
        rgb = np.zeros((4, 6, 3), dtype=np.uint8)
        rgb[:, :, 2] = 128
        depth = np.full((4, 6), 32768, dtype=np.uint16)
        depth[0, 0] = 65535
        _, rgb_bytes = cv2.imencode(".png", rgb)
        _, depth_bytes = cv2.imencode(".tiff", depth)
        pose = "1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1\n"
        with ZipFile(target, "w") as archive:
            archive.writestr("rgb/0000.png", rgb_bytes.tobytes())
            archive.writestr("depth/0000_depth.tiff", depth_bytes.tobytes())
            archive.writestr("pose.txt", pose)
            archive.writestr("coverage_mesh.obj", "v 0 0 0\n")
        return hashlib.md5(target.read_bytes()).hexdigest()

    def _write_intrinsics(self, target: Path) -> str:
        target.write_text(
            "\n".join(
                [
                    "width = 6",
                    "height = 4",
                    "cx = 2.5",
                    "cy = 1.5",
                    "a0 = 1",
                    "a1 = 0",
                    "a2 = 0",
                    "a3 = 0",
                    "a4 = 0",
                    "c = 1",
                    "d = 0",
                    "e = 0",
                ]
            ),
            encoding="utf-8",
        )
        return hashlib.sha256(target.read_bytes()).hexdigest()

    def test_reprojection_refuses_even_a_decodable_checksum_verified_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_md5 = self._write_bundle(root / "truth.zip")
            intrinsics_sha256 = self._write_intrinsics(root / "camera_intrinsics.txt")
            with self.assertRaisesRegex(C3VDv2TruthProjectionError, "disabled pending official pose-layout"):
                project_registered_truth_frame(
                    root / "truth.zip",
                    root / "camera_intrinsics.txt",
                    0,
                    expected_archive_md5=archive_md5,
                    expected_intrinsics_sha256=intrinsics_sha256,
                    stride=1,
                )

    def test_nonzero_a1_is_rejected_until_its_formula_is_verified(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_md5 = self._write_bundle(root / "truth.zip")
            self._write_intrinsics(root / "camera_intrinsics.txt")
            intrinsics = root / "camera_intrinsics.txt"
            intrinsics.write_text(intrinsics.read_text(encoding="utf-8").replace("a1 = 0", "a1 = 1"), encoding="utf-8")
            with self.assertRaises(C3VDv2TruthProjectionError):
                generate_omnidirectional_ray_map(
                    {line.split(" = ")[0]: float(line.split(" = ")[1]) for line in intrinsics.read_text(encoding="utf-8").splitlines()},
                    np,
                )

    def test_normal_call_is_fail_closed_until_pose_equivalence_is_verified(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_md5 = self._write_bundle(root / "truth.zip")
            intrinsics_sha256 = self._write_intrinsics(root / "camera_intrinsics.txt")
            with self.assertRaisesRegex(C3VDv2TruthProjectionError, "disabled pending official pose-layout"):
                project_registered_truth_frame(
                    root / "truth.zip",
                    root / "camera_intrinsics.txt",
                    0,
                    expected_archive_md5=archive_md5,
                    expected_intrinsics_sha256=intrinsics_sha256,
                )


if __name__ == "__main__":
    unittest.main()

import hashlib
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from backend_api.c3vdv2_study_bundle import register_study_bundle


class C3VDv2IntegrityContractTests(unittest.TestCase):
    def test_registration_records_publisher_md5_and_local_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / "c3vdv2_registered_video.zip"
            with ZipFile(archive, "w") as bundle:
                bundle.writestr("rgb/0000.png", b"research-rgb")
                bundle.writestr("depth/0000_depth.tiff", b"research-depth")
                bundle.writestr("pose.txt", "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1\n")
                bundle.writestr("coverage_mesh.obj", "v 0 0 0\n")

            expected_md5 = hashlib.md5(archive.read_bytes()).hexdigest()
            record = register_study_bundle(archive, Path(temporary) / "manifest.json", expected_md5=expected_md5)

            self.assertEqual(record["archive_md5"], expected_md5)
            self.assertEqual(record["archive_sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(len(record["archive_sha256"]), 64)
            self.assertEqual(record["clinical_scope"], "research_benchmark_only_not_for_patient_claims")


if __name__ == "__main__":
    unittest.main()

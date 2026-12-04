from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from hashlib import sha256
from shutil import rmtree
from zipfile import ZIP_DEFLATED, ZipFile

from backend_api.endo3r_candidate_preflight import inspect_endo3r_research_package, write_endo3r_preflight


class Endo3rCandidatePreflightTests(unittest.TestCase):
    def _package(self, root: Path) -> Path:
        package = root / "endo3r"
        source = package / "source"
        git = source / ".git" / "refs" / "heads"
        checkpoints = package / "checkpoints"
        git.mkdir(parents=True)
        checkpoints.mkdir(parents=True)
        for name in ("README.md", "requirements.txt", "demo.py", "vis.py"):
            (source / name).write_text("curope\n", encoding="utf-8")
        (source / "LICENSE").write_text("MIT License\n", encoding="utf-8")
        (source / ".git" / "config").write_text("[remote \"origin\"]\nurl = https://github.com/wrld/Endo3R.git\n", encoding="utf-8")
        (source / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git / "main").write_text("a" * 40 + "\n", encoding="utf-8")
        (source / "croco" / "models" / "curope").mkdir(parents=True)
        for name in ("endo3r.pth", "DUSt3R_ViTLarge_BaseDecoder_512_dpt.pth"):
            (checkpoints / name).write_bytes(name.encode("ascii"))
        return package

    def _trusted_release(self, package: Path) -> Path:
        source = package / "source"
        checkpoints = package / "checkpoints"
        record = package / "trusted_release.json"
        record.write_text(json.dumps({
            "schema_version": 1,
            "candidate": "Endo3R",
            "official_repository": "https://github.com/wrld/Endo3R",
            "commit": "a" * 40,
            "license_sha256": sha256((source / "LICENSE").read_bytes()).hexdigest(),
            "checkpoints": {
                name: sha256((checkpoints / name).read_bytes()).hexdigest()
                for name in ("endo3r.pth", "DUSt3R_ViTLarge_BaseDecoder_512_dpt.pth")
            },
        }), encoding="utf-8")
        return record

    def _immutable_archive(self, package: Path, record: Path) -> None:
        source = package / "source"
        archive = package / "Endo3R-a.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            for path in sorted(source.rglob("*")):
                if path.is_file() and ".git" not in path.parts:
                    bundle.write(path, f"Endo3R-a/{path.relative_to(source).as_posix()}")
        payload = json.loads(record.read_text(encoding="utf-8"))
        payload["source_archive"] = {
            "relative_path": archive.name,
            "sha256": sha256(archive.read_bytes()).hexdigest(),
            "url": f"https://codeload.github.com/wrld/Endo3R/zip/{'a' * 40}",
        }
        record.write_text(json.dumps(payload), encoding="utf-8")
        rmtree(source / ".git")

    def test_verified_package_is_research_ready_but_never_patient_mesh_ready(self) -> None:
        with TemporaryDirectory() as temporary:
            empty = Path(temporary) / "endo3r"
            result = inspect_endo3r_research_package(empty, python_version=(3, 11), platform_name="Windows", allowed_package_root=empty)
            self.assertEqual(result["state"], "research_preflight_blocked")
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            result = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=self._trusted_release(package), allowed_package_root=package)
        self.assertEqual(result["state"], "research_preflight_ready")
        self.assertEqual(result["clinical_scope"], "research_preflight_only_no_patient_mesh_or_measurement")
        self.assertIn("不生成患者三维网格", result["notice"])
        self.assertTrue(result["runtime"]["cuda_extension_declared"])

    def test_missing_checkpoint_keeps_candidate_blocked(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            (package / "checkpoints" / "endo3r.pth").unlink()
            result = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=trusted, allowed_package_root=package)
        self.assertEqual(result["state"], "research_preflight_blocked")
        self.assertIn("required_checkpoints_missing", result["blockers"])

    def test_immutable_official_archive_can_verify_an_extracted_source_without_git(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            self._immutable_archive(package, trusted)
            result = inspect_endo3r_research_package(
                package,
                python_version=(3, 11),
                platform_name="Windows",
                trusted_release_path=trusted,
                allowed_package_root=package,
            )
        self.assertEqual(result["state"], "research_preflight_ready")
        self.assertTrue(result["source"]["immutable_archive_verified"])
        self.assertEqual(result["source"]["verification_method"], "immutable_archive_tree")

    def test_tampered_extracted_file_never_passes_immutable_archive_verification(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            self._immutable_archive(package, trusted)
            (package / "source" / "demo.py").write_text("tampered\n", encoding="utf-8")
            result = inspect_endo3r_research_package(
                package,
                python_version=(3, 11),
                platform_name="Windows",
                trusted_release_path=trusted,
                allowed_package_root=package,
            )
        self.assertEqual(result["state"], "research_preflight_blocked")
        self.assertIn("official_source_or_revision_unverified", result["blockers"])

    def test_extra_extracted_file_never_passes_immutable_archive_verification(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            self._immutable_archive(package, trusted)
            (package / "source" / "unreviewed_local_patch.py").write_text("pass\n", encoding="utf-8")
            result = inspect_endo3r_research_package(
                package,
                python_version=(3, 11),
                platform_name="Windows",
                trusted_release_path=trusted,
                allowed_package_root=package,
            )
        self.assertEqual(result["state"], "research_preflight_blocked")
        self.assertIn("official_source_or_revision_unverified", result["blockers"])

    def test_non_official_remote_keeps_candidate_blocked(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            (package / "source" / ".git" / "config").write_text("url = https://example.invalid/clone.git\n", encoding="utf-8")
            result = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=trusted, allowed_package_root=package)
        self.assertEqual(result["state"], "research_preflight_blocked")
        self.assertIn("official_source_or_revision_unverified", result["blockers"])

    def test_output_stays_inside_candidate_folder(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            result = write_endo3r_preflight(package, trusted_release_path=trusted, allowed_package_root=package)
            saved = json.loads((package / "endo3r_preflight.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["state"], result["state"])
            with self.assertRaises(ValueError):
                write_endo3r_preflight(package, Path(temporary) / "outside.json", trusted_release_path=trusted, allowed_package_root=package)

    def test_tampered_checkpoint_or_unknown_commit_never_becomes_ready(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            (package / "checkpoints" / "endo3r.pth").write_bytes(b"tampered")
            changed_weight = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=trusted, allowed_package_root=package)
            (package / "checkpoints" / "endo3r.pth").write_bytes(b"endo3r.pth")
            (package / "source" / ".git" / "refs" / "heads" / "main").write_text("b" * 40 + "\n", encoding="utf-8")
            changed_commit = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=trusted, allowed_package_root=package)
        self.assertEqual(changed_weight["state"], "research_preflight_blocked")
        self.assertIn("required_checkpoints_missing", changed_weight["blockers"])
        self.assertEqual(changed_commit["state"], "research_preflight_blocked")
        self.assertIn("official_source_or_revision_unverified", changed_commit["blockers"])

    def test_tampered_license_or_outside_package_never_becomes_ready(self) -> None:
        with TemporaryDirectory() as temporary:
            package = self._package(Path(temporary))
            trusted = self._trusted_release(package)
            (package / "source" / "LICENSE").write_text("MIT License but altered\n", encoding="utf-8")
            altered_license = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=trusted, allowed_package_root=package)
            outside = inspect_endo3r_research_package(package, python_version=(3, 11), platform_name="Windows", trusted_release_path=trusted, allowed_package_root=Path(temporary) / "another-folder")
        self.assertEqual(altered_license["state"], "research_preflight_blocked")
        self.assertEqual(outside["state"], "research_preflight_blocked")
        self.assertIn("candidate_package_outside_project_isolation_directory", outside["blockers"])


if __name__ == "__main__":
    unittest.main()

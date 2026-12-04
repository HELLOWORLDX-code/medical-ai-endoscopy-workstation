from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend_api.relative_frame_evidence import RelativeFrameEvidenceError, RelativeFrameEvidenceStore


VIDEO_HASH = "a" * 64
SESSION_ID = "video_1234567890abcdef"
PROFILE_HASH = "b" * 64


def manifest() -> dict[str, object]:
    return {
        "source_video_sha256": VIDEO_HASH,
        "preprocessing": {"color_order": "rgb", "undistorted": True, "calibration_state": "matched_validated", "calibration_profile_id": "scope-a", "calibration_profile_sha256": PROFILE_HASH},
        "frames": [{"source_frame_index": index, "source_timestamp_ms": index * 40, "frame_sha256": f"{index:064x}"} for index in range(24)],
    }


class RelativeFrameEvidenceContractTests(unittest.TestCase):
    def issue(self, root: Path) -> tuple[RelativeFrameEvidenceStore, dict[str, object]]:
        store = RelativeFrameEvidenceStore(root)
        evidence = store.issue_from_verified_video(video_session_id=SESSION_ID, source_video_sha256=VIDEO_HASH, reconstruction_quality={"state": "relative_map_candidate"}, calibration={"state": "matched_validated", "profile_id": "scope-a", "profile_sha256": PROFILE_HASH}, frame_manifest=manifest())
        return store, evidence

    def test_signed_video_evidence_round_trips_with_calibration_binding(self) -> None:
        with TemporaryDirectory() as temporary:
            store, evidence = self.issue(Path(temporary))
            resolved = store.resolve(str(evidence["evidence_id"]))
        self.assertEqual(resolved["source_video_sha256"], VIDEO_HASH)
        self.assertEqual(resolved["calibration"]["profile_sha256"], PROFILE_HASH)
        self.assertEqual(len(resolved["frame_manifest"]["frames"]), 24)

    def test_tampered_evidence_document_is_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store, evidence = self.issue(root)
            record = root / "records" / f"{evidence['evidence_id']}.json"
            document = json.loads(record.read_text(encoding="utf-8"))
            document["payload"]["source_video_sha256"] = "c" * 64
            record.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(RelativeFrameEvidenceError) as raised:
                store.resolve(str(evidence["evidence_id"]))
        self.assertEqual(str(raised.exception), "RELATIVE_EVIDENCE_INTEGRITY_FAILED")

    def test_quality_failure_cannot_issue_candidate_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            store = RelativeFrameEvidenceStore(Path(temporary))
            with self.assertRaises(RelativeFrameEvidenceError) as raised:
                store.issue_from_verified_video(video_session_id=SESSION_ID, source_video_sha256=VIDEO_HASH, reconstruction_quality={"state": "not_reconstructable"}, calibration={"state": "matched_validated", "profile_id": "scope-a", "profile_sha256": PROFILE_HASH}, frame_manifest=manifest())
        self.assertEqual(str(raised.exception), "RELATIVE_EVIDENCE_QUALITY_INSUFFICIENT")

    def test_changed_calibration_hash_cannot_issue_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            store = RelativeFrameEvidenceStore(Path(temporary))
            candidate = manifest()
            candidate["preprocessing"]["calibration_profile_sha256"] = "c" * 64  # type: ignore[index]
            with self.assertRaises(RelativeFrameEvidenceError) as raised:
                store.issue_from_verified_video(video_session_id=SESSION_ID, source_video_sha256=VIDEO_HASH, reconstruction_quality={"state": "relative_map_candidate"}, calibration={"state": "matched_validated", "profile_id": "scope-a", "profile_sha256": PROFILE_HASH}, frame_manifest=candidate)
        self.assertEqual(str(raised.exception), "RELATIVE_EVIDENCE_CALIBRATION_MISMATCH")


if __name__ == "__main__":
    unittest.main()

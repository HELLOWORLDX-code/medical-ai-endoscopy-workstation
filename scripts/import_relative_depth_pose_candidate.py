"""Report that external relative depth/pose bundle import is disabled."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.research_relative_depth_pose_import import (  # noqa: E402
    ResearchRelativeDepthPoseImportError,
    import_relative_depth_pose_bundle,
)
from backend_api.relative_frame_evidence import RelativeFrameEvidenceStore  # noqa: E402
from backend_api.relative_model_evidence import RelativeModelEvidenceStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="External relative depth/pose import is disabled until a managed, attested local runtime is available.",
    )
    parser.add_argument("bundle", type=Path, help="Path to the relative depth/pose bundle JSON.")
    parser.add_argument("--evidence-root", type=Path, required=True, help="Local video-service evidence store root.")
    parser.add_argument("--model-evidence-root", type=Path, required=True, help="Local model-administration evidence store root.")
    args = parser.parse_args()
    try:
        result = import_relative_depth_pose_bundle(args.bundle, evidence_store=RelativeFrameEvidenceStore(args.evidence_root), model_evidence_store=RelativeModelEvidenceStore(args.model_evidence_root))
    except ResearchRelativeDepthPoseImportError as exc:
        print(json.dumps({"state": "rejected", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({key: value for key, value in result.items() if key != "outputs"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

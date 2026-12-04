"""Explain why local relative-model self-registration is disabled."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.relative_model_evidence import RelativeModelEvidenceError, RelativeModelEvidenceStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Local self-registration is disabled until independent model attestation is available.")
    parser.add_argument("--manifest", type=Path, required=True, help="Reviewed local candidate manifest path.")
    parser.add_argument("--model-evidence-root", type=Path, required=True, help="Local model-administration evidence store root.")
    args = parser.parse_args()
    try:
        result = RelativeModelEvidenceStore(args.model_evidence_root).issue_from_local_registry(args.manifest)
    except RelativeModelEvidenceError as exc:
        print(json.dumps({"state": "rejected", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

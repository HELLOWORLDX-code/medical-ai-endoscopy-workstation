"""Validate a C3VDv2 official-loader equivalence evidence record.

The command only validates the research audit package. A successful result is
not permission to generate a patient point cloud, mesh, measurement, or report.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.c3vdv2_loader_equivalence_intake import (  # noqa: E402
    C3VDv2LoaderEquivalenceIntakeError,
    validate_loader_equivalence_intake,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate C3VDv2 loader-equivalence evidence without enabling reconstruction.")
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--official-loader-source", type=Path, required=True)
    args = parser.parse_args()
    try:
        record = json.loads(args.record.read_text(encoding="utf-8"))
        result = validate_loader_equivalence_intake(
            record,
            archive=args.archive,
            official_loader_source=args.official_loader_source,
        )
    except (C3VDv2LoaderEquivalenceIntakeError, OSError, ValueError) as exc:
        print(json.dumps({"validated": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"validated": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

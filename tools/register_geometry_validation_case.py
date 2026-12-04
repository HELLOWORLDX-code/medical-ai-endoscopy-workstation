"""Register one de-identified geometry-validation record for local research."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend_api.geometry_validation_registry import GeometryValidationRegistry, GeometryValidationRegistryError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Register de-identified geometry-validation evidence. No patient images or identifiers are copied.")
    parser.add_argument("--input", required=True, type=Path, help="Research-only record JSON without patient identifiers or media paths")
    parser.add_argument("--registry", required=True, type=Path, help="Local research registry JSON")
    args = parser.parse_args()
    try:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        record = GeometryValidationRegistry(args.registry).register(payload)
    except (OSError, ValueError, GeometryValidationRegistryError) as exc:
        print(json.dumps({"registered": False, "message": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"registered": True, "record": record.public_dict()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Windows-friendly entry point for research depth/pose candidate registration.

The packaged embedded Python runtime does not always include the project root
on ``sys.path``. This wrapper makes the audited registration CLI available
without changing interpreter-wide configuration.
"""

from __future__ import annotations

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.depth_candidate_registration import _main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(_main())

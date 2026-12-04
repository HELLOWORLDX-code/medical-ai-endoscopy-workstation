"""C3VD/C3VDv2 reprojection admission gate for offline research only.

The local project has not yet proven C3VDv2 pose layout, transform direction,
frame pairing, and depth reprojection against an immutable official loader.
This module intentionally exposes only isolated ray-map validation. Its public
archive-to-points entry point always refuses metric projection until that
equivalence evidence has been recorded and independently reviewed.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, NoReturn


class C3VDv2TruthProjectionError(ValueError):
    """Raised when research truth cannot safely be reprojected."""


def generate_omnidirectional_ray_map(parameters: dict[str, float], np: Any) -> Any:
    """Validate the isolated C3VD omnidirectional ray-map calculation.

    This helper does not read archives, apply a pose, create world points, or
    enable C3VDv2 truth evaluation. The C3VDv2-specific pose adapter remains
    unavailable until its official-loader equivalence check passes.
    """
    required = ("width", "height", "cx", "cy", "a0", "a1", "a2", "a3", "a4", "c", "d", "e")
    if any(name not in parameters or not math.isfinite(float(parameters[name])) for name in required):
        raise C3VDv2TruthProjectionError("C3VD intrinsics are incomplete or non-finite.")
    width, height = int(parameters["width"]), int(parameters["height"])
    if width < 2 or height < 2 or width != parameters["width"] or height != parameters["height"]:
        raise C3VDv2TruthProjectionError("C3VD intrinsics have invalid pixel dimensions.")
    if abs(float(parameters["a1"])) > 1e-12:
        raise C3VDv2TruthProjectionError("Non-zero a1 requires a separately validated C3VD formula.")
    stretch = np.asarray([[parameters["c"], parameters["d"]], [parameters["e"], 1.0]], dtype=np.float64)
    if abs(float(np.linalg.det(stretch))) <= 1e-12:
        raise C3VDv2TruthProjectionError("C3VD stretch matrix is singular.")
    ix, iy = np.meshgrid(np.arange(width), np.arange(height))
    uvp = np.stack([ix - parameters["cx"], iy - parameters["cy"]], axis=-1)
    unstretched = np.einsum("ij,...j->...i", np.linalg.inv(stretch), uvp)
    rho = np.sqrt(unstretched[..., 0] ** 2 + unstretched[..., 1] ** 2)
    z = parameters["a0"] + parameters["a2"] * rho**2 + parameters["a3"] * rho**3 + parameters["a4"] * rho**4
    rays = np.stack([unstretched[..., 0], unstretched[..., 1], z], axis=-1)
    norms = np.linalg.norm(rays, axis=-1, keepdims=True)
    if np.any(norms <= 1e-12):
        raise C3VDv2TruthProjectionError("C3VD ray map contains zero-length directions.")
    return rays / norms


def project_registered_truth_frame(
    archive_path: Path,
    intrinsics_path: Path,
    frame_index: int,
    *,
    expected_archive_md5: str | None = None,
    expected_intrinsics_sha256: str | None = None,
    stride: int = 8,
) -> NoReturn:
    """Reject unverified metric C3VDv2 reprojection without reading any files.

    Keeping the gate before file I/O makes it impossible for a future caller to
    obtain a plausible-looking point cloud merely by supplying a checksum and a
    16-value matrix. Arguments are retained for API compatibility while the
    official-loader equivalence record is still missing.
    """
    del archive_path, intrinsics_path, frame_index, expected_archive_md5, expected_intrinsics_sha256, stride
    raise C3VDv2TruthProjectionError(
        "C3VDv2 metric reprojection is disabled pending official pose-layout and loader-equivalence validation. "
        "No candidate may use this path as geometry ground truth yet."
    )

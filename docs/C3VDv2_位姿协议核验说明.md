# C3VDv2 Pose Convention Admission Note

Status: blocked from metric reconstruction until the following evidence is local and reviewed.

## Why this gate exists

The public C3VD documentation describes `pose.txt` as a timestamp followed by a
homogeneous pose in column-major form. The old local C3VDv2 importer accepted a
bare 16-number line and treated it as a row-vector camera-to-world matrix.
Those two contracts are not interchangeable. A wrong transpose, timestamp
offset, frame pairing, or hand-eye transform can make a cloud look plausible
while being geometrically wrong.

## Current behavior

1. A ZIP importer records whether its raw pose lines contain 16 values or a
   timestamp plus 16 values.
2. Both layouts are marked `unverified`; raw width is not a coordinate-system
   claim.
3. Candidate depth/pose benchmark calls fail closed. They cannot create a
   `research_evidence_ready` result from this unverified projection path.
4. The public reprojection entry point has no bypass flag. Synthetic unit tests
   may exercise isolated ray-math helpers, but cannot obtain world points from
   an archive through the production entry point.
5. This gate affects research benchmark admission only. It does not change the
   workstation's 2D analysis, OCR map, video quality gate, or relative sparse
   map.

## Evidence required to open the gate

1. One checksum-locked, locally stored C3VDv2 registered-video archive and its
   matching intrinsics/configuration files.
2. The dataset release/version, file list, publisher checksum, local SHA-256,
   pose-row width, timestamp source, and RGB-frame pairing rule recorded in the
   truth registry.
3. A copy or immutable commit hash of the official C3VD/C3VDv2 loader used as
   the comparison reference.
4. A three-frame equivalence test that proves pixel reprojection, camera origin,
   transform direction, matrix storage order, and depth units against that
   official loader.
5. An independent reviewer sign-off of the generated evidence record.

Only after all five items pass may a dedicated adapter be enabled for public
phantom benchmarking. That still does not enable patient meshes, metric lesion
measurements, or clinical claims. Those remain subject to the broader device,
model, and doctor-review gates in `docs/真实三维开放验收清单.md`.

When the local archive and immutable official-loader source are available, run
`tools/validate_c3vdv2_loader_equivalence.py` with the evidence JSON. A
successful command only means the evidence package is complete enough for
manual research review; it is not a runtime-admission switch.

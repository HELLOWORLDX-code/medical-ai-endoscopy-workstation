# Depth/Pose Runtime Adapter Contract

This adapter is the only accepted boundary between a future endoscopy
depth/pose model and the reconstruction research pipeline. It is intentionally
not an inference implementation and it cannot enable a patient mesh.

## Required input evidence

- one 24 to 72 frame continuous window from an original local video;
- exact RGB frame pixels after the matched device calibration has been applied;
- a signed frame manifest containing original frame index, timestamp and RGB
  SHA-256 for each frame;
- a research candidate registered with the exact calibration profile ID;
- the same immutable calibration profile SHA-256 that was used during the
  candidate's geometry validation;
- depth in millimetres, confidence in the range 0 to 1, and one c2w pose per
  frame.

## Pose conventions

The runtime must declare one of the following before results are accepted:

- `c2w_meters_column`: standard column-vector camera-to-world pose in metres.
- `c2w_millimeters_row`: C3VD-compatible row-vector camera-to-world pose in
  millimetres. The adapter transposes it and converts translation to metres.

No implicit transpose, unit guess, RGB/BGR conversion or calibration-profile
substitution is allowed. Any mismatch is rejected before the research result
can be benchmarked. A validated research result still requires independent
device-level and case-level evidence before the separate TSDF code could ever
create a patient-facing mesh.

## Depth plausibility boundary

Each candidate manifest must also register a benchmarked minimum/maximum depth
range, a minimum valid-depth coverage ratio, and a maximum adjacent-frame
median-depth ratio. Pixels outside that range or below confidence 0.65 are
discarded. A frame below the required coverage, or an abrupt scale change,
rejects the entire research bundle. These checks are evidence-quality gates;
they do not infer anatomy or establish patient measurements.

## Patient mesh release boundary

The current public dense-fusion authorization method is deliberately disabled:
caller-supplied status dictionaries cannot issue patient-mesh approval. The
remaining internal primitive is test-only evidence-boundary coverage, not a
route for the desktop application. Before any production mesh release, it must
be replaced with verification of an externally signed device/case receipt,
including immutable model, calibration, source-video and doctor-review
identities.

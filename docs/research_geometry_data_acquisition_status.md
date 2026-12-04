# Geometry Research Data Acquisition Status

This project currently contains no verified depth/pose checkpoint and no
registered geometry-truth bundle. The polyp, multiclass and OCR models are not
valid substitutes.

## Selected research sources

| Role | Source | Allowed use in this project |
| --- | --- | --- |
| Depth/pose candidate baseline | EndoSLAM: https://github.com/CapsuleEndoscope/EndoSLAM | Offline candidate output and independent geometry benchmark only. |
| Calibrated real-video VSLAM validation | EndoMapper: https://arxiv.org/abs/2204.14240 | Relative trajectory/map quality, calibration and failure analysis. |
| Dense geometry truth benchmark | C3VDv2: https://durrlab.github.io/C3VDv2/ | Offline depth, pose and surface-distance evaluation only. |

## C3VDv2 official-source check (2026-07-22)

The current official [C3VDv2 project page](https://durrlab.github.io/C3VDv2/)
and [JHU Dataverse V3 record](https://archive.data.jhu.edu/dataset.xhtml?persistentId=doi%3A10.7281%2FT1%2FJC64MK)
are available. The dataset is intentionally too large to download as one
archive. The official record instructs researchers to select the required
files from the file table.

For a first quantitative benchmark, acquire only a matching official
registered-video archive and its official `camera_intrinsics.txt` record. A
registered archive must contain RGB frames, depth frames, `pose.txt` and
`coverage_mesh.obj`; the importer will reject partial archives. Record the
publisher MD5 before downloading, calculate the local SHA-256 after download,
then register the archive and intrinsics through the existing tools. The
provided C3VDv2 checkerboard sequences use the research colonoscope setup and
are useful for reproducing the public benchmark only; they do not calibrate a
local hospital device.

Current host constraint: both local file-system volumes reported zero free GB
on 2026-07-22. Do not download C3VDv2 archives, Endo3R checkpoints, CUDA
environments or duplicate source archives until a verified data volume is
available. This is a storage constraint, not evidence that a candidate or
patient reconstruction is ready.

### Exact intake order after storage is available

1. Download directly from the official JHU record, never from a third-party
   mirror; preserve the publisher MD5 with the archive.
2. Download the matching official `camera_intrinsics.txt`, hash it with
   SHA-256 and register it with `tools/register_c3vdv2_camera_intrinsics.py`.
3. Register the archive with `tools/register_c3vdv2_study_bundle.py`; do not
   extract untrusted archives into the application runtime. Registration is
   provenance-only and does not admit its pose data for projection.
4. Checkout an immutable official C3VD loader commit, preserve the loader
   source hash, compare at least three matched frames, and validate the record
   with `tools/validate_c3vdv2_loader_equivalence.py`.
5. Add the checksum-verified archive (publisher MD5 plus locally calculated
   SHA-256) and intrinsics to
   `backend_api/geometry_truth_registry.json` using a fixed frame allow-list
   only after independent review of the equivalence record.
6. Run `tools/run_c3vdv2_candidate_benchmark.py` only after a depth-and-pose
   candidate writes the required per-frame output contract.
7. Keep every resulting score under `research_benchmark_only`; public phantom
   results do not enable a patient mesh, measurement, diagnosis or treatment
   decision.

No public research source may be described as Chinese clinical validation or
used to enable a patient mesh. Local de-identified device-matched validation,
independent geometry truth and case-level authorization remain required.

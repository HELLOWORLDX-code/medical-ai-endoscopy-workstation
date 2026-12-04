# Local-Evidence Depth/Pose Candidate Registration

The current project contains no depth/pose checkpoint. Do not register a
polyp detector, a report OCR model, or a model without independently verified
geometry evidence as a depth/pose candidate.

When a reproducible local-evidence candidate is ready, stage its checkpoint and
benchmark report in the same local model folder. Create a separate JSON file:

```json
{
  "depth_unit": "mm",
  "pose_conventions": ["c2w_meters_column"],
  "scope": "research_candidate_only_no_patient_mesh",
  "minimum_depth_mm": 5.0,
  "maximum_depth_mm": 250.0,
  "minimum_valid_depth_ratio": 0.15,
  "max_adjacent_median_depth_ratio": 3.0
}
```

Create two additional review files: a calibration-profile ID to SHA-256 map,
and a model-provenance JSON with the official HTTPS source, explicit code and
weight licenses, reviewed local entry point, Python version, platform and
CPU/CUDA requirement. An unknown license is not admissible.

`calibration-profiles.json` contains only calibration profiles that have been
checked against the intended device and acquisition setting. The ID and hash
must both match the local calibration record exactly:

```json
{
  "COLONOSCOPE-EXAMPLE-PROFILE": "replace_with_exact_64_character_calibration_profile_sha256"
}
```

`model-provenance.json` is a review record, not marketing text. Use the
official source URL and the actual license terms that permit the intended
research use. A repository without a clear weights license must not be
registered:

```json
{
  "source_repository_url": "https://official.example.org/endo-depth-pose",
  "code_license": "MIT",
  "weights_license": "Research evaluation only",
  "runtime_entrypoint": "reviewed_runner:predict_depth_pose",
  "runtime_environment": {
    "python_version": "3.10",
    "platform": "windows",
    "acceleration": "cpu_or_cuda"
  }
}
```

Before registration, run the model on the signed, undistorted RGB frame
manifest for the same calibration profile. Each output bundle must include the
original frame pixels, depth in millimetres, confidence in the range 0 to 1,
and camera-to-world poses using the declared convention. The importer rejects
changed frame pixels, out-of-range depth, weak valid-depth coverage, and abrupt
frame-to-frame depth-scale jumps.

Then register it with the existing command-line module, adding one exact
validated calibration-profile ID per supported device. The registration is
research-only: it does not add a UI mesh button or a patient inference route.

```powershell
python scripts/register_research_depth_candidate.py `
  --candidate-id <model-id> `
  --version <version> `
  --checkpoint <local-checkpoint> `
  --benchmark-report <benchmark-report.json> `
  --output-manifest <model.manifest.json> `
  --device-profile <exact-calibration-profile-id> `
  --validated-calibration-profiles-json <calibration-profiles.json> `
  --model-provenance-json <model-provenance.json> `
  --minimum-cases <validated-case-count> `
  --thresholds-json <thresholds.json> `
  --runtime-output-contract-json <runtime-output-contract.json>
```

The candidate remains unavailable for patient mesh generation. A local report,
checkpoint hash and internal consistency checks are not independent evidence.
Opening patient mesh generation additionally requires an external signed trust
service for device validation, case authorization and independently reviewed
geometry evidence.

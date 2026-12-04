# Unique Windows Release Candidate

`workstation-desktop/acceptance/release-candidate.json` is the only production authority for a Windows release candidate. Schema version 2 binds `build_id` to the NSIS SHA-256 and records immutable SHA-256/byte-count identities for:

- the complete frontend and packaged backend trees;
- the desktop EXE, NSIS installer, MSI installer, and embedded backend EXE;
- the source and packaged copies of the primary, polyp-specialist, and obstruction models;
- the source and packaged copies of `medical_rules.json`, `endoscopy_rules.json`, and `threshold_config.json`;
- the other reviewed preserved runtime and OCR manifest resources.

The backend tree record includes every file path, SHA-256, and byte count. Verification rejects a missing, additional, duplicated, renamed, or modified tree entry. The manifest itself, every traversed path, every tree entry, and every delivery entry must be ordinary files or directories; symbolic links, junctions, and other reparse points fail closed.

## Official manifest policy

Normal verification accepts only the exact workspace path `workstation-desktop/acceptance/release-candidate.json`. `-AllowExternalManifestForTesting` exists only for isolated contract fixtures. It must be explicit, and an external manifest whose `release_channel` is `production` is rejected even when that switch is present. Release evidence must bind the official manifest path.

## Delivery gate

The official delivery directory is fixed at `workstation-desktop/release/windows-installer`. It is intentionally separate from the workspace root and Tauri's build output, both of which contain other `.exe`/`.msi` files. Official-manifest verification defaults to this directory and rejects any different `-DeliveryRoot`.

After the manifest is created, the clean-build script validates the manifest-designated NSIS source path, filename, SHA-256, and byte count. It copies only that installer into a same-volume GUID staging directory, checks the staged contents, atomically renames the staging directory to `windows-installer`, and then runs unique-candidate verification against the published directory. A pre-existing official delivery directory is rejected rather than overwritten.

The delivery directory must recursively contain exactly one `.exe` or `.msi`: the top-level NSIS file named by `root_delivery.file_name`. Its SHA-256 and byte count must match `root_delivery`, which in turn must match `release_bindings.artifacts.nsis_installer`. Any other executable installer, including an identically named or renamed package in a nested directory, fails closed.

Run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File workstation-desktop\scripts\verify_unique_release_candidate.ps1
```

Candidate selection and evidence binding use paths, exact content hashes, byte counts, tree membership, release identity, and signer identity. File creation time, modification time, manifest generation time, evidence time, and copy order never establish which candidate is current.

The fixture exercises valid content plus an unrelated workspace installer, incorrect workspace-root delivery wiring, external manifests, production external manifests, file symbolic links, directory junctions, nested duplicate installers, stale hashes, and packaged threshold mismatches without building installers. `test_release_security_contract.ps1` separately inspects the actual clean-build script and uses negative source mutations to prove that workspace-root wiring and non-atomic publication are rejected:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File workstation-desktop\scripts\test_unique_release_candidate_contract.ps1
```

When Windows policy does not permit fixture link creation, that individual test prints `SKIP` with the operating-system error. Production link and junction rejection remains mandatory and active.

"""Preflight the official Endo3R research package without running it.

Endo3R is a promising research candidate for monocular endoscopy video
reconstruction, but a downloaded repository and two checkpoints are not proof
that it can safely enter this workstation.  This module deliberately checks
only immutable local evidence.  It does not install dependencies, execute
model code, read clinical media, or change the patient mesh capability.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import zipfile
from hashlib import sha256
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any


OFFICIAL_REPOSITORY = "https://github.com/wrld/Endo3R"
MINIMUM_PYTHON = (3, 11)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PACKAGE_ROOT = PROJECT_ROOT / "research_candidates" / "Endo3R_research"
DEFAULT_TRUSTED_RELEASE = PROJECT_ROOT / "research_vendor" / "approved_candidate_evidence" / "Endo3R_release.json"
REQUIRED_SOURCE_FILES = (
    "LICENSE",
    "README.md",
    "requirements.txt",
    "demo.py",
    "vis.py",
)
REQUIRED_CHECKPOINTS = ("endo3r.pth", "DUSt3R_ViTLarge_BaseDecoder_512_dpt.pth")
_GIT_SHA = re.compile(r"^[0-9a-f]{40}$")


def inspect_endo3r_research_package(
    package_root: Path,
    *,
    python_version: tuple[int, int] | None = None,
    platform_name: str | None = None,
    trusted_release_path: Path | None = None,
    allowed_package_root: Path | None = None,
) -> dict[str, Any]:
    """Return a JSON-safe, fail-closed preflight record for one local package.

    The package root is intentionally self-contained: source, checkpoints and
    the saved preflight record all live below it.  A successful preflight is
    *not* model admission, benchmark evidence, or approval for a patient mesh.
    """
    root = package_root.expanduser().resolve()
    allowed_root = (allowed_package_root or DEFAULT_PACKAGE_ROOT).expanduser().resolve()
    source = root / "source"
    checkpoints = root / "checkpoints"
    trusted_release = _trusted_release((trusted_release_path or DEFAULT_TRUSTED_RELEASE).expanduser().resolve())
    current_python = python_version or (sys.version_info.major, sys.version_info.minor)
    current_platform = (platform_name or platform.system()).lower()

    source_checks = {name: (source / name).is_file() for name in REQUIRED_SOURCE_FILES}
    license_hash = _file_sha256_or_none(source / "LICENSE")
    license_ok = bool(trusted_release and license_hash == trusted_release["license_sha256"])
    remote_ok = _official_remote(source / ".git" / "config")
    commit = _git_commit(source / ".git")
    archive_source = _archive_source_matches_extracted_tree(root, source, trusted_release)
    checkpoints_record = []
    for name in REQUIRED_CHECKPOINTS:
        item = checkpoints / name
        checkpoints_record.append({
            "name": name,
            "present": item.is_file(),
            "bytes": item.stat().st_size if item.is_file() else 0,
            "sha256": _file_sha256_or_none(item),
        })

    requirements = _read_text(source / "requirements.txt")
    cuda_extension_declared = "curope" in requirements.lower() or (source / "croco" / "models" / "curope").is_dir()
    python_ok = tuple(current_python) >= MINIMUM_PYTHON
    platform_ok = current_platform.startswith("win")
    location_ok = root == allowed_root
    source_ready = bool(
        trusted_release
        and all(source_checks.values())
        and license_ok
        and ((remote_ok and commit == trusted_release["commit"]) or archive_source["verified"])
    )
    checkpoints_ready = bool(
        trusted_release
        and all(
            item["present"] and int(item["bytes"]) > 0 and item["sha256"] == trusted_release["checkpoints"][str(item["name"])]
            for item in checkpoints_record
        )
    )
    state = "research_preflight_ready" if location_ok and source_ready and checkpoints_ready and python_ok and platform_ok else "research_preflight_blocked"
    blockers = []
    if trusted_release is None:
        blockers.append("project_trusted_release_record_missing_or_invalid")
    if not location_ok:
        blockers.append("candidate_package_outside_project_isolation_directory")
    if not source_ready:
        blockers.append("official_source_or_revision_unverified")
    if not checkpoints_ready:
        blockers.append("required_checkpoints_missing")
    if not python_ok:
        blockers.append("python_3_11_or_newer_required")
    if not platform_ok:
        blockers.append("windows_research_environment_required")

    return {
        "candidate": "Endo3R",
        "official_repository": OFFICIAL_REPOSITORY,
        "state": state,
        "package_root": root.name,
        "source": {
            "directory": "source",
            "required_files": source_checks,
            "license": "MIT" if license_ok else "unverified",
            "license_sha256": license_hash,
            "official_remote_verified": remote_ok,
            "commit": commit,
            "commit_verified": bool(trusted_release and commit == trusted_release["commit"]),
            "immutable_archive_verified": archive_source["verified"],
            "immutable_archive": archive_source["archive_relative_path"],
            "verification_method": (
                "git_remote_commit"
                if remote_ok and trusted_release and commit == trusted_release["commit"]
                else "immutable_archive_tree"
                if archive_source["verified"]
                else "unverified"
            ),
        },
        "checkpoints": checkpoints_record,
        "runtime": {
            "python": f"{current_python[0]}.{current_python[1]}",
            "minimum_python": ".".join(str(item) for item in MINIMUM_PYTHON),
            "platform": current_platform,
            "cuda_extension_declared": cuda_extension_declared,
        },
        "blockers": blockers,
        "trusted_release_record": {
            "path": _safe_display_path(trusted_release_path or DEFAULT_TRUSTED_RELEASE, PROJECT_ROOT),
            "verified": trusted_release is not None,
        },
        "next_step": (
            "可在隔离 Python 3.11 + CUDA 环境中执行官方研究推理，再将连续视频的逐帧输出送入 C3VDv2 真值评测。"
            if state == "research_preflight_ready"
            else "预检未通过：请仅从官方来源补齐源码/权重或隔离运行环境；系统不会运行候选模型。"
        ),
        "clinical_scope": "research_preflight_only_no_patient_mesh_or_measurement",
        "notice": "AI结果仅供医生复核参考，不作为独立诊断结论。该预检不生成患者三维网格、毫米测量或诊断结论。",
    }


def write_endo3r_preflight(
    package_root: Path,
    output: Path | None = None,
    *,
    trusted_release_path: Path | None = None,
    allowed_package_root: Path | None = None,
) -> dict[str, Any]:
    """Write the preflight record within the same isolated candidate folder."""
    root = package_root.expanduser().resolve()
    destination = (output or root / "endo3r_preflight.json").expanduser().resolve()
    try:
        destination.relative_to(root)
    except ValueError as exc:
        raise ValueError("Preflight output must remain inside the candidate package folder.") from exc
    result = inspect_endo3r_research_package(
        root,
        trusted_release_path=trusted_release_path,
        allowed_package_root=allowed_package_root,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def _trusted_release(path: Path) -> dict[str, Any] | None:
    """Load only a project-owned attestation with exact immutable hashes."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("schema_version") != 1 or payload.get("candidate") != "Endo3R":
        return None
    repository = str(payload.get("official_repository") or "").rstrip("/")
    commit = str(payload.get("commit") or "").lower()
    license_hash = str(payload.get("license_sha256") or "").lower()
    checkpoints = payload.get("checkpoints")
    if repository != OFFICIAL_REPOSITORY or not _GIT_SHA.fullmatch(commit) or not _sha256_text(license_hash) or not isinstance(checkpoints, dict):
        return None
    normalized_checkpoints: dict[str, str] = {}
    for name in REQUIRED_CHECKPOINTS:
        value = str(checkpoints.get(name) or "").lower()
        if not _sha256_text(value):
            return None
        normalized_checkpoints[name] = value
    source_archive = _trusted_source_archive(payload.get("source_archive"), commit)
    if payload.get("source_archive") is not None and source_archive is None:
        return None
    return {
        "commit": commit,
        "license_sha256": license_hash,
        "checkpoints": normalized_checkpoints,
        "source_archive": source_archive,
    }


def _trusted_source_archive(value: Any, commit: str) -> dict[str, str] | None:
    """Validate an optional immutable codeload archive attestation.

    A branch archive such as ``refs/heads/main`` is deliberately rejected: it
    cannot prove which source revision was reviewed.  The archive must live
    below the isolated package root, and its tree must later match the extracted
    source directory byte-for-byte.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        return None
    relative_path = str(value.get("relative_path") or "")
    archive_hash = str(value.get("sha256") or "").lower()
    archive_url = str(value.get("url") or "")
    expected_url = f"https://codeload.github.com/wrld/Endo3R/zip/{commit}"
    pure_path = PurePosixPath(relative_path.replace("\\", "/"))
    if (
        not relative_path
        or pure_path.is_absolute()
        or ".." in pure_path.parts
        or not _sha256_text(archive_hash)
        or archive_url != expected_url
    ):
        return None
    return {
        "relative_path": pure_path.as_posix(),
        "sha256": archive_hash,
        "url": archive_url,
    }


def _archive_source_matches_extracted_tree(
    package_root: Path,
    source: Path,
    trusted_release: dict[str, Any] | None,
) -> dict[str, Any]:
    """Check an immutable official ZIP against every extracted source file.

    This gives Windows onedir packaging a secure source-evidence route without
    manufacturing a ``.git`` directory.  A malformed archive, a traversal path,
    an extra extracted file, or a one-byte mismatch fails closed.
    """
    archive = trusted_release.get("source_archive") if trusted_release else None
    empty = {"verified": False, "archive_relative_path": None}
    if not isinstance(archive, dict):
        return empty
    try:
        archive_path = (package_root / str(archive["relative_path"])).resolve()
        archive_path.relative_to(package_root.resolve())
    except (OSError, ValueError):
        return empty
    if _file_sha256_or_none(archive_path) != archive.get("sha256"):
        return {"verified": False, "archive_relative_path": str(archive.get("relative_path") or "")}
    try:
        with zipfile.ZipFile(archive_path) as bundle:
            files = [entry for entry in bundle.infolist() if not entry.is_dir()]
            if not files:
                return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
            roots = {PurePosixPath(entry.filename).parts[0] for entry in files if PurePosixPath(entry.filename).parts}
            if len(roots) != 1:
                return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
            archive_files: dict[str, zipfile.ZipInfo] = {}
            for entry in files:
                if "\\" in entry.filename:
                    return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
                parts = PurePosixPath(entry.filename).parts
                if len(parts) < 2 or any(part in {"", ".", ".."} for part in parts):
                    return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
                relative = PurePosixPath(*parts[1:]).as_posix()
                if relative in archive_files:
                    return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
                archive_files[relative] = entry
            if not source.is_dir():
                return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
            if any(path.is_symlink() for path in source.rglob("*")):
                return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
            extracted_files = {
                path.relative_to(source).as_posix()
                for path in source.rglob("*")
                if path.is_file()
            }
            if extracted_files != set(archive_files):
                return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
            for relative, entry in archive_files.items():
                digest = sha256()
                with bundle.open(entry) as stream:
                    while block := stream.read(1024 * 1024):
                        digest.update(block)
                if digest.hexdigest() != _file_sha256_or_none(source / relative):
                    return {"verified": False, "archive_relative_path": str(archive["relative_path"])}
    except (OSError, ValueError, zipfile.BadZipFile):
        return {"verified": False, "archive_relative_path": str(archive.get("relative_path") or "")}
    return {"verified": True, "archive_relative_path": str(archive["relative_path"])}


def _official_remote(path: Path) -> bool:
    urls = re.findall(r"^\s*url\s*=\s*(\S+)\s*$", _read_text(path), flags=re.MULTILINE | re.IGNORECASE)
    expected = {"https://github.com/wrld/endo3r.git", "https://github.com/wrld/endo3r"}
    return any(value.rstrip("/").lower() in expected for value in urls)


def _git_commit(git_directory: Path) -> str | None:
    # A worktree points .git outside this isolated package.  Refuse it rather
    # than letting a later source change escape the candidate evidence folder.
    if not git_directory.is_dir():
        return None
    head = _read_text(git_directory / "HEAD").strip()
    if _GIT_SHA.fullmatch(head):
        return head
    if not head.startswith("ref: "):
        return None
    reference = head.removeprefix("ref: ").strip()
    if not reference or ".." in Path(reference).parts:
        return None
    value = _read_text(git_directory / reference).strip().lower()
    if _GIT_SHA.fullmatch(value):
        return value
    packed_refs = _read_text(git_directory / "packed-refs")
    for line in packed_refs.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == reference and _GIT_SHA.fullmatch(parts[0].lower()):
            return parts[0].lower()
    return None


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _file_sha256_or_none(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _sha256_text(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)


def _safe_display_path(path: Path, root: Path) -> str:
    try:
        return path.expanduser().resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return "outside_project"

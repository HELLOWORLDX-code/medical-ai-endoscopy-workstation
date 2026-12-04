from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import uuid


NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"
DEFAULT_LIBRARY_ROOT = Path.home() / "Desktop" / "病例资料库"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
REPORT_EXTENSIONS = {".pdf", *IMAGE_EXTENSIONS}
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".wmv"}
TERMINAL_TASK_STATES = {"completed", "failed", "cancelled"}
EXCLUDED_IMAGE_MARKERS = ("掩膜", "标注", "mask", "label", "annotated")


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def request_json(
    base_url: str,
    token: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout_seconds: int = 45,
) -> dict[str, Any] | list[Any]:
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(
        f"{base_url.rstrip('/')}{path}",
        data=payload,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "X-Workstation-Token": token,
        },
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            content = response.read().decode("utf-8")
            return json.loads(content) if content else {}
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"cannot reach local FastAPI service at {base_url}") from exc


def wait_task(
    base_url: str,
    token: str,
    task_id: str,
    timeout_seconds: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    poll_count = 0
    started_at = time.monotonic()
    while time.monotonic() < deadline:
        task = request_json(
            base_url,
            token,
            "GET",
            f"/api/v1/analysis/jobs/{task_id}",
        )
        poll_count += 1
        if not isinstance(task, dict):
            raise RuntimeError("analysis task response is not an object")
        state = str(task.get("state") or "")
        if state in TERMINAL_TASK_STATES:
            elapsed_ms = int((time.monotonic() - started_at) * 1000)
            wait_evidence = {
                "task_id": task_id,
                "state": state,
                "poll_count": poll_count,
                "elapsed_ms": elapsed_ms,
                "progress": task.get("progress"),
            }
            if state != "completed" or not isinstance(task.get("result"), dict):
                raise RuntimeError(
                    f"analysis task {task_id} ended in state {state}: "
                    f"{task.get('error') or task.get('message') or 'no result'}"
                )
            return task["result"], wait_evidence
        time.sleep(0.4)

    try:
        request_json(
            base_url,
            token,
            "DELETE",
            f"/api/v1/analysis/jobs/{task_id}",
        )
    finally:
        raise TimeoutError(f"analysis task timed out after {timeout_seconds}s")


def assert_notice(result: dict[str, Any]) -> None:
    if NOTICE not in str(result.get("notice") or ""):
        raise RuntimeError("analysis result is missing the mandatory medical notice")


def media_grant(
    base_url: str,
    token: str,
    path: Path,
    expected_kind: str,
) -> dict[str, Any]:
    response = request_json(
        base_url,
        token,
        "POST",
        "/api/v1/media/grants",
        {"source_path": str(path.resolve())},
    )
    if (
        not isinstance(response, dict)
        or not response.get("grant_id")
        or response.get("media_kind") != expected_kind
    ):
        raise RuntimeError(
            f"media grant kind mismatch: expected {expected_kind}, "
            f"received {response.get('media_kind') if isinstance(response, dict) else 'invalid'}"
        )
    return response


def create_deidentified_case(
    base_url: str,
    token: str,
    exam_id: str,
    exam_type: str,
    video_session_id: str | None = None,
) -> None:
    body: dict[str, Any] = {
        "exam_id": exam_id,
        "patient_id": "DEIDENTIFIED-MATRIX",
        "exam_type": exam_type,
        "exam_time": datetime.now(timezone.utc).isoformat(),
        "actor": "case-library-regression",
    }
    if video_session_id:
        body["video_session_id"] = video_session_id
    response = request_json(base_url, token, "POST", "/api/v1/cases", body)
    if not isinstance(response, dict) or response.get("exam_id") != exam_id:
        raise RuntimeError("failed to create isolated deidentified regression case")


def start_and_wait(
    base_url: str,
    token: str,
    route: str,
    body: dict[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    started = request_json(
        base_url,
        token,
        "POST",
        f"/api/v1/analysis/{route}/jobs",
        body,
    )
    if not isinstance(started, dict) or not started.get("task_id"):
        raise RuntimeError(f"{route} analysis did not return a task id")
    return wait_task(base_url, token, str(started["task_id"]), timeout_seconds)


def is_under_named_directory(path: Path, marker: str) -> bool:
    marker_lower = marker.lower()
    return any(marker_lower in part.lower() for part in path.parts)


def discover_samples(root: Path, count: int) -> dict[str, list[Path]]:
    if not root.is_dir():
        raise FileNotFoundError(f"case library directory does not exist: {root}")

    all_files = sorted(
        (path for path in root.rglob("*") if path.is_file()),
        key=lambda path: str(path.relative_to(root)).lower(),
    )
    image_candidates = [
        path
        for path in all_files
        if path.suffix.lower() in IMAGE_EXTENSIONS
        and is_under_named_directory(path, "DEMO-IMG")
        and is_under_named_directory(path, "01_原始资料")
        and not any(marker in path.name.lower() for marker in EXCLUDED_IMAGE_MARKERS)
    ]
    report_candidates = [
        path
        for path in all_files
        if path.suffix.lower() in REPORT_EXTENSIONS
        and is_under_named_directory(path, "02_高清报告")
    ]
    video_candidates = [
        path
        for path in all_files
        if path.suffix.lower() in VIDEO_EXTENSIONS
        and is_under_named_directory(path, "DEMO-VID")
        and is_under_named_directory(path, "01_原始资料")
    ]

    # Prefer PDFs for OCR coverage, while retaining report images as fallback.
    report_candidates.sort(
        key=lambda path: (
            0 if path.suffix.lower() == ".pdf" else 1,
            str(path.relative_to(root)).lower(),
        )
    )
    candidates = {
        "images": image_candidates[:count],
        "reports": report_candidates[:count],
        "videos": video_candidates[:count],
    }
    missing = {
        media_type: count - len(paths)
        for media_type, paths in candidates.items()
        if len(paths) < count
    }
    if missing:
        raise RuntimeError(f"case library does not contain enough eligible samples: {missing}")
    return candidates


def anonymized_source(path: Path, sample_id: str) -> dict[str, Any]:
    return {
        "sample_id": sample_id,
        "extension": path.suffix.lower(),
        "size_bytes": path.stat().st_size,
        "sha256": file_sha256(path),
    }


def safe_persistence(result: dict[str, Any]) -> dict[str, Any]:
    persistence = result.get("persistence")
    if not isinstance(persistence, dict):
        return {"stored": False}
    return {
        "stored": persistence.get("stored") is True,
        "exam_id": persistence.get("exam_id"),
        "media_id": persistence.get("media_id"),
        "ai_run_id": persistence.get("ai_run_id"),
        "video_ai_run_id": persistence.get("video_ai_run_id"),
        "ocr_document_id": persistence.get("ocr_document_id"),
        "source_hash": persistence.get("source_hash"),
    }


def assert_persisted(
    result: dict[str, Any],
    expected_exam_id: str,
    *,
    require_source_hash: bool = False,
    require_video_run: bool = False,
) -> None:
    persistence = result.get("persistence")
    if (
        not isinstance(persistence, dict)
        or persistence.get("stored") is not True
        or persistence.get("exam_id") != expected_exam_id
    ):
        raise RuntimeError("analysis result was not persisted to its isolated regression case")
    if require_source_hash and not persistence.get("source_hash"):
        raise RuntimeError("analysis persistence is missing its immutable source/result hash")
    if require_video_run and not persistence.get("video_ai_run_id"):
        raise RuntimeError("video analysis persistence is missing its isolated video AI run")


def image_result_evidence(result: dict[str, Any]) -> dict[str, Any]:
    findings = result.get("findings")
    findings = findings if isinstance(findings, list) else []
    confidence_values = [
        float(item.get("confidence") or 0.0)
        for item in findings
        if isinstance(item, dict)
    ]
    return {
        "request_id": result.get("request_id"),
        "status": result.get("status"),
        "finding_count": len(findings),
        "labels": [
            item.get("label")
            for item in findings
            if isinstance(item, dict) and item.get("label")
        ],
        "max_confidence": max(confidence_values, default=None),
        "evidence_models": result.get("evidence_models"),
        "notice": result.get("notice"),
        "persistence": safe_persistence(result),
        "raw_result_sha256": canonical_sha256(result),
    }


def ocr_result_evidence(result: dict[str, Any]) -> dict[str, Any]:
    suggestions = result.get("suggestions")
    matched_rules = result.get("matched_rule_ids")
    structured = result.get("structured")
    structured = structured if isinstance(structured, dict) else {}
    clinical_facts = result.get("clinical_facts")
    clinical_facts = clinical_facts if isinstance(clinical_facts, list) else []
    # OCR原文及可能含姓名、电话、身份证号的字段绝不写入证据。
    return {
        "request_id": result.get("request_id"),
        "risk_level": result.get("risk_level"),
        "matched_rule_ids": matched_rules if isinstance(matched_rules, list) else [],
        "suggestion_count": len(suggestions) if isinstance(suggestions, list) else 0,
        "clinical_fact_count": len(clinical_facts),
        "structured_field_presence": sorted(
            key
            for key, value in structured.items()
            if value not in (None, "", [], {}) and key not in {"name", "patient_name", "phone", "id_number"}
        ),
        "notice": result.get("notice"),
        "persistence": safe_persistence(result),
        "raw_result_sha256": canonical_sha256(result),
    }


def video_result_evidence(result: dict[str, Any]) -> dict[str, Any]:
    segments = result.get("segments")
    segments = segments if isinstance(segments, list) else []
    return {
        "request_id": result.get("request_id"),
        "analysis_state": result.get("analysis_state"),
        "source_fingerprint": result.get("source_fingerprint"),
        "source_fingerprint_matches_input": True,
        "duration_ms": result.get("duration_ms"),
        "sampled_frame_count": result.get("sampled_frame_count"),
        "analyzed_frame_count": result.get("analyzed_frame_count"),
        "segment_count": len(segments),
        "segments": [
            {
                "segment_id": item.get("segment_id"),
                "start_ms": item.get("start_ms"),
                "end_ms": item.get("end_ms"),
                "label": item.get("label"),
                "confidence": item.get("confidence"),
                "risk_level": item.get("risk_level"),
                "status": item.get("status"),
            }
            for item in segments
            if isinstance(item, dict)
        ],
        "notice": result.get("notice"),
        "persistence": safe_persistence(result),
        "raw_result_sha256": canonical_sha256(result),
    }


def run_image(
    base_url: str,
    token: str,
    path: Path,
    sample_id: str,
    timeout_seconds: int,
    use_gpu: bool,
) -> dict[str, Any]:
    exam_id = f"MATRIX-IMAGE-{uuid.uuid4().hex[:12].upper()}"
    create_deidentified_case(base_url, token, exam_id, "脱敏内镜图像回归")
    grant = media_grant(base_url, token, path, "image")
    result, wait_evidence = start_and_wait(
        base_url,
        token,
        "image",
        {
            "source_grant_id": grant["grant_id"],
            "exam_id": exam_id,
            "use_gpu": use_gpu,
        },
        timeout_seconds,
    )
    assert_notice(result)
    assert_persisted(result, exam_id, require_source_hash=True)
    return {
        "source": anonymized_source(path, sample_id),
        "task": wait_evidence,
        "result": image_result_evidence(result),
    }


def run_report(
    base_url: str,
    token: str,
    path: Path,
    sample_id: str,
    timeout_seconds: int,
) -> dict[str, Any]:
    exam_id = f"MATRIX-OCR-{uuid.uuid4().hex[:12].upper()}"
    create_deidentified_case(base_url, token, exam_id, "脱敏报告OCR回归")
    expected_kind = "report" if path.suffix.lower() == ".pdf" else "image"
    grant = media_grant(base_url, token, path, expected_kind)
    result, wait_evidence = start_and_wait(
        base_url,
        token,
        "report-ocr",
        {
            "source_grant_id": grant["grant_id"],
            "exam_id": exam_id,
            "mode": "recognize",
        },
        timeout_seconds,
    )
    assert_notice(result)
    assert_persisted(result, exam_id, require_source_hash=True)
    return {
        "source": anonymized_source(path, sample_id),
        "task": wait_evidence,
        "result": ocr_result_evidence(result),
    }


def run_video(
    base_url: str,
    token: str,
    path: Path,
    sample_id: str,
    timeout_seconds: int,
    use_gpu: bool,
) -> dict[str, Any]:
    source = anonymized_source(path, sample_id)
    grant = media_grant(base_url, token, path, "video")
    inspection = request_json(
        base_url,
        token,
        "POST",
        "/api/v1/video/inspect",
        {"source_grant_id": grant["grant_id"], "sample_count": 6},
    )
    if not isinstance(inspection, dict) or not inspection.get("video_session_id"):
        raise RuntimeError("video inspection did not create a video session")
    assert_notice(inspection)

    exam_id = f"MATRIX-VIDEO-{uuid.uuid4().hex[:12].upper()}"
    video_session_id = str(inspection["video_session_id"])
    create_deidentified_case(
        base_url,
        token,
        exam_id,
        "脱敏内镜视频回归",
        video_session_id=video_session_id,
    )
    result, wait_evidence = start_and_wait(
        base_url,
        token,
        "video",
        {
            "source_grant_id": grant["grant_id"],
            "video_session_id": video_session_id,
            "exam_id": exam_id,
            "use_gpu": use_gpu,
        },
        timeout_seconds,
    )
    assert_notice(result)
    assert_persisted(result, exam_id, require_video_run=True)
    if result.get("exam_id") != exam_id:
        raise RuntimeError("video result was returned for a different isolated regression case")
    if result.get("video_session_id") != video_session_id:
        raise RuntimeError("video result was returned for a different video session")
    if str(result.get("source_fingerprint") or "").lower() != source["sha256"].lower():
        raise RuntimeError("video result source fingerprint does not match the tested input bytes")
    return {
        "source": source,
        "inspection": {
            "duration_ms": inspection.get("duration_ms"),
            "fps": inspection.get("fps"),
            "frame_count": inspection.get("frame_count"),
            "keyframe_count": len(inspection.get("keyframes") or []),
        },
        "task": wait_evidence,
        "result": video_result_evidence(result),
    }


def safe_error(exc: BaseException, library_root: Path) -> dict[str, str]:
    message = str(exc).replace(str(library_root), "<病例资料库>")
    return {
        "type": type(exc).__name__,
        "message": message[:1200],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="本地病例资料库图片、报告与视频矩阵回归。全程仅调用本机 FastAPI。",
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="已运行的本地 FastAPI 地址，默认 http://127.0.0.1:8000。",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("WORKSTATION_BACKEND_TOKEN", ""),
        help="本地服务令牌。建议通过 WORKSTATION_BACKEND_TOKEN 环境变量提供。",
    )
    parser.add_argument(
        "--library-root",
        type=Path,
        default=DEFAULT_LIBRARY_ROOT,
        help=f"病例资料库路径，默认 {DEFAULT_LIBRARY_ROOT}。",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=2,
        help="每种资料执行数量，最少为 2，默认 2。",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="JSON 证据输出路径；省略时写入 acceptance/evidence 时间戳文件。",
    )
    parser.add_argument("--image-timeout", type=int, default=600)
    parser.add_argument("--ocr-timeout", type=int, default=600)
    parser.add_argument("--video-timeout", type=int, default=1800)
    parser.add_argument(
        "--cpu",
        action="store_true",
        help="明确要求图片和视频任务使用 CPU；默认允许本地服务自动使用 GPU。",
    )
    args = parser.parse_args()
    if args.count < 2:
        parser.error("--count must be at least 2")
    if not args.token.strip():
        parser.error("--token or WORKSTATION_BACKEND_TOKEN is required")
    for name in ("image_timeout", "ocr_timeout", "video_timeout"):
        if getattr(args, name) <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    return args


def main() -> int:
    args = parse_args()
    library_root = args.library_root.resolve()
    started_at = datetime.now(timezone.utc)
    output_path = args.output
    if output_path is None:
        timestamp = started_at.strftime("%Y%m%d-%H%M%S")
        output_path = (
            Path(__file__).resolve().parents[1]
            / "acceptance"
            / "evidence"
            / f"case-library-matrix-{timestamp}.json"
        )
    output_path = output_path.resolve()

    evidence: dict[str, Any] = {
        "schema_version": 1,
        "suite": "case_library_matrix",
        "started_at_utc": started_at.isoformat(),
        "completed_at_utc": None,
        "base_url": args.base_url.rstrip("/"),
        "network_policy": "localhost_only",
        "privacy": {
            "patient_identity_fields_included": False,
            "ocr_raw_text_included": False,
            "source_absolute_paths_included": False,
        },
        "requested_per_media_type": args.count,
        "results": {"images": [], "reports": [], "videos": []},
        "summary": {},
    }
    exit_code = 0

    try:
        parsed_base_url = urlsplit(args.base_url)
        if (
            parsed_base_url.scheme != "http"
            or parsed_base_url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed_base_url.username is not None
            or parsed_base_url.password is not None
        ):
            raise RuntimeError("--base-url must point to localhost; network upload is prohibited")

        health = request_json(args.base_url, args.token, "GET", "/api/v1/health")
        if not isinstance(health, dict):
            raise RuntimeError("local FastAPI health response is invalid")
        evidence["service"] = {
            "reachable": True,
            "status": health.get("status"),
            "version": health.get("version"),
        }
        samples = discover_samples(library_root, args.count)
        use_gpu = not args.cpu
        runners = {
            "images": lambda path, sample_id: run_image(
                args.base_url,
                args.token,
                path,
                sample_id,
                args.image_timeout,
                use_gpu,
            ),
            "reports": lambda path, sample_id: run_report(
                args.base_url,
                args.token,
                path,
                sample_id,
                args.ocr_timeout,
            ),
            "videos": lambda path, sample_id: run_video(
                args.base_url,
                args.token,
                path,
                sample_id,
                args.video_timeout,
                use_gpu,
            ),
        }
        prefixes = {"images": "image", "reports": "report", "videos": "video"}
        for media_type in ("images", "reports", "videos"):
            for index, path in enumerate(samples[media_type], start=1):
                sample_id = f"{prefixes[media_type]}-{index:02d}"
                try:
                    entry = runners[media_type](path, sample_id)
                    entry["outcome"] = "passed"
                except Exception as exc:  # Keep running the matrix to preserve complete evidence.
                    exit_code = 1
                    entry = {
                        "source": anonymized_source(path, sample_id),
                        "outcome": "failed",
                        "error": safe_error(exc, library_root),
                    }
                evidence["results"][media_type].append(entry)
    except Exception as exc:
        exit_code = 1
        evidence["fatal_error"] = safe_error(exc, library_root)

    all_entries = [
        entry
        for entries in evidence["results"].values()
        for entry in entries
        if isinstance(entry, dict)
    ]
    passed = sum(entry.get("outcome") == "passed" for entry in all_entries)
    failed = sum(entry.get("outcome") == "failed" for entry in all_entries)
    evidence["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
    evidence["summary"] = {
        "total": len(all_entries),
        "passed": passed,
        "failed": failed,
        "status": "passed" if exit_code == 0 and failed == 0 else "failed",
        "by_media_type": {
            media_type: {
                "total": len(entries),
                "passed": sum(entry.get("outcome") == "passed" for entry in entries),
                "failed": sum(entry.get("outcome") == "failed" for entry in entries),
            }
            for media_type, entries in evidence["results"].items()
        },
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    print(f"\nJSON evidence: {output_path}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

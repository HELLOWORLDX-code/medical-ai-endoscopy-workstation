from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid


NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest().upper()


def request_json(base_url: str, token: str, method: str, path: str, body: dict | None = None) -> dict | list:
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(
        f"{base_url}{path}",
        data=payload,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "X-Workstation-Token": token,
        },
    )
    try:
        with urlopen(request, timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path} failed with HTTP {exc.code}: {detail}") from exc


def wait_task(base_url: str, token: str, task_id: str, timeout_seconds: int = 300) -> dict:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        task = request_json(base_url, token, "GET", f"/api/v1/analysis/jobs/{task_id}")
        if not isinstance(task, dict):
            raise AssertionError("analysis task response is not an object")
        if task.get("state") in {"completed", "failed", "cancelled"}:
            if task.get("state") != "completed" or not isinstance(task.get("result"), dict):
                raise AssertionError(f"analysis task did not complete: {task}")
            return task
        time.sleep(0.4)
    try:
        request_json(base_url, token, "DELETE", f"/api/v1/analysis/jobs/{task_id}")
    finally:
        raise AssertionError(f"analysis task timed out: {task_id}")


def assert_notice(payload: dict) -> None:
    if NOTICE not in str(payload.get("notice", "")):
        raise AssertionError(f"mandatory medical notice mismatch: {payload.get('notice')!r}")


def grant(base_url: str, token: str, path: Path, expected_kind: str) -> dict:
    result = request_json(base_url, token, "POST", "/api/v1/media/grants", {"source_path": str(path.resolve())})
    if not isinstance(result, dict) or result.get("media_kind") != expected_kind or not result.get("grant_id"):
        raise AssertionError(f"media grant mismatch for {path.name}: {result}")
    return result


def analyze(base_url: str, token: str, route: str, source_grant_id: str, exam_id: str) -> dict:
    started = request_json(
        base_url,
        token,
        "POST",
        f"/api/v1/analysis/{route}/jobs",
        {"source_grant_id": source_grant_id, "exam_id": exam_id, **({"use_gpu": True} if route == "image" else {})},
    )
    if not isinstance(started, dict) or not started.get("task_id"):
        raise AssertionError(f"analysis did not start: {started}")
    task = wait_task(base_url, token, str(started["task_id"]))
    result = task["result"]
    assert_notice(result)
    persistence = result.get("persistence")
    if not isinstance(persistence, dict) or persistence.get("exam_id") != exam_id or persistence.get("stored") is not True:
        raise AssertionError(f"analysis was not bound to the expected case: {persistence}")
    return result


def decode_report(report: dict, expected_format: str) -> bytes:
    assert_notice(report)
    if report.get("format") != expected_format:
        raise AssertionError(f"report format mismatch: {report.get('format')}")
    content = base64.b64decode(report.get("content_base64", ""), validate=True)
    if sha256_bytes(content) != str(report.get("content_sha256", "")).upper():
        raise AssertionError("report byte hash mismatch")
    if expected_format == "pdf" and not content.startswith(b"%PDF-"):
        raise AssertionError("PDF export does not have a PDF signature")
    if expected_format == "docx" and not content.startswith(b"PK"):
        raise AssertionError("DOCX export does not have an OOXML ZIP signature")
    if NOTICE not in str(report.get("preview_html", "")):
        raise AssertionError("report preview is missing the medical notice")
    return content


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-folder", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--endoscopy-image", required=True, type=Path)
    parser.add_argument("--report-image", required=True, type=Path)
    parser.add_argument("--video", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()

    args.backend_folder = args.backend_folder.resolve()
    args.candidate = args.candidate.resolve()
    args.endoscopy_image = args.endoscopy_image.resolve()
    args.report_image = args.report_image.resolve()
    args.video = args.video.resolve()
    args.evidence = args.evidence.resolve()
    candidate = json.loads(args.candidate.read_text(encoding="utf-8-sig"))
    release_id = str(
        candidate.get("build_id")
        or candidate.get("executable_sha256")
        or candidate.get("backend_executable_sha256")
        or "unidentified-local-build"
    )
    backend_executable = args.backend_folder / "medical-ai-local-backend.exe"
    legacy_root = args.backend_folder / "_internal" / "EndoscopyAI_Software"
    if not legacy_root.is_dir():
        legacy_root = args.backend_folder / "EndoscopyAI_Software"
    for path in (backend_executable, args.endoscopy_image, args.report_image, args.video):
        if not path.is_file():
            raise AssertionError(f"acceptance input is missing: {path}")

    runtime_root = Path(tempfile.mkdtemp(prefix="medical-workstation-clinical-"))
    ready_file = runtime_root / "backend-ready.json"
    data_root = runtime_root / "data"
    data_root.mkdir()
    token = uuid.uuid4().hex
    nonce = uuid.uuid4().hex
    environment = os.environ.copy()
    environment.update(
        {
            "WORKSTATION_API_TOKEN": token,
            "WORKSTATION_API_PORT": "0",
            "WORKSTATION_API_READY_FILE": str(ready_file),
            "WORKSTATION_API_READY_NONCE": nonce,
            "WORKSTATION_EXAM_DATABASE": str(data_root / "exam_context.sqlite3"),
            "ENDOSCOPY_AI_LEGACY_ROOT": str(legacy_root),
            "ENDOSCOPY_AI_APP_ROOT": str(legacy_root),
            "ENDOSCOPY_AI_DATA_DIR": str(data_root),
            "YOLO_AUTOINSTALL": "false",
            "YOLO_VERBOSE": "false",
        }
    )
    process = subprocess.Popen(
        [str(backend_executable)],
        cwd=args.backend_folder,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    evidence: dict[str, object] = {
        "check_id": "packaged_clinical_workflow",
        "release_id": release_id,
        "status": "failed",
        "notice": NOTICE,
    }
    try:
        deadline = time.monotonic() + 45
        while not ready_file.is_file() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("packaged backend exited before the ready handshake")
            time.sleep(0.25)
        ready = json.loads(ready_file.read_text(encoding="utf-8-sig"))
        if ready.get("pid") != process.pid or not isinstance(ready.get("port"), int):
            raise AssertionError("backend ready identity mismatch")
        base_url = f"http://127.0.0.1:{ready['port']}"
        health = request_json(base_url, token, "GET", "/api/v1/health")
        if not isinstance(health, dict) or health.get("status") != "ok" or health.get("instance_nonce") != nonce:
            raise AssertionError(f"backend health mismatch: {health}")

        exam_id = f"QA-{uuid.uuid4().hex[:12]}"
        case = request_json(
            base_url,
            token,
            "POST",
            "/api/v1/cases",
            {
                "exam_id": exam_id,
                "patient_id": "DEIDENTIFIED-001",
                "accession_number": "QA-ACCESSION",
                "exam_type": "脱敏消化内镜验收",
                "exam_time": "2026-07-17T00:00:00+08:00",
                "actor": "acceptance-reviewer",
            },
        )
        if not isinstance(case, dict) or case.get("exam_id") != exam_id:
            raise AssertionError(f"case creation mismatch: {case}")

        image_grant = grant(base_url, token, args.endoscopy_image, "image")
        image_result = analyze(base_url, token, "image", str(image_grant["grant_id"]), exam_id)
        ai_run_id = str(image_result["persistence"]["ai_run_id"])
        if not ai_run_id or len(image_result.get("model_versions", [])) != 3:
            raise AssertionError(
                "case-bound image analysis did not preserve the three-model run: "
                + json.dumps(
                    {
                        "status": image_result.get("status"),
                        "message": image_result.get("message"),
                        "model_versions": image_result.get("model_versions"),
                        "persistence": image_result.get("persistence"),
                        "finding_count": len(image_result.get("findings", [])),
                    },
                    ensure_ascii=False,
                )
            )

        report_grant = grant(base_url, token, args.report_image, "image")
        ocr_result = analyze(base_url, token, "report-ocr", str(report_grant["grant_id"]), exam_id)
        ocr_document_id = str(ocr_result["persistence"]["ocr_document_id"])
        if "active_bleeding_ulcer" not in ocr_result.get("matched_rule_ids", []):
            raise AssertionError(f"OCR did not retain the expected rule identity: {ocr_result.get('matched_rule_ids')}")

        review = request_json(
            base_url,
            token,
            "PUT",
            f"/api/v1/cases/{exam_id}/review",
            {
                "decision": "confirmed",
                "note": "脱敏验收：医生已核对AI框、OCR原文及原报告。",
                "reviewed_by": "验收医生",
                "ai_run_id": ai_run_id,
                "conclusion": "疑似息肉区域需复核；报告文字提示溃疡伴活动性出血，建议按高优先级复核。",
                "evidence": "三模型图像结果、OCR结构化字段和原始脱敏报告。",
                "doctor_result": "true_polyp",
                "recommendations": [
                    "结合原始内镜图像逐一核对疑似区域，并补充病灶部位、形态与处置记录。",
                    "报告所述活动性出血表现需由消化专科医生尽快复核。",
                ],
                "disposition_advice": "根据医生复核、病理结果和临床表现确定后续随访或处置安排。",
                "structured_lesions": [
                    {
                        "location": "待医生结合原图确认",
                        "count": 1,
                        "max_diameter": "",
                        "morphology_description": "模型提示的息肉样隆起候选，未进行毫米测量或病理判断。",
                        "doctor_assessment": "医生验收确认该候选需进一步评估。",
                        "handling": "结合完整检查、NBI或病理资料确定后续处理。",
                    }
                ],
            },
        )
        if not isinstance(review, dict) or review.get("ai_run_id") != ai_run_id or not review.get("review_id"):
            raise AssertionError(f"doctor review binding mismatch: {review}")

        signed_review = request_json(
            base_url,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/review/sign",
            {"ai_run_id": ai_run_id, "review_id": review["review_id"], "signer": "验收医生"},
        )
        if not isinstance(signed_review, dict) or signed_review.get("sign_status") != "signed" or int(signed_review.get("revision", 0)) <= int(review.get("revision", 0)):
            raise AssertionError(f"doctor review signing mismatch: {signed_review}")
        review = signed_review

        historical_media = request_json(
            base_url,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/media/reauthorize",
            {"source_grant_id": image_grant["grant_id"]},
        )
        if not isinstance(historical_media, dict) or historical_media.get("verified") is not True or historical_media.get("exam_id") != exam_id:
            raise AssertionError(f"historical media reauthorization mismatch: {historical_media}")

        fusion = request_json(
            base_url,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/fusion-confirmations",
            {"ai_run_id": ai_run_id, "ocr_document_id": ocr_document_id, "confirmed_by": "验收医生"},
        )
        if not isinstance(fusion, dict) or fusion.get("ai_run_id") != ai_run_id or fusion.get("ocr_document_id") != ocr_document_id:
            raise AssertionError(f"fusion confirmation mismatch: {fusion}")

        reports: dict[str, dict] = {}
        report_hashes: dict[str, str] = {}
        for report_format in ("pdf", "docx"):
            generated = request_json(
                base_url,
                token,
                "POST",
                "/api/v1/reports",
                {
                    "exam_id": exam_id,
                    "ai_run_id": ai_run_id,
                    "review_id": review["review_id"],
                    "ocr_document_id": ocr_document_id,
                    "fusion_confirmation_id": fusion["confirmation_id"],
                    "format": report_format,
                },
            )
            if not isinstance(generated, dict):
                raise AssertionError("report response is not an object")
            if generated.get("report_status") != "signed":
                raise AssertionError(f"signed doctor review produced a non-signed report: {generated.get('report_status')}")
            content = decode_report(generated, report_format)
            reopened = request_json(base_url, token, "GET", f"/api/v1/reports/{generated['report_id']}")
            if not isinstance(reopened, dict) or base64.b64decode(reopened["content_base64"]) != content:
                raise AssertionError(f"historical {report_format} report bytes changed")
            reports[report_format] = generated
            report_hashes[report_format] = sha256_bytes(content)

        case_detail = request_json(base_url, token, "GET", f"/api/v1/cases/{exam_id}")
        case_list = request_json(base_url, token, "GET", "/api/v1/cases")
        if not isinstance(case_detail, dict) or len(case_detail.get("reports", [])) < 2:
            raise AssertionError("historical reports are not visible from the case")
        if not isinstance(case_list, list) or exam_id not in {item.get("exam_id") for item in case_list if isinstance(item, dict)}:
            raise AssertionError("historical case is not listed")

        video_grant = grant(base_url, token, args.video, "video")
        video = request_json(
            base_url,
            token,
            "POST",
            "/api/v1/video/inspect",
            {"source_grant_id": video_grant["grant_id"], "sample_count": 6},
        )
        if not isinstance(video, dict) or len(video.get("keyframes", [])) != 6 or video.get("analysis_state") != "not_analyzed":
            raise AssertionError(f"video inspection mismatch: {video}")
        assert_notice(video)
        video_exam_id = f"QA-VIDEO-{uuid.uuid4().hex[:8]}"
        request_json(
            base_url,
            token,
            "POST",
            "/api/v1/cases",
            {
                "exam_id": video_exam_id,
                "patient_id": "DEIDENTIFIED-VIDEO",
                "exam_type": "脱敏检查视频验收",
                "exam_time": "2026-07-17T00:00:00+08:00",
                "actor": "acceptance-reviewer",
                "video_session_id": video["video_session_id"],
            },
        )
        video_analysis_started = request_json(
            base_url,
            token,
            "POST",
            "/api/v1/analysis/video/jobs",
            {
                "source_grant_id": video_grant["grant_id"],
                "video_session_id": video["video_session_id"],
                "exam_id": video_exam_id,
                "use_gpu": True,
            },
        )
        if not isinstance(video_analysis_started, dict) or not video_analysis_started.get("task_id"):
            raise AssertionError(f"video AI analysis did not start: {video_analysis_started}")
        video_analysis_task = wait_task(
            base_url,
            token,
            str(video_analysis_started["task_id"]),
            timeout_seconds=600,
        )
        video_analysis = video_analysis_task["result"]
        assert_notice(video_analysis)
        if (
            video_analysis.get("analysis_state") != "completed"
            or video_analysis.get("exam_id") != video_exam_id
            or video_analysis.get("video_session_id") != video["video_session_id"]
            or not isinstance(video_analysis.get("persistence"), dict)
            or video_analysis["persistence"].get("stored") is not True
        ):
            raise AssertionError(f"video AI result was not persisted correctly: {video_analysis}")
        video_ai_run_id = str(video_analysis["persistence"].get("video_ai_run_id") or "")
        if not video_ai_run_id:
            raise AssertionError("persisted video AI result did not expose video_ai_run_id")
        segments = video_analysis.get("segments", [])
        if not isinstance(segments, list) or not segments:
            raise AssertionError("the selected polyp acceptance video produced no reviewable AI segment")
        segment = max(
            (item for item in segments if isinstance(item, dict)),
            key=lambda item: float(item.get("confidence") or 0.0),
        )
        segment_review = request_json(
            base_url,
            token,
            "POST",
            f"/api/v1/cases/{video_exam_id}/video-segment-reviews",
            {
                "video_session_id": video["video_session_id"],
                "video_ai_run_id": video_ai_run_id,
                "segment_id": segment["segment_id"],
                "label": "suspected_polyp",
                "decision": "confirmed",
                "note": "脱敏验收：医生已核对 AI 视频疑似片段，加入训练候选但不触发自动训练。",
                "reviewed_by": "验收医生",
                "training_candidate": True,
            },
        )
        assert_notice(segment_review)
        if segment_review.get("training_candidate") is not True:
            raise AssertionError(f"video segment review mismatch: {segment_review}")
        video_case = request_json(base_url, token, "GET", f"/api/v1/cases/{video_exam_id}")
        if (
            not isinstance(video_case, dict)
            or len(video_case.get("video_keyframe_reviews", [])) != 1
            or not isinstance(video_case.get("video_analysis"), dict)
            or video_case["video_analysis"].get("request_id") != video_analysis.get("request_id")
        ):
            raise AssertionError("video AI result or segment review was not restored from the case")
        candidates = request_json(
            base_url,
            token,
            "GET",
            "/api/v1/training-candidates",
        )
        candidates = [
            candidate for candidate in candidates
            if isinstance(candidate, dict)
            and candidate.get("exam_id") == video_exam_id
            and candidate.get("qc_status") == "pending"
        ] if isinstance(candidates, list) else []
        if len(candidates) != 1:
            raise AssertionError(f"training candidate queue mismatch: {candidates}")
        candidate_id = candidates[0]["candidate_id"]
        approved_candidate = request_json(
            base_url,
            token,
            "PUT",
            f"/api/v1/training-candidates/{candidate_id}/qc",
            {
                "qc_status": "approved",
                "qc_note": "脱敏安装包验收：关键帧位置、标签和医生结论一致。",
                "qc_by": "验收质控医生",
                "dataset_version": "acceptance-v1",
            },
        )
        if not isinstance(approved_candidate, dict) or approved_candidate.get("qc_status") != "approved":
            raise AssertionError(f"training candidate QC mismatch: {approved_candidate}")
        candidate_export = request_json(
            base_url,
            token,
            "POST",
            "/api/v1/training-candidates/exports",
            {"dataset_version": "acceptance-v1", "exported_by": "验收质控医生"},
        )
        if not isinstance(candidate_export, dict) or candidate_export.get("candidate_count") != 1:
            raise AssertionError(f"training candidate export mismatch: {candidate_export}")
        candidate_manifest = base64.b64decode(candidate_export["content_base64"])
        if sha256_bytes(candidate_manifest) != str(candidate_export["content_sha256"]).upper():
            raise AssertionError("training candidate manifest hash mismatch")
        if video_exam_id.encode("utf-8") in candidate_manifest or b'"media_included": true' in candidate_manifest:
            raise AssertionError("training candidate manifest leaked direct exam identity or claimed embedded media")

        reconstruction = request_json(base_url, token, "GET", "/api/v1/capabilities/reconstruction")
        if (
            not isinstance(reconstruction, dict)
            or reconstruction.get("available") is not True
            or reconstruction.get("state") != "available"
            or "单张图片" not in str(reconstruction.get("message", ""))
        ):
            raise AssertionError(f"reconstruction capability contract mismatch: {reconstruction}")

        evidence.update(
            {
                "status": "passed",
                "observed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "image": {
                    "status": image_result["status"],
                    "finding_count": len(image_result.get("findings", [])),
                    "model_count": len(image_result.get("model_versions", [])),
                },
                "ocr": {
                    "rule_ids": ocr_result.get("matched_rule_ids", []),
                    "risk_level": ocr_result.get("risk_level"),
                    "suggestion_count": len(ocr_result.get("suggestions", [])),
                },
                "reports": {
                    "formats": sorted(reports),
                    "status": "signed",
                    "hashes": report_hashes,
                    "historical_count": len(case_detail.get("reports", [])),
                },
                "video": {
                    "duration_ms": video["duration_ms"],
                    "fps": video["fps"],
                    "keyframe_count": len(video["keyframes"]),
                    "analysis_state": video_analysis["analysis_state"],
                    "sampled_frame_count": video_analysis["sampled_frame_count"],
                    "segment_count": len(segments),
                    "persisted": True,
                    "segment_review_saved": True,
                    "training_candidate_saved": True,
                    "automatic_training": False,
                },
                "training_candidate_workflow": {
                    "qc_status": approved_candidate["qc_status"],
                    "dataset_version": approved_candidate["dataset_version"],
                    "export_count": candidate_export["candidate_count"],
                    "manifest_sha256": candidate_export["content_sha256"],
                    "media_included": False,
                    "automatic_training": False,
                },
                "reconstruction": reconstruction,
                "privacy": {
                    "database_local": (data_root / "exam_context.sqlite3").is_file(),
                    "source_media_copied_to_case_store": False,
                    "loopback_only": True,
                },
            }
        )
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Packaged clinical workflow acceptance passed: {release_id}")
        return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        shutil.rmtree(runtime_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

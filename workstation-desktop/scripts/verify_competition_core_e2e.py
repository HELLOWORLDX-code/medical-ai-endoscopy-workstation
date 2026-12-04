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
import zipfile


NOTICE = "\u0041\u0049\u7ed3\u679c\u4ec5\u4f9b\u533b\u751f\u590d\u6838\u53c2\u8003\uff0c\u4e0d\u4f5c\u4e3a\u72ec\u7acb\u8bca\u65ad\u7ed3\u8bba\u3002"


def api(base: str, token: str, method: str, path: str, body: dict | None = None) -> dict | list:
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(
        base + path,
        method=method,
        data=payload,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "X-Workstation-Token": token,
        },
    )
    try:
        with urlopen(request, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path}: HTTP {exc.code}: {detail}") from exc


def wait_job(base: str, token: str, task_id: str) -> dict:
    deadline = time.monotonic() + 360
    while time.monotonic() < deadline:
        job = api(base, token, "GET", f"/api/v1/analysis/jobs/{task_id}")
        if isinstance(job, dict) and job.get("state") in {"completed", "failed", "cancelled"}:
            if job.get("state") != "completed" or not isinstance(job.get("result"), dict):
                raise AssertionError(f"analysis failed: {job}")
            return job["result"]
        time.sleep(0.4)
    raise AssertionError(f"analysis timeout: {task_id}")


def grant(base: str, token: str, path: Path) -> str:
    result = api(base, token, "POST", "/api/v1/media/grants", {"source_path": str(path.resolve())})
    if not isinstance(result, dict) or not result.get("grant_id"):
        raise AssertionError(f"media grant failed: {result}")
    return str(result["grant_id"])


def analyze(base: str, token: str, route: str, grant_id: str, exam_id: str) -> dict:
    body = {"source_grant_id": grant_id, "exam_id": exam_id}
    if route == "image":
        body["use_gpu"] = True
    started = api(base, token, "POST", f"/api/v1/analysis/{route}/jobs", body)
    if not isinstance(started, dict) or not started.get("task_id"):
        raise AssertionError(f"analysis did not start: {started}")
    result = wait_job(base, token, str(started["task_id"]))
    if result.get("notice") != NOTICE:
        raise AssertionError("medical notice mismatch")
    persistence = result.get("persistence", {})
    if persistence.get("stored") is not True or persistence.get("exam_id") != exam_id:
        raise AssertionError(f"analysis persistence mismatch: {persistence}")
    return result


def report_bytes(payload: dict, expected_format: str) -> bytes:
    if payload.get("format") != expected_format or payload.get("report_status") != "signed":
        raise AssertionError(f"report state mismatch: {payload.get('format')} / {payload.get('report_status')}")
    content = base64.b64decode(payload["content_base64"], validate=True)
    digest = hashlib.sha256(content).hexdigest()
    if digest.lower() != str(payload["content_sha256"]).lower():
        raise AssertionError("report hash mismatch")
    preview = str(payload.get("preview_html", ""))
    for required in (NOTICE, "\u7535\u5b50\u7ed3\u80a0\u955c", "\u7591\u4f3c\u606f\u8089", "\u0041\u0049\u75c5\u4f8b\u4e13\u5c5e\u5efa\u8bae"):
        if required not in preview:
            raise AssertionError(f"report preview missing UTF-8 content: {required}")
    return content


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-folder", required=True, type=Path)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--report-image", required=True, type=Path)
    parser.add_argument("--evidence-root", required=True, type=Path)
    args = parser.parse_args()

    backend_folder = args.backend_folder.resolve()
    backend = backend_folder / "medical-ai-local-backend.exe"
    legacy_root = backend_folder / "_internal" / "EndoscopyAI_Software"
    for path in (backend, legacy_root, args.image.resolve(), args.report_image.resolve()):
        if not path.exists():
            raise AssertionError(f"required acceptance input missing: {path}")

    runtime = Path(tempfile.mkdtemp(prefix="competition-core-e2e-"))
    ready_file = runtime / "ready.json"
    data_root = runtime / "data"
    data_root.mkdir()
    token = uuid.uuid4().hex
    nonce = uuid.uuid4().hex
    env = os.environ.copy()
    env.update(
        {
            "WORKSTATION_API_TOKEN": token,
            "WORKSTATION_API_PORT": "0",
            "WORKSTATION_API_READY_FILE": str(ready_file),
            "WORKSTATION_API_READY_NONCE": nonce,
            "WORKSTATION_EXAM_DATABASE": str(data_root / "exam.sqlite3"),
            "ENDOSCOPY_AI_LEGACY_ROOT": str(legacy_root),
            "ENDOSCOPY_AI_APP_ROOT": str(legacy_root),
            "ENDOSCOPY_AI_DATA_DIR": str(data_root),
            "YOLO_AUTOINSTALL": "false",
            "YOLO_VERBOSE": "false",
        }
    )
    process = subprocess.Popen(
        [str(backend)],
        cwd=backend_folder,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        deadline = time.monotonic() + 45
        while not ready_file.is_file() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("packaged backend exited before ready")
            time.sleep(0.2)
        ready = json.loads(ready_file.read_text(encoding="utf-8-sig"))
        base = f"http://127.0.0.1:{ready['port']}"
        health = api(base, token, "GET", "/api/v1/health")
        if not isinstance(health, dict) or health.get("instance_nonce") != nonce:
            raise AssertionError("backend identity mismatch")

        exam_id = f"COMP-{uuid.uuid4().hex[:10].upper()}"
        patient_id = "\u8131\u654f\u60a3\u8005-\u65b0\u7586\u9a8c\u6536"
        exam_type = "\u7535\u5b50\u7ed3\u80a0\u955c"
        created = api(
            base,
            token,
            "POST",
            "/api/v1/cases",
            {
                "exam_id": exam_id,
                "patient_id": patient_id,
                "accession_number": "COMPETITION-UTF8",
                "exam_type": exam_type,
                "exam_time": "2026-07-24T10:00:00+08:00",
                "actor": "\u6bd4\u8d5b\u9a8c\u6536\u5458",
            },
        )
        if (
            not isinstance(created, dict)
            or created.get("exam_type") != exam_type
            or not created.get("patient_display_name")
        ):
            raise AssertionError(f"UTF-8 case creation failed: {created}")

        image_result = analyze(base, token, "image", grant(base, token, args.image), exam_id)
        ai_run_id = str(image_result["persistence"]["ai_run_id"])
        model_versions = image_result.get("model_versions", [])
        findings = image_result.get("findings", [])
        if len(model_versions) != 3 or not findings:
            raise AssertionError(f"three-model result incomplete: models={model_versions}, findings={len(findings)}")
        model_trace = {
            str(item.get("model", item.get("name", index))): item
            for index, item in enumerate(model_versions)
            if isinstance(item, dict)
        }
        if len(model_trace) != 3:
            raise AssertionError(f"three-model trace is not independently identifiable: {model_versions}")

        ocr_result = analyze(base, token, "report-ocr", grant(base, token, args.report_image), exam_id)
        ocr_document_id = str(ocr_result["persistence"]["ocr_document_id"])
        raw_text = str(ocr_result.get("raw_text", ""))
        structured = ocr_result.get("structured", {})
        if len(raw_text) < 60 or not isinstance(structured, dict) or len(structured) < 3:
            raise AssertionError(f"OCR result incomplete: text={len(raw_text)}, fields={structured}")

        prompt_text = "\n".join(
            [
                f"\u68c0\u67e5\u7c7b\u578b\uff1a{exam_type}",
                f"\u56fe\u50cf\u5019\u9009\u533a\uff1a{len(findings)}",
                f"\u6700\u9ad8\u7f6e\u4fe1\u5ea6\uff1a{max(float(item.get('confidence', 0)) for item in findings):.1%}",
                f"\u004f\u0043\u0052\u8bca\u65ad\uff1a{structured.get('diagnosis', '')}",
            ]
        )
        ai_text = (
            "\u0041\u0049\u75c5\u4f8b\u4e13\u5c5e\u5efa\u8bae\n"
            "\u672c\u5730\u4e09\u6a21\u578b\u63d0\u793a\u7591\u4f3c\u606f\u8089\u5019\u9009\u533a\uff0c"
            "\u5efa\u8bae\u533b\u751f\u9010\u533a\u590d\u6838\u8fb9\u754c\u3001\u8868\u9762\u7ed3\u6784\u4e0e\u539f\u59cb\u56fe\u50cf\u3002\n"
            "\u7ed3\u5408\u004f\u0043\u0052\u62a5\u544a\u6587\u5b57\u6838\u5bf9\u90e8\u4f4d\u3001\u6570\u91cf\u4e0e\u539f\u59cb\u8bca\u65ad\uff1b"
            "\u672a\u7ecf\u533b\u751f\u786e\u8ba4\u524d\u4e0d\u751f\u6210\u7528\u836f\u6216\u624b\u672f\u7ed3\u8bba\u3002"
        )
        prompt_hash = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
        output_hash = hashlib.sha256(ai_text.encode("utf-8")).hexdigest()
        draft = api(
            base,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/external-ai/drafts",
            {
                "ai_run_id": ai_run_id,
                "request_id": f"competition_{uuid.uuid4().hex}",
                "provider": "DeepSeek",
                "model": "deepseek-v4-flash",
                "purpose": "doctor_report_wording",
                "prompt_version": "competition-e2e-v1",
                "service_identity": "isolated-reviewed-transport",
                "input_sha256": prompt_hash,
                "input_text": prompt_text,
                "output_text": ai_text,
                "output_sha256": output_hash,
                "actor": "\u6bd4\u8d5b\u9a8c\u6536\u5458",
            },
        )
        draft_id = str(draft["draft_id"])
        adoption = api(
            base,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/external-ai-adoptions",
            {
                "ai_run_id": ai_run_id,
                "draft_id": draft_id,
                "decision": "quoted",
                "adopted_text_sha256": output_hash,
                "actor": "\u590d\u6838\u533b\u751f",
            },
        )
        if not isinstance(adoption, dict) or adoption.get("decision") != "quoted":
            raise AssertionError(f"AI adoption failed: {adoption}")

        conclusion = "\u56fe\u50cf\u0041\u0049\u63d0\u793a\u7591\u4f3c\u606f\u8089\u5019\u9009\u533a\uff0c\u7ed3\u5408\u004f\u0043\u0052\u62a5\u544a\u5185\u5bb9\uff0c\u672c\u6b21\u7ed3\u679c\u9700\u533b\u751f\u590d\u6838\u3002"
        review = api(
            base,
            token,
            "PUT",
            f"/api/v1/cases/{exam_id}/review",
            {
                "decision": "confirmed",
                "note": "\u5df2\u6838\u5bf9\u539f\u56fe\u3001\u6807\u6ce8\u56fe\u3001\u004f\u0043\u0052\u539f\u6587\u4e0e\u7ed3\u6784\u5316\u5b57\u6bb5\u3002",
                "reviewed_by": "\u590d\u6838\u533b\u751f",
                "ai_run_id": ai_run_id,
                "ocr_document_id": ocr_document_id,
                "conclusion": conclusion,
                "evidence": "\u672c\u5730\u4e09\u6a21\u578b\u56fe\u50cf\u8bc1\u636e\u3001\u004f\u0043\u0052\u62a5\u544a\u6587\u5b57\u4e0e\u533b\u751f\u590d\u6838\u3002",
                "doctor_result": "true_polyp",
                "external_ai_draft_ids": [draft_id],
                "structured_lesions": [
                    {
                        "count": 1,
                        "doctor_assessment": "\u533b\u751f\u590d\u6838\u786e\u8ba4\u8be5\u0041\u0049\u5019\u9009\u533a\u4e3a\u606f\u8089\uff1b\u90e8\u4f4d\u3001\u5c3a\u5bf8\u4e0e\u5f62\u6001\u672a\u83b7\u53ef\u9760\u4f9d\u636e\uff0c\u4fdd\u7559\u4e3a\u7a7a\u3002",
                    }
                ],
                "recommendations": [
                    "\u5efa\u8bae\u533b\u751f\u590d\u6838\u7591\u4f3c\u533a\u57df\u7684\u8fb9\u754c\u548c\u8868\u9762\u7279\u5f81\u3002",
                    "\u6839\u636e\u539f\u59cb\u62a5\u544a\u4e0e\u5fc5\u8981\u7684\u75c5\u7406\u7ed3\u679c\u51b3\u5b9a\u540e\u7eed\u5904\u7f6e\u3002",
                ],
                "disposition_advice": "\u4fdd\u7559\u539f\u59cb\u5f71\u50cf\u4e0e\u0041\u0049\u8bc1\u636e\uff0c\u7531\u533b\u751f\u5b8c\u6210\u6700\u7ec8\u7ed3\u8bba\u3002",
            },
        )
        signed = api(
            base,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/review/sign",
            {"ai_run_id": ai_run_id, "review_id": review["review_id"], "signer": "\u590d\u6838\u533b\u751f"},
        )
        if not isinstance(signed, dict) or signed.get("sign_status") != "signed":
            raise AssertionError(f"review signing failed: {signed}")

        fusion = api(
            base,
            token,
            "POST",
            f"/api/v1/cases/{exam_id}/fusion-confirmations",
            {
                "ai_run_id": ai_run_id,
                "ocr_document_id": ocr_document_id,
                "confirmed_by": "\u590d\u6838\u533b\u751f",
            },
        )
        output = args.evidence_root.resolve() / exam_id
        output.mkdir(parents=True, exist_ok=True)
        report_evidence: dict[str, object] = {}
        for fmt in ("json", "html", "pdf", "docx"):
            generated = api(
                base,
                token,
                "POST",
                "/api/v1/reports",
                {
                    "exam_id": exam_id,
                    "ai_run_id": ai_run_id,
                    "review_id": signed["review_id"],
                    "ocr_document_id": ocr_document_id,
                    "fusion_confirmation_id": fusion["confirmation_id"],
                    "external_ai_draft_id": draft_id,
                    "format": fmt,
                },
            )
            if not isinstance(generated, dict):
                raise AssertionError("report response is not an object")
            content = report_bytes(generated, fmt)
            artifact = output / str(generated["file_name"])
            artifact.write_bytes(content)
            if fmt == "json":
                parsed = json.loads(content.decode("utf-8"))
                if not parsed.get("ocr_structured_fields") or not parsed["clinical_review"].get("external_ai_assistance"):
                    raise AssertionError("JSON report omitted OCR or adopted AI assistance")
            if fmt == "docx":
                with zipfile.ZipFile(artifact) as package:
                    document_xml = package.read("word/document.xml").decode("utf-8")
                if "\u0041\u0049\u75c5\u4f8b\u4e13\u5c5e\u5efa\u8bae" not in document_xml:
                    raise AssertionError("DOCX omitted adopted AI assistance")
            report_evidence[fmt] = {
                "file": str(artifact),
                "sha256": hashlib.sha256(content).hexdigest(),
                "bytes": len(content),
            }

        evidence = {
            "status": "passed",
            "exam_id": exam_id,
            "utf8_case": {"patient_id": patient_id, "exam_type": exam_type, "conclusion": conclusion},
            "three_model_trace": model_trace,
            "finding_count": len(findings),
            "ocr": {
                "document_id": ocr_document_id,
                "raw_text_length": len(raw_text),
                "structured_fields": structured,
                "matched_rule_ids": ocr_result.get("matched_rule_ids", []),
            },
            "external_ai": {
                "draft_id": draft_id,
                "provider": draft.get("provider"),
                "model": draft.get("model"),
                "adoption_id": adoption.get("adoption_id"),
                "decision": adoption.get("decision"),
            },
            "doctor_review": {"review_id": signed["review_id"], "status": signed["sign_status"]},
            "reports": report_evidence,
            "notice": NOTICE,
        }
        (output / "competition-core-e2e.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(json.dumps({"status": "passed", "exam_id": exam_id, "evidence": str(output)}, ensure_ascii=True))
        return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        shutil.rmtree(runtime, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

"""Lazy, read-through adapter for the preserved Python business layer.

Importing this module does not load YOLO, PaddleOCR or SQLite. Calls import the
old modules only when their corresponding local API endpoint is invoked.
"""

from __future__ import annotations

from contextlib import nullcontext
from functools import lru_cache
import importlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any, Callable

from .public_errors import public_message, redact_local_paths


WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEGACY_ROOT = WORKSPACE_ROOT / "EndoscopyAI_Software"
MEDICAL_NOTICE = "AI结果仅供医生复核参考，不作为独立诊断结论。"


class LegacyBridgeError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def legacy_root() -> Path:
    """Resolve the preserved business tree without coupling it to the UI shell.

    The desktop bundle passes ``ENDOSCOPY_AI_LEGACY_ROOT`` for its packaged
    onedir resources. Source development keeps the original workspace path.
    """

    configured = os.environ.get("ENDOSCOPY_AI_LEGACY_ROOT")
    return Path(configured).expanduser() if configured else DEFAULT_LEGACY_ROOT


def _ensure_legacy_root() -> Path:
    root = legacy_root()
    if not root.is_dir():
        raise LegacyBridgeError("BACKEND_OFFLINE", "未找到保留的 Python 业务目录。")
    root_text = str(root)
    if root_text not in sys.path:
        sys.path.insert(0, root_text)
    return root


@lru_cache(maxsize=8)
def _module(name: str) -> Any:
    _ensure_legacy_root()
    try:
        return importlib.import_module(f"core.{name}")
    except Exception as exc:
        raise LegacyBridgeError(
            "BACKEND_OFFLINE",
            public_message(f"无法加载本地业务模块 {name}：{exc}"),
        ) from exc


def model_status() -> dict[str, Any]:
    """Read dependency/model readiness without calling ``load_models_once``."""

    manager = _module("model_manager")
    return dict(manager.runtime_status())


def ocr_status() -> dict[str, Any]:
    engine = _module("ocr_engine")
    return dict(engine.ocr_runtime_status())


@lru_cache(maxsize=2)
def _exam_store_for_database(database_path: str) -> Any:
    store_module = _module("exam_store")
    return store_module.ExamStore(database_path)


def exam_store() -> Any:
    """Open the preserved local SQLite store only when a case API needs it.

    The Tauri launcher may point ``WORKSTATION_EXAM_DATABASE`` to the
    application-data directory.  During migration, the existing local exam
    database remains the default so the PyQt version stays fully compatible.
    """

    configured = os.environ.get("WORKSTATION_EXAM_DATABASE")
    database = Path(configured).expanduser() if configured else legacy_root() / "exam_context.sqlite3"
    return _exam_store_for_database(str(database.resolve()))


def task_artifact_root(request_id: str) -> Path:
    """Create a cancellable, local-only artifact root for one AI/OCR task."""

    if not re.fullmatch(r"[a-f0-9]{16,64}", request_id):
        raise LegacyBridgeError("INVALID_REQUEST", "本地任务标识无效。")
    configured = os.environ.get("ENDOSCOPY_AI_DATA_DIR")
    base = (Path(configured).expanduser() if configured else legacy_root()).resolve() / "task-artifacts"
    root = (base / request_id).resolve()
    if not root.is_relative_to(base.resolve()):
        raise LegacyBridgeError("INVALID_REQUEST", "本地任务目录校验失败。")
    root.mkdir(parents=True, exist_ok=True)
    return root


def discard_task_artifacts(root: Path) -> None:
    """Remove only an explicitly created task workspace, idempotently."""

    configured = os.environ.get("ENDOSCOPY_AI_DATA_DIR")
    base = (Path(configured).expanduser() if configured else legacy_root()).resolve() / "task-artifacts"
    resolved = root.resolve()
    if not resolved.is_relative_to(base.resolve()):
        raise LegacyBridgeError("INVALID_REQUEST", "拒绝清理非任务目录。")
    if not resolved.exists():
        return
    shutil.rmtree(resolved, ignore_errors=False)


def analyze_image(
    source_path: str,
    *,
    use_gpu: bool = True,
    artifact_root: Path | None = None,
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    engine = _module("inference_engine")
    guard = _module("safety_guard")
    scope = guard.scoped_data_root(artifact_root) if artifact_root else nullcontext()
    with scope:
        result = dict(
            engine.analyze_image(
                source_path,
                use_gpu=use_gpu,
                progress_callback=progress_callback,
            )
        )
    if result.get("error"):
        raise LegacyBridgeError(
            "MODEL_NOT_READY",
            public_message(guard.redact_local_paths(str(result["error"]))),
            retryable=True,
        )
    return result


def analyze_geometry_frame(frame: Any, *, use_gpu: bool = True) -> dict[str, Any]:
    """Use the preserved V24 ensemble for an explicit geometry screen.

    This is intentionally separate from ordinary image analysis because a
    video reconstruction should not silently invoke three models per frame.
    """
    engine = _module("inference_engine")
    try:
        return dict(engine.analyze_geometry_frame(frame, use_gpu=use_gpu))
    except Exception as exc:
        raise LegacyBridgeError(
            "GEOMETRY_SCREEN_NOT_READY",
            public_message(str(exc)),
            retryable=True,
        ) from exc


def recognize_report(source_path: str, *, artifact_root: Path | None = None) -> dict[str, Any]:
    engine = _module("ocr_engine")
    guard = _module("safety_guard")
    scope = guard.scoped_data_root(artifact_root) if artifact_root else nullcontext()
    with scope:
        result = dict(engine.analyze_report(source_path))
    if result.get("error"):
        raise LegacyBridgeError(
            "OCR_NOT_READY",
            public_message(guard.redact_local_paths(str(result["error"]))),
            retryable=True,
        )
    result["source_mode"] = "recognize"
    result["manual_corrected"] = False
    return result


def reanalyze_text(
    corrected_text: str,
    *,
    source_path: str,
    artifact_root: Path | None = None,
) -> dict[str, Any]:
    engine = _module("ocr_engine")
    guard = _module("safety_guard")
    scope = guard.scoped_data_root(artifact_root) if artifact_root else nullcontext()
    with scope:
        result = dict(engine.reanalyze_text(corrected_text, source=source_path))
    if result.get("error"):
        raise LegacyBridgeError(
            "OCR_NOT_READY",
            public_message(guard.redact_local_paths(str(result["error"]))),
            retryable=True,
        )
    result["source_mode"] = "reanalyze"
    result["manual_corrected"] = True
    return result


def analyze_report(source_path: str, *, artifact_root: Path | None = None) -> dict[str, Any]:
    """Compatibility entry point for file OCR; text reanalysis is explicit."""

    return recognize_report(source_path, artifact_root=artifact_root)


def generate_clinical_report(
    output_dir: Path,
    exam_info: dict[str, Any],
    media_evidence: list[dict[str, Any]],
    ai_evidence: dict[str, Any],
    ocr_fields: dict[str, Any],
    doctor_review: dict[str, Any],
) -> dict[str, Any]:
    """Delegate report rendering to the preserved, audit-oriented report module."""

    renderer = _module("clinical_report")
    try:
        return dict(
            renderer.generate_clinical_report(
                output_dir,
                exam_info,
                media_evidence,
                ai_evidence,
                ocr_fields,
                doctor_review,
            )
        )
    except Exception as exc:
        raise LegacyBridgeError(
            "REPORT_GENERATION_FAILED",
            public_message(exc, "正式复核报告生成失败，请核对病例资料后重试。"),
            retryable=True,
        ) from exc


def normalize_image_result(result: dict[str, Any], request_id: str, source_path: str, exam_id: str | None) -> dict[str, Any]:
    clean = lambda value: redact_local_paths(value)

    raw_status = str(result.get("presentation_status") or result.get("status") or "").upper()
    if raw_status == "NO_CLEAR_FINDING":
        public_status = "no_clear_finding"
    elif raw_status == "QUALITY_INSUFFICIENT":
        public_status = "quality_insufficient"
    else:
        public_status = "completed"

    def risk_level(value: object) -> str:
        text = str(value or "")
        normalized = text.upper()
        if "高" in text or "HIGH" in normalized:
            return "high"
        if "中" in text or "重点" in text or "补充" in text or "MEDIUM" in normalized or "REVIEW" in normalized:
            return "review"
        return "low"

    findings: list[dict[str, Any]] = []
    raw_findings = [] if public_status == "quality_insufficient" else (result.get("findings") or [])
    for index, item in enumerate(raw_findings, start=1):
        if not isinstance(item, dict):
            raise LegacyBridgeError("UNSUPPORTED_MODEL_OUTPUT", "模型返回了无法识别的发现格式，本次结果未展示。")
        class_name = str(item.get("class_name") or "").strip().lower()
        legacy_label = str(item.get("label") or "").strip()
        if not class_name and re.search(r"息肉|polyp", legacy_label, re.IGNORECASE):
            class_name = "polyp"
        elif not class_name and re.search(r"残渣|泡沫|遮挡|residue|debris|obstruction", legacy_label, re.IGNORECASE):
            class_name = "residue"
        label = {
            "polyp": "疑似息肉区域",
            "residue": "残渣、泡沫或遮挡区域",
        }.get(class_name)
        if label is None:
            raise LegacyBridgeError(
                "UNSUPPORTED_MODEL_OUTPUT",
                "模型返回了当前工作站未支持的类别，本次结果已停止展示，请查看日志。",
            )
        normalized = item.get("normalized_box") if isinstance(item, dict) else None
        box = None
        if isinstance(normalized, dict) and {"x", "y", "w", "h"}.issubset(normalized):
            try:
                center_x, center_y = float(normalized["x"]), float(normalized["y"])
                width, height = float(normalized["w"]), float(normalized["h"])
                if all(math.isfinite(value) for value in (center_x, center_y, width, height)):
                    # V24 emits normalized centre-based xywh; the front-end uses
                    # normalized top-left xywh for deterministic overlays.
                    width = max(0.0, min(1.0, width))
                    height = max(0.0, min(1.0, height))
                    if width > 0.0 and height > 0.0:
                        box = {
                            "x": max(0.0, min(1.0 - width, center_x - width / 2)),
                            "y": max(0.0, min(1.0 - height, center_y - height / 2)),
                            "width": width,
                            "height": height,
                        }
            except (TypeError, ValueError, OverflowError):
                box = None
        findings.append(
            {
                "finding_id": f"finding-{index}",
                "label": label,
                "confidence": max(0.0, min(1.0, float(item.get("model_trigger_score") or item.get("confidence") or 0.0))),
                "risk_level": risk_level(item.get("trigger_level") or result.get("risk_level")),
                "box": box,
                "source_models": [clean(value) for value in (item.get("evidence_models") or [])],
                "evidence": clean(item.get("reason") or "") or None,
            }
        )

    fingerprint = result.get("runtime_fingerprint") or {}
    models = []
    for name, details in (fingerprint.get("models") or {}).items():
        models.append({"name": clean(name), "version": clean(name), "ready": True, "device": "cuda" if "CUDA" in str(result.get("device")) else "cpu"})
    if not models:
        for name in (result.get("model_execution") or {}).get("models") or []:
            models.append({"name": clean(name), "version": clean(name), "ready": True, "device": "cuda" if "CUDA" in str(result.get("device")) else "cpu"})

    return {
        "request_id": request_id,
        "exam_id": exam_id,
        "status": public_status,
        "findings": findings,
        "model_versions": models,
        # The public API uses one stable safety contract even when a preserved
        # legacy model returns an older disclaimer variant.
        "notice": MEDICAL_NOTICE,
    }


@lru_cache(maxsize=1)
def _rule_name_to_id() -> dict[str, str]:
    candidates = (
        legacy_root().parent / "rules" / "endoscopy_rules.json",
        WORKSPACE_ROOT / "rules" / "endoscopy_rules.json",
    )
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            mapping = {
                str(rule["name"]).strip(): str(rule["id"]).strip()
                for rule in payload.get("rules", [])
                if rule.get("name") and rule.get("id")
            }
            if mapping:
                return mapping
        except (OSError, ValueError, TypeError):
            continue
    return {}


def _matched_rule_ids(matched_rules: list[object]) -> list[str]:
    mapping = _rule_name_to_id()
    ids: list[str] = []
    for value in matched_rules:
        display = str(value or "").strip()
        for name, rule_id in mapping.items():
            if display == name or display.startswith(f"{name}（") or display.startswith(f"{name}("):
                if rule_id not in ids:
                    ids.append(rule_id)
                break
    return ids


def _redact_contract_value(value: Any) -> Any:
    """Redact text recursively without flattening structured medical evidence."""

    if isinstance(value, dict):
        return {str(key): _redact_contract_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_contract_value(item) for item in value]
    if isinstance(value, str):
        return redact_local_paths(value)
    return value


def _hp_status(value: object) -> str:
    """Classify only explicit HP wording; ambiguous wording stays uncertain."""

    text = re.sub(r"\s+", "", str(value or "")).lower()
    if not text:
        return "not_reported"
    if any(marker in text for marker in ("疑似", "可疑", "待定", "不明确", "不确定", "可能")):
        return "uncertain"
    if any(marker in text for marker in ("阴性", "(-)", "（-）", "negative", "未检出", "未查出")):
        return "negative"
    if any(marker in text for marker in ("阳性", "(+)", "（+）", "positive", "检出")):
        return "positive"
    return "uncertain"


def _pathology_status(result: dict[str, Any]) -> str | None:
    allowed = {"benign", "low_grade", "high_grade", "malignant", "pending", "indeterminate", "none"}
    risk_profile = result.get("risk_profile")
    status = risk_profile.get("pathology_status") if isinstance(risk_profile, dict) else None
    facts = [fact for fact in (result.get("clinical_facts") or []) if isinstance(fact, dict)]
    positive_statuses = {
        fact.get("pathology_status")
        for fact in facts
        if fact.get("polarity") == "positive"
    }
    for candidate in ("malignant", "high_grade", "low_grade", "benign", "pending", "indeterminate", "none"):
        if candidate in positive_statuses:
            return candidate
    if status in {"pending", "none"}:
        return str(status)
    if status in allowed and not facts:
        return str(status)
    if facts:
        return "none"
    return None


def _text_confidence(result: dict[str, Any]) -> float | None:
    for key in ("text_confidence", "ocr_confidence", "average_confidence"):
        try:
            value = float(result.get(key))
        except (TypeError, ValueError):
            continue
        if 0 <= value <= 1:
            return value
    return None


def _normalized_ocr_pages(result: dict[str, Any]) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    for raw_page in (result.get("ocr_pages") or [])[:20]:
        if not isinstance(raw_page, dict):
            continue
        try:
            page_number = int(raw_page.get("page_number") or 0)
        except (TypeError, ValueError):
            continue
        if page_number < 1 or page_number > 20:
            continue
        source = str(raw_page.get("source") or "").strip()
        if source not in {"paddleocr", "text_layer"}:
            continue
        lines: list[dict[str, Any]] = []
        for raw_line in (raw_page.get("lines") or [])[:1000]:
            if not isinstance(raw_line, dict):
                continue
            text = redact_local_paths(raw_line.get("text") or "")
            if not text:
                continue
            confidence = raw_line.get("confidence")
            try:
                confidence = float(confidence) if confidence is not None else None
            except (TypeError, ValueError):
                confidence = None
            if confidence is not None and not 0 <= confidence <= 1:
                confidence = None
            box = []
            for value in raw_line.get("box") or []:
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(numeric):
                    box.append(numeric)
            lines.append({"text": text, "confidence": confidence, "box": box[:16]})
        pages.append({
            "page_number": page_number,
            "source": source,
            "text": redact_local_paths(raw_page.get("text") or ""),
            "lines": lines,
            "preprocessing": _redact_contract_value(raw_page.get("preprocessing") or {}),
        })
    return pages


def _normalized_field_confidence(result: dict[str, Any]) -> dict[str, float | None]:
    normalized: dict[str, float | None] = {}
    for key, raw_value in (result.get("field_confidence") or {}).items():
        try:
            value = float(raw_value) if raw_value is not None else None
        except (TypeError, ValueError):
            value = None
        normalized[str(key)] = value if value is not None and 0 <= value <= 1 else None
    return normalized


def normalize_ocr_result(result: dict[str, Any], request_id: str, source_path: str) -> dict[str, Any]:
    fields = result.get("fields") or {}
    matched_rules = list(result.get("matched_rules") or sorted((result.get("extracted_terms") or {}).keys()))
    clean = lambda value: redact_local_paths(value) or None
    raw_source_mode = str(result.get("source_mode") or "").strip().lower()
    source_mode = (
        raw_source_mode
        if raw_source_mode in {"recognize", "reanalyze"}
        else "reanalyze"
        if result.get("manual_corrected") is True
        else "recognize"
    )
    risk_text = str(result.get("risk_level") or "")
    if "高" in risk_text:
        risk = "high"
    elif "低" in risk_text or "常规" in risk_text:
        risk = "low"
    elif "中" in risk_text or "建议" in risk_text or "重点" in risk_text or "复核" in risk_text:
        risk = "review"
    else:
        risk = None
    return {
        "request_id": request_id,
        "raw_text": redact_local_paths(result.get("raw_text") or ""),
        "source_mode": source_mode,
        "manual_corrected": source_mode == "reanalyze",
        "text_confidence": _text_confidence(result),
        "field_confidence": _normalized_field_confidence(result),
        "ocr_pages": _normalized_ocr_pages(result),
        "confidence_gate": _redact_contract_value(result.get("confidence_gate") or {}),
        "structured": {
            "patient_name": clean(fields.get("姓名")),
            "age": clean(fields.get("年龄")),
            "exam_type": clean(fields.get("检查项目") or fields.get("检查部位")),
            "findings_text": clean(fields.get("检查所见")),
            "diagnosis_text": clean(fields.get("诊断意见")),
            "pathology_result": clean(fields.get("病理结果")),
            "hp_result": clean(fields.get("HP结果")),
            "original_recommendation": clean(fields.get("原始建议") or fields.get("医嘱建议")),
        },
        "matched_rules": [
            redact_local_paths(value)
            for value in matched_rules
            if redact_local_paths(value)
        ],
        "matched_rule_ids": _matched_rule_ids(matched_rules),
        "clinical_facts_schema_version": clean(result.get("clinical_facts_schema_version")),
        "clinical_facts": _redact_contract_value(result.get("clinical_facts") or []),
        "negated_terms": _redact_contract_value(result.get("negated_terms") or {}),
        "uncertain_terms": _redact_contract_value(result.get("uncertain_terms") or {}),
        "scene_id": clean(result.get("scene_id")),
        "risk_profile": _redact_contract_value(result.get("risk_profile") or {}),
        "case_evidence": _redact_contract_value(result.get("case_evidence") or {}),
        "advice_sections": _redact_contract_value(result.get("advice_sections") or {}),
        "rules_version": clean(result.get("rules_version")),
        "pathology_status": _pathology_status(result),
        "hp_status": _hp_status(fields.get("HP结果")),
        "risk_level": risk,
        "suggestions": [
            redact_local_paths(value)
            for value in (result.get("report_suggestion") or [])
            if redact_local_paths(value)
        ],
        "notice": MEDICAL_NOTICE,
    }

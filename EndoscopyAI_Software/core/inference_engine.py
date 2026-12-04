from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import shutil
import tempfile
import threading
from typing import Any, Callable

from . import model_manager
from .report_generator import (
    summary_row,
    write_index_html,
    write_json,
    write_single_report,
    write_summary_csv,
)
from .rule_engine import (
    advice_for_status,
    status_risk_level,
    status_risk_notice,
    status_title,
)
from .safety_guard import (
    DISCLAIMER,
    assess_image_quality,
    app_root,
    data_root,
    log_exception,
    safe_error_result,
    validate_image_path,
)


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
_INFERENCE_LOCK = threading.Lock()
_POLYP_STATUSES = {
    "HIGH_PRIORITY_POLYP",
    "MEDIUM_PRIORITY_POLYP",
    "POLYP_REVIEW",
    "LIKELY_FALSE_POSITIVE",
}
_RESIDUE_STATUSES = {"RESIDUE_HIGH", "CLEANLINESS_REVIEW"}
_REVIEW_PRIORITIES = {
    "HIGH_PRIORITY_POLYP": "高优先复核",
    "MEDIUM_PRIORITY_POLYP": "中优先复核",
    "POLYP_REVIEW": "补充复核",
    "LIKELY_FALSE_POSITIVE": "快速人工扫查",
    "RESIDUE_HIGH": "清洁度重点复核",
    "CLEANLINESS_REVIEW": "清洁度复核",
    "NO_CLEAR_FINDING": "常规医生复核",
    "QUALITY_INSUFFICIENT": "不可判读",
}


@lru_cache(maxsize=16)
def _file_sha256_cached(path_text: str) -> str:
    source = Path(path_text)
    if not source.is_file():
        return ""
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


@lru_cache(maxsize=1)
def _runtime_fingerprint() -> dict[str, Any]:
    models = {}
    for key, path in model_manager.model_paths().items():
        models[key] = {
            "path": str(path),
            "sha256": _file_sha256_cached(str(path)),
        }
    runtime_script = app_root() / "scripts" / "endoscopy_v24_ensemble_runtime.py"
    threshold_config = app_root() / "configs" / "threshold_config.json"
    return {
        "models": models,
        "runtime_script": {
            "path": str(runtime_script),
            "sha256": _file_sha256_cached(str(runtime_script)),
        },
        "threshold_config": {
            "path": str(threshold_config),
            "sha256": _file_sha256_cached(str(threshold_config)),
        },
    }


def _safe_stem(path: Path) -> str:
    value = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", path.stem, flags=re.UNICODE).strip("._")
    return value[:72] or "endoscopy_image"


def create_run_dir(prefix: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    root = data_root() / "outputs" / "runs" / f"run_{stamp}_{prefix}"
    for child in ("input", "annotated", "json", "csv", "reports"):
        (root / child).mkdir(parents=True, exist_ok=True)
    return root


def _copy_input(image_path: Path, run_dir: Path, index: int) -> Path:
    digest = hashlib.sha1(str(image_path).encode("utf-8")).hexdigest()[:8]
    target = run_dir / "input" / f"{index:05d}_{digest}_{image_path.name}"
    shutil.copy2(image_path, target)
    return target


def _pixel_box(runtime: Any, item: dict[str, Any], shape: tuple[int, ...]) -> list[int]:
    height, width = shape[:2]
    try:
        return [int(value) for value in runtime.box_to_pixel(item["box"], width, height)]
    except Exception:
        return []


def _finding(runtime: Any, item: dict[str, Any], shape: tuple[int, ...]) -> dict[str, Any]:
    class_name = str(item.get("class_name", ""))
    confidence_level = str(item.get("confidence_level", ""))
    label_map = {"polyp": "疑似息肉", "residue": "残渣/泡沫/遮挡"}
    level_map = {
        "high": "高优先触发",
        "medium": "中优先触发",
        "review_only": "专科模型补充触发",
        "low_review": "低优先触发",
        "likely_false_positive": "疑似假阳性干扰",
    }
    return {
        "label": label_map.get(class_name, class_name or "复核区域"),
        "class_name": class_name,
        "model_trigger_score": round(float(item.get("final_conf", 0.0)), 6),
        "trigger_level": level_map.get(confidence_level, confidence_level or "待复核"),
        "confidence_level": confidence_level,
        "box": _pixel_box(runtime, item, shape),
        "normalized_box": item.get("box", {}),
        "evidence_models": list(item.get("evidence_models") or []),
        "reason": str(item.get("reason", "")),
        "fp_penalty": item.get("fp_penalty"),
        "fp_filter_reasons": list(item.get("fp_filter_reasons") or []),
        "disclaimer": DISCLAIMER,
    }


def _primary_class(status: str) -> str | None:
    if status in _POLYP_STATUSES:
        return "polyp"
    if status in _RESIDUE_STATUSES:
        return "residue"
    return None


def _class_scores(findings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    labels = {"polyp": "息肉", "residue": "残渣/遮挡"}
    scores: dict[str, dict[str, Any]] = {}
    for class_name, label in labels.items():
        matching = [
            float(item["model_trigger_score"])
            for item in findings
            if item.get("class_name") == class_name
        ]
        scores[class_name] = {
            "label": label,
            "model_trigger_score": round(max(matching), 6) if matching else None,
            "available": bool(matching),
            "finding_count": len(matching),
        }
    return scores


def _score_contract(
    findings: list[dict[str, Any]], status: str
) -> tuple[str | None, float | None, dict[str, dict[str, Any]]]:
    class_scores = _class_scores(findings)
    primary_class = _primary_class(status)
    primary_score = (
        class_scores[primary_class]["model_trigger_score"] if primary_class else None
    )
    return primary_class, primary_score, class_scores


def _quality_insufficient_result(
    image: Path,
    work_image: Path,
    quality: dict[str, Any],
    run_dir: Path,
    index: int,
    stem: str,
    imgsz: int,
) -> dict[str, Any]:
    status = "QUALITY_INSUFFICIENT"
    output_base = f"{index:05d}_{status}_{stem}"
    json_path = run_dir / "json" / f"{output_base}.json"
    report_path = run_dir / "reports" / f"{output_base}.html"
    result: dict[str, Any] = {
        "schema_version": "1.1",
        "image": str(image),
        "input_copy": str(work_image),
        "status": status,
        "v24_status": "NOT_RUN_QUALITY_GATE",
        "presentation_status": status,
        "status_title": "不可判读",
        "review_priority": "不可判读",
        "risk_level": "无法可靠分析",
        "risk_notice": "质量门控已在模型加载和推理前终止本次分析。",
        "primary_class": None,
        "model_trigger_score": None,
        "model_trigger_score_available": False,
        "score_scope": "",
        "score_verified": False,
        "score_note": "本次未执行模型，未生成模型触发分数。",
        "class_scores": _class_scores([]),
        "fused_results": [],
        "findings": [],
        "secondary_statuses": [],
        "advice": [
            "当前图像质量严重不足，本次结果不可判读。",
            "请重新上传清晰内镜原图，或从完整检查视频中选择无遮挡的代表帧。",
            DISCLAIMER,
        ],
        "raw_predictions": {},
        "model_execution": {
            "attempted": False,
            "reason": "quality_gate_insufficient",
            "models": [],
        },
        "annotated_image": "",
        "json_path": str(json_path),
        "report_path": str(report_path),
        "run_dir": str(run_dir),
        "device": "未调用模型",
        "imgsz": int(imgsz),
        "quality": quality,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "disclaimer": DISCLAIMER,
        "error": "",
    }
    write_single_report(result, report_path)
    write_json(result, json_path)
    return result


def iter_image_files(folder: str | Path) -> list[Path]:
    root = Path(folder)
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    )


def _persist_error(result: dict[str, Any], run_dir: Path, index: int, stem: str) -> dict[str, Any]:
    json_path = run_dir / "json" / f"{index:05d}_ERROR_{stem}.json"
    report_path = run_dir / "reports" / f"{index:05d}_ERROR_{stem}.html"
    result.update(
        run_dir=str(run_dir),
        json_path=str(json_path),
        report_path=str(report_path),
        created_at=datetime.now().isoformat(timespec="seconds"),
    )
    write_single_report(result, report_path)
    write_json(result, json_path)
    return result


def _secondary_statuses(fused: list[dict[str, Any]], primary_status: str) -> list[str]:
    statuses: list[str] = []
    if any(
        item.get("class_name") == "residue" and item.get("confidence_level") == "high"
        for item in fused
    ) and primary_status != "RESIDUE_HIGH":
        statuses.append("RESIDUE_HIGH")
    elif any(item.get("class_name") == "residue" for item in fused) and primary_status not in {
        "RESIDUE_HIGH",
        "CLEANLINESS_REVIEW",
    }:
        statuses.append("CLEANLINESS_REVIEW")
    return statuses


def _combined_advice(statuses: list[str]) -> list[str]:
    advice: list[str] = []
    for status in statuses:
        for item in advice_for_status(status):
            if item != DISCLAIMER and item not in advice:
                advice.append(item)
    advice.append(DISCLAIMER)
    return advice


def analyze_image(
    image_path: str | Path,
    *,
    use_gpu: bool = True,
    imgsz: int = 768,
    run_dir: Path | None = None,
    index: int = 1,
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    def report_progress(progress: int, message: str) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback(progress, message)
        except Exception:
            # Progress is a presentation aid. It must never alter the
            # preserved V24 inference and fusion result.
            return

    image = Path(image_path).expanduser().resolve()
    run_dir = run_dir or create_run_dir("single")
    stem = _safe_stem(image)
    valid, reason = validate_image_path(image)
    if not valid:
        return _persist_error(
            safe_error_result(image, reason, "ERROR_UNREADABLE"), run_dir, index, stem
        )
    try:
        report_progress(30, "正在进行图像质量核验。")
        quality = assess_image_quality(image)
        work_image = _copy_input(image, run_dir, index)
        if str(quality.get("level")) == "insufficient" or not quality.get(
            "is_usable", True
        ):
            return _quality_insufficient_result(
                image, work_image, quality, run_dir, index, stem, imgsz
            )

        report_progress(42, "正在加载或复用本地三模型。")
        import cv2

        # V24 uses OpenCV's narrow Windows file API. Keep its model/fusion logic
        # unchanged, but run its file I/O through an ASCII-only scratch path so
        # installed Chinese data directories cannot make cv2.imread return None.
        with tempfile.TemporaryDirectory(prefix="endoscopy_ai_runtime_") as scratch_text:
            scratch = Path(scratch_text)
            runtime_input = scratch / f"input{work_image.suffix.lower() or '.jpg'}"
            shutil.copy2(work_image, runtime_input)
            image_data = cv2.imread(str(runtime_input))
            if image_data is None:
                return _persist_error(
                    safe_error_result(image, "OpenCV 无法读取图片。", "ERROR_UNREADABLE"),
                    run_dir,
                    index,
                    stem,
                )

            bundle = model_manager.load_models_once()
            runtime = bundle["runtime"]
            device = model_manager.select_device(use_gpu)
            with _INFERENCE_LOCK:
                report_progress(52, "主模型正在识别疑似息肉与残渣。")
                current = runtime.predict_one(
                    bundle["current_best"], "current_best", runtime_input, device, int(imgsz)
                )
                report_progress(66, "息肉专用模型正在交叉复核。")
                polyp = runtime.predict_one(
                    bundle["polyp_specialist_v23"],
                    "polyp_specialist_v23",
                    runtime_input,
                    device,
                    int(imgsz),
                )
                report_progress(79, "残渣与遮挡模型正在评估清洁度影响。")
                residue = runtime.predict_one(
                    bundle["v15_residue_specialist"],
                    "v15_residue_specialist",
                    runtime_input,
                    device,
                    int(imgsz),
                )
                report_progress(87, "正在融合三模型证据并生成标注图。")
                fused = runtime.fuse_results(image_data, current, polyp, residue)
                status = str(runtime.case_status(fused))
                output_base = f"{index:05d}_{status}_{stem}"
                annotated = run_dir / "annotated" / f"{output_base}.jpg"
                runtime_annotated = scratch / "annotated.jpg"
                if not runtime.draw_results(runtime_input, fused, status, runtime_annotated):
                    raise RuntimeError("V24 未能生成标注图")
                if not runtime_annotated.is_file() or runtime_annotated.stat().st_size == 0:
                    raise RuntimeError("V24 标注图写入失败")
                shutil.copy2(runtime_annotated, annotated)

        report_progress(93, "正在整理候选区域与可追溯结果。")
        findings = [_finding(runtime, item, image_data.shape) for item in fused]
        primary_class, model_trigger_score, class_scores = _score_contract(findings, status)
        quality_level = str(quality.get("level") or "sufficient")
        presentation_status = status
        score_available = model_trigger_score is not None
        secondary_statuses = _secondary_statuses(fused, status)
        advice_statuses = [presentation_status, *secondary_statuses]
        if quality_level == "caution":
            advice_statuses.append("QUALITY_CAUTION")

        json_path = run_dir / "json" / f"{output_base}.json"
        report_path = run_dir / "reports" / f"{output_base}.html"
        risk_notices = [status_risk_notice(presentation_status)]
        risk_notices.extend(status_risk_notice(item) for item in secondary_statuses)
        result: dict[str, Any] = {
            "schema_version": "1.1",
            "image": str(image),
            "input_copy": str(work_image),
            "status": status,
            "v24_status": status,
            "presentation_status": presentation_status,
            "status_title": status_title(presentation_status),
            "review_priority": _REVIEW_PRIORITIES.get(
                presentation_status, "常规医生复核"
            ),
            "risk_level": status_risk_level(presentation_status),
            "risk_notice": "；".join(risk_notices),
            "primary_class": primary_class,
            "model_trigger_score": model_trigger_score,
            "model_trigger_score_available": score_available,
            "score_scope": primary_class if score_available else "",
            "score_verified": score_available,
            "score_note": "模型触发分数仅表示模型达到当前规则触发条件时的输出强度，不能单独用于判断有无病变。",
            "class_scores": class_scores,
            # Compatibility fields use the same primary-class score; new presentation code
            # consumes model_trigger_score and never recomputes a cross-class maximum.
            "max_conf": model_trigger_score or 0.0,
            "display_confidence": model_trigger_score or 0.0,
            "confidence_available": score_available,
            "confidence_note": "模型触发分数仅表示模型输出强度，不能单独用于判断有无病变。",
            "fused_results": fused,
            "findings": findings,
            "secondary_statuses": secondary_statuses,
            "advice": _combined_advice(advice_statuses),
            "raw_predictions": {
                "current_best": current,
                "polyp_specialist_v23": polyp,
                "v15_residue_specialist": residue,
            },
            "model_execution": {
                "attempted": True,
                "reason": "",
                "models": [
                    "current_best",
                    "polyp_specialist_v23",
                    "v15_residue_specialist",
                ],
            },
            "annotated_image": str(annotated),
            "json_path": str(json_path),
            "report_path": str(report_path),
            "run_dir": str(run_dir),
            "device": "CUDA:0" if device == 0 else "CPU",
            "imgsz": int(imgsz),
            "runtime_fingerprint": _runtime_fingerprint(),
            "quality": quality,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "disclaimer": DISCLAIMER,
            "error": "",
        }
        write_single_report(result, report_path)
        write_json(result, json_path)
        return result
    except Exception as exc:
        log_exception(exc, f"analyze_image image={image}")
        return _persist_error(
            safe_error_result(image, f"模型推理失败：{exc}", "ERROR_MODEL"),
            run_dir,
            index,
            stem,
        )


def analyze_geometry_frame(
    frame: Any,
    *,
    use_gpu: bool = True,
    imgsz: int = 640,
) -> dict[str, Any]:
    """Run the preserved V24 ensemble for geometry-quality masking only.

    This helper deliberately returns only the model's existing obstruction
    candidates. It is not a lesion segmentation or 3D reconstruction model:
    polyp findings are retained as evidence but must never become a geometry
    mask. The temporary JPEG is needed because the preserved V24 runtime
    accepts a file path; it is removed before this function returns.
    """
    try:
        import cv2
    except Exception as exc:
        raise RuntimeError("OpenCV runtime is unavailable for geometry screening") from exc

    if frame is None or getattr(frame, "ndim", 0) != 3 or frame.shape[0] < 16 or frame.shape[1] < 16:
        raise ValueError("geometry screening requires a non-empty color frame")

    with tempfile.TemporaryDirectory(prefix="endoscopy_geometry_screen_") as scratch_text:
        scratch = Path(scratch_text)
        runtime_input = scratch / "frame.jpg"
        if not cv2.imwrite(str(runtime_input), frame):
            raise RuntimeError("unable to prepare temporary geometry frame")
        bundle = model_manager.load_models_once()
        runtime = bundle["runtime"]
        device = model_manager.select_device(use_gpu)
        with _INFERENCE_LOCK:
            current = runtime.predict_one(
                bundle["current_best"], "current_best", runtime_input, device, int(imgsz)
            )
            polyp = runtime.predict_one(
                bundle["polyp_specialist_v23"],
                "polyp_specialist_v23",
                runtime_input,
                device,
                int(imgsz),
            )
            residue = runtime.predict_one(
                bundle["v15_residue_specialist"],
                "v15_residue_specialist",
                runtime_input,
                device,
                int(imgsz),
            )
            fused = runtime.fuse_results(frame, current, polyp, residue)
            status = str(runtime.case_status(fused))

    obstruction_candidates = [
        item for item in fused if str(item.get("type")) == "quality_or_obstruction"
    ]
    lesion_candidates = [
        item for item in fused if str(item.get("type")) == "lesion_review"
    ]
    return {
        "state": "completed",
        "runtime": "v24_three_model_ensemble",
        "status": status,
        "imgsz": int(imgsz),
        "obstruction_candidates": obstruction_candidates,
        "lesion_candidates": lesion_candidates,
        "notice": (
            "Only V24 residue/obstruction candidates may be used to exclude feature points. "
            "Lesion candidates are never converted into a 3D surface or an exclusion mask."
        ),
        "limitations": [
            "This is detection-box masking, not pixel-level segmentation.",
            "Instrument, text overlay, and specular reflection need separately validated masks.",
        ],
    }


def analyze_folder(
    folder: str | Path,
    *,
    use_gpu: bool = True,
    imgsz: int = 768,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    source = Path(folder).expanduser().resolve()
    run_dir = create_run_dir("batch")
    images = iter_image_files(source)
    results: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    presentation_counts: dict[str, int] = {}
    if not images:
        summary = {
            "schema_version": "1.0",
            "source_folder": str(source),
            "run_dir": str(run_dir),
            "total": 0,
            "status_counts": {},
            "presentation_status_counts": {},
            "summary_csv": "",
            "index_html": "",
            "results": [],
            "disclaimer": DISCLAIMER,
            "error": "所选文件夹中未找到可分析图片。",
        }
        write_json(summary, run_dir / "run_summary_v24.json")
        return summary

    for index, image in enumerate(images, 1):
        if progress_callback:
            progress_callback(index - 1, len(images), f"正在分析：{image.name}")
        result = analyze_image(
            image, use_gpu=use_gpu, imgsz=imgsz, run_dir=run_dir, index=index
        )
        results.append(result)
        status = str(result.get("status", "ERROR"))
        counts[status] = counts.get(status, 0) + 1
        presentation_status = str(result.get("presentation_status") or status)
        presentation_counts[presentation_status] = presentation_counts.get(presentation_status, 0) + 1
        rows.append(summary_row(result, index))

    csv_path = write_summary_csv(rows, run_dir / "csv" / "summary.csv")
    html_path = write_index_html(rows, run_dir / "index.html")
    summary = {
        "schema_version": "1.0",
        "source_folder": str(source),
        "run_dir": str(run_dir),
        "total": len(results),
        "status_counts": counts,
        "presentation_status_counts": presentation_counts,
        "summary_csv": str(csv_path),
        "index_html": str(html_path),
        "results": results,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "disclaimer": DISCLAIMER,
        "error": "",
    }
    write_json(summary, run_dir / "run_summary_v24.json")
    if progress_callback:
        progress_callback(len(images), len(images), "批量分析完成")
    return summary

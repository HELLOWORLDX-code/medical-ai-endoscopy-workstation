from __future__ import annotations

import csv
from contextlib import contextmanager
from datetime import datetime
import hashlib
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any
import uuid

from .report_generator import write_json
from .safety_guard import DISCLAIMER, app_root, data_root, log_exception


REVIEW_FIELDS = [
    "image",
    "annotated_image",
    "status",
    "v24_status",
    "presentation_status",
    "max_conf",
    "ai_suggestion",
    "doctor_result",
    "doctor_note",
    "use_for_training",
    "quality_issue",
    "final_label",
    "review_time",
    "review_id",
    "record_key",
    "patient_id",
    "exam_id",
    "reviewer",
    "image_sha256",
    "source_json",
    "model_versions",
    "revision",
    "supersedes_review_id",
    "conflict_flag",
]
DOCTOR_RESULTS = [
    "true_polyp",
    "false_positive",
    "uncertain",
    "residue_or_bubble",
    "bad_quality",
    "normal",
]
TRAINING_OPTIONS = ["yes", "no"]
_WRITE_LOCK = threading.Lock()


def review_csv_path() -> Path:
    return data_root() / "outputs" / "reviews" / "doctor_review.csv"


def v25_paths() -> dict[str, Path]:
    root = app_root() / "review_reports" / "v25_doctor_review_package"
    return {
        "root": root,
        "html": root / "v25_doctor_review.html",
        "csv": root / "v25_doctor_review.csv",
        "summary": root / "v25_summary.json",
    }


def load_csv_rows(path: str | Path) -> list[dict[str, str]]:
    source = Path(path)
    if not source.is_file():
        return []
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with source.open("r", newline="", encoding=encoding) as stream:
                return [dict(row) for row in csv.DictReader(stream)]
        except UnicodeError:
            continue
    return []


def load_review_source(path: str | Path | None = None) -> list[dict[str, str]]:
    source = Path(path) if path else v25_paths()["csv"]
    return load_csv_rows(source)


def _file_sha256(path: str) -> str:
    source = Path(path)
    if not source.is_file():
        return ""
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _path_name(value: Any) -> str:
    return str(value or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].casefold()


def stable_record_key(record: dict[str, Any]) -> str:
    """Return a deterministic identity that survives package/path moves."""
    existing_key = str(record.get("record_key") or "").strip()
    if existing_key:
        return existing_key

    for field in ("source_record_id", "stable_id", "result_id", "record_id"):
        source_id = str(record.get(field) or "").strip()
        if source_id:
            digest = hashlib.sha256(f"{field}:{source_id}".encode("utf-8")).hexdigest()
            return f"source:{digest}"

    image_hash = str(record.get("image_sha256") or "").strip().casefold()
    if not image_hash:
        image_hash = _file_sha256(str(record.get("image") or record.get("original_image") or ""))
    if image_hash:
        return f"image:{image_hash}"

    parts = (
        str(record.get("exam_id") or "").strip().casefold(),
        str(record.get("patient_id") or "").strip().casefold(),
        _path_name(record.get("image") or record.get("original_image")),
        _path_name(record.get("source_json") or record.get("json_path") or record.get("json")),
        _path_name(record.get("annotated_image")),
    )
    if not any(parts):
        review_id = str(record.get("review_id") or "").strip()
        if review_id:
            return f"review:{review_id}"
        parts = (
            str(record.get("status") or record.get("v24_status") or "").strip().casefold(),
            str(record.get("presentation_status") or "").strip().casefold(),
            str(record.get("max_conf") or record.get("display_confidence") or "").strip(),
        )
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"record:{digest}"


def _same_record(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_key = stable_record_key(left)
    right_key = stable_record_key(right)
    if left_key and right_key and left_key == right_key:
        return True

    left_hash = str(left.get("image_sha256") or "").strip().casefold()
    right_hash = str(right.get("image_sha256") or "").strip().casefold()
    if left_hash and right_hash and left_hash == right_hash:
        return True

    left_raw_path = str(left.get("image") or "").strip()
    right_raw_path = str(right.get("image") or "").strip()
    if left_raw_path and right_raw_path:
        left_path = os.path.normcase(os.path.normpath(left_raw_path))
        right_path = os.path.normcase(os.path.normpath(right_raw_path))
        if left_path == right_path:
            return True

    left_fallback = (
        str(left.get("exam_id") or "").strip().casefold(),
        _path_name(left.get("image")),
        _path_name(left.get("source_json")),
    )
    right_fallback = (
        str(right.get("exam_id") or "").strip().casefold(),
        _path_name(right.get("image")),
        _path_name(right.get("source_json")),
    )
    return bool(any(left_fallback[1:]) and left_fallback == right_fallback)


@contextmanager
def _interprocess_lock(destination: Path):
    lock_path = destination.with_suffix(destination.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as stream:
        stream.seek(0)
        if stream.read(1) == b"":
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            deadline = time.time() + 30
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() >= deadline:
                        raise TimeoutError("医生复核记录正在被另一个软件实例写入")
                    time.sleep(0.1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _normalize_record(
    record: dict[str, Any], existing: list[dict[str, str]]
) -> dict[str, str]:
    doctor_result = str(record.get("doctor_result", "")).strip()
    use_for_training = str(record.get("use_for_training", "no")).strip()
    if doctor_result not in DOCTOR_RESULTS:
        raise ValueError("医生复核结果取值无效")
    if use_for_training not in TRAINING_OPTIONS:
        raise ValueError("是否用于训练只能选择 yes 或 no")
    row = {field: str(record.get(field, "") or "") for field in REVIEW_FIELDS}
    row["doctor_result"] = doctor_result
    row["use_for_training"] = use_for_training
    row["review_time"] = row["review_time"] or datetime.now().isoformat(timespec="seconds")
    row["review_id"] = str(uuid.uuid4())
    row["image_sha256"] = _file_sha256(row["image"]) or str(
        record.get("image_sha256") or ""
    ).strip()
    row["record_key"] = stable_record_key({**record, **row})
    prior_rows = [item for item in existing if _same_record(item, row)]
    prior = prior_rows[-1] if prior_rows else None
    try:
        prior_revision = int(prior.get("revision") or 0) if prior else 0
    except (TypeError, ValueError):
        prior_revision = 0
    row["revision"] = str(prior_revision + 1)
    row["supersedes_review_id"] = prior.get("review_id", "") if prior else ""
    conflict = bool(prior and prior.get("doctor_result") != doctor_result)
    row["conflict_flag"] = "yes" if conflict else "no"
    if conflict:
        row["use_for_training"] = "no"
    return row


def save_review(record: dict[str, Any], path: str | Path | None = None) -> Path:
    destination = Path(path) if path else review_csv_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK:
        with _interprocess_lock(destination):
            existing = load_csv_rows(destination)
            row = _normalize_record(record, existing)
            temporary = destination.with_suffix(".csv.tmp")
            try:
                with temporary.open("w", newline="", encoding="utf-8-sig") as stream:
                    writer = csv.DictWriter(stream, fieldnames=REVIEW_FIELDS, extrasaction="ignore")
                    writer.writeheader()
                    for item in existing:
                        existing_row = {
                            field: item.get(field, "") or "" for field in REVIEW_FIELDS
                        }
                        existing_row["record_key"] = (
                            row["record_key"]
                            if _same_record(item, row)
                            else stable_record_key(existing_row)
                        )
                        writer.writerow(existing_row)
                    writer.writerow(row)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, destination)
            except Exception as exc:
                log_exception(exc, "save_review")
                raise
    return destination


def build_training_candidate_package(
    source_csv: str | Path | None = None,
    output_root: str | Path | None = None,
) -> dict[str, Any]:
    source = Path(source_csv) if source_csv else review_csv_path()
    rows = load_csv_rows(source)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    root = (
        Path(output_root)
        if output_root
        else data_root() / "outputs" / "training_candidates" / f"run_{stamp}"
    )
    categories = {
        "true_polyp": "positive_candidates",
        "false_positive": "hard_negative_candidates",
        "bad_quality": "quality_model_candidates",
        "residue_or_bubble": "residue_candidates",
    }
    manifest: list[dict[str, Any]] = []
    copied = 0
    latest: dict[str, dict[str, str]] = {}
    for row in rows:
        identity = (
            row.get("record_key")
            or row.get("image_sha256")
            or row.get("image")
            or str(len(latest))
        )
        latest[identity] = row
    for row in latest.values():
        result = row.get("doctor_result", "")
        if (
            row.get("use_for_training") != "yes"
            or row.get("conflict_flag", "no") == "yes"
            or result not in categories
        ):
            continue
        source_image = Path(row.get("image", ""))
        if not source_image.is_file():
            manifest.append({**row, "candidate_path": "", "copy_error": "原图不存在"})
            continue
        category_dir = root / categories[result]
        category_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(str(source_image).encode("utf-8")).hexdigest()[:10]
        destination = category_dir / f"{digest}_{source_image.name}"
        shutil.copy2(source_image, destination)
        copied += 1
        manifest.append({**row, "candidate_path": str(destination), "copy_error": ""})
    summary = {
        "schema_version": "1.0",
        "source_review_csv": str(source),
        "output_dir": str(root),
        "copied": copied,
        "records": manifest,
        "note": "该目录仅为再训练候选包，仍需脱敏、质控、标注和独立验证后方可用于训练。",
        "disclaimer": DISCLAIMER,
    }
    write_json(summary, root / "training_candidate_manifest.json")
    return summary

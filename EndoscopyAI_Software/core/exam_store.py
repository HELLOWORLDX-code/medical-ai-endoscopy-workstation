from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import sqlite3
import secrets
from typing import Any, Mapping
from uuid import uuid4

from .data_protection import DataProtectionError, PROTECTED_PREFIX, WindowsUserDataProtector


class ExamBindingError(ValueError):
    """A user-facing safety error raised before cross-source fusion."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.user_message = message


def sha256_file(path: str | Path) -> str:
    source = Path(path).expanduser()
    if not source.is_file():
        raise ExamBindingError("SOURCE_UNAVAILABLE", f"资料文件不存在，不能确认关联：{source}")
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_payload(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _external_ai_draft_integrity_hash(value: Mapping[str, Any]) -> str:
    """Keep legacy drafts readable while binding new drafts to prompt and service identity."""
    fields = {
        key: value[key]
        for key in (
            "draft_id", "request_id", "exam_id", "ai_run_id", "provider", "model",
            "purpose", "input_hash", "output_text", "output_hash",
        )
    }
    prompt_version = str(value.get("prompt_version") or "legacy-v1")
    if prompt_version != "legacy-v1":
        fields["prompt_version"] = prompt_version
    service_identity = str(value.get("service_identity") or "legacy-service")
    if service_identity != "legacy-service":
        fields["service_identity"] = service_identity
    return hash_payload(fields)


def _external_ai_source_draft_integrity_hash(value: Mapping[str, Any]) -> str:
    return hash_payload({
        key: value[key]
        for key in (
            "draft_id", "request_id", "exam_id", "source_type", "source_id",
            "source_hash", "provider", "model", "purpose", "prompt_version",
            "service_identity", "input_hash", "output_text", "output_hash",
        )
    })


def _external_ai_source_adoption_integrity_hash(value: Mapping[str, Any]) -> str:
    return hash_payload({
        key: value[key]
        for key in (
            "adoption_id", "draft_id", "exam_id", "source_type", "source_id",
            "source_hash", "decision", "adopted_text_hash",
        )
    })


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def _required(value: str | None, code: str, message: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ExamBindingError(code, message)
    return normalized


def _required_hash(value: str | None, label: str) -> str:
    normalized = _required(
        value,
        "SOURCE_HASH_MISSING",
        f"{label}缺少来源哈希，不能确认属于同一次检查。",
    ).lower()
    if len(normalized) != 64 or any(char not in "0123456789abcdef" for char in normalized):
        raise ExamBindingError(
            "SOURCE_HASH_INVALID",
            f"{label}来源哈希格式无效，必须使用 SHA-256。",
        )
    return normalized


def _normalize_doctor_clinical(value: Mapping[str, Any]) -> dict[str, Any]:
    clinical = dict(value)
    raw_lesions = clinical.get("structured_lesions")
    if not isinstance(raw_lesions, list):
        raw_lesions = clinical.get("lesions")
    normalized_lesions: list[Any] = []
    for raw_lesion in raw_lesions if isinstance(raw_lesions, list) else []:
        if not isinstance(raw_lesion, Mapping):
            normalized_lesions.append(raw_lesion)
            continue
        lesion = dict(raw_lesion)
        morphology = str(lesion.get("morphology_description") or "").strip()
        if not morphology:
            morphology = str(lesion.get("morphology") or lesion.get("description") or "").strip()
        handling = str(lesion.get("handling") or "").strip()
        if not handling:
            handling = str(lesion.get("disposition") or lesion.get("action") or "").strip()
        doctor_assessment = str(lesion.get("doctor_assessment") or "").strip()
        if not doctor_assessment:
            doctor_assessment = str(
                lesion.get("assessment") or lesion.get("review_result") or lesion.get("医生判断") or ""
            ).strip()
        lesion["morphology_description"] = morphology
        lesion["handling"] = handling
        lesion["doctor_assessment"] = doctor_assessment
        for legacy_key in ("morphology", "description", "disposition", "action", "assessment", "review_result", "医生判断"):
            lesion.pop(legacy_key, None)
        normalized_lesions.append(lesion)
    clinical["structured_lesions"] = normalized_lesions
    clinical.pop("lesions", None)
    return clinical


class ExamStore:
    """SQLite-backed exam identity and source-binding store.

    Every fusion is fail-closed: image AI output and OCR document must both be
    bound to the requested exam, retain their original hashes, and match the
    current immutable exam-information hash.
    """

    SCHEMA_VERSION = "18"

    _PROTECTED_COLUMNS: dict[str, tuple[str, tuple[str, ...]]] = {
        "exams": (
            "exam_id",
            ("patient_id", "accession_number", "exam_time", "exam_info_json", "created_by", "updated_by"),
        ),
        "media": ("media_id", ("source_path", "metadata_json", "created_by", "updated_by")),
        "ocr_documents": ("ocr_document_id", ("source_path", "metadata_json", "created_by", "updated_by")),
        "ai_runs": ("ai_run_id", ("result_json", "created_by", "updated_by")),
        "fusion_confirmations": ("confirmation_id", ("confirmation_json", "confirmed_by")),
        "lesions": ("lesion_id", ("label", "box_json", "attributes_json", "created_by")),
        "reviews": (
            "review_id",
            ("reviewer", "conclusion", "evidence_json", "doctor_clinical_json", "created_by"),
        ),
        "video_keyframe_reviews": (
            "keyframe_review_id",
            ("label", "decision", "note", "reviewer", "created_by"),
        ),
        "video_ai_runs": (
            "video_ai_run_id",
            ("video_session_id", "result_json", "created_by"),
        ),
        "reconstruction_records": (
            "reconstruction_id",
            ("result_json", "created_by"),
        ),
        "training_candidates": (
            "candidate_id",
            ("label", "doctor_decision", "qc_note", "qc_by", "created_by", "updated_by"),
        ),
        "training_candidate_exports": ("export_id", ("manifest_json", "created_by")),
        "reports": ("report_id", ("content_json", "signed_by", "created_by")),
        "audit_events": ("audit_id", ("details_json", "created_by")),
        "working_drafts": ("draft_id", ("actor", "draft_json")),
        "external_ai_drafts": ("draft_id", ("output_text", "created_by")),
        "external_ai_adoptions": ("adoption_id", ("created_by",)),
        "external_ai_source_drafts": ("draft_id", ("output_text", "created_by")),
        "external_ai_source_adoptions": ("adoption_id", ("created_by",)),
    }

    def __init__(self, database: str | Path) -> None:
        self.database = Path(database).expanduser().resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._protector = WindowsUserDataProtector(
            required=os.environ.get("ENDOSCOPY_AI_REQUIRE_DATA_PROTECTION") == "1"
        )
        self._lookup_key = b""
        self._initialize()

    @property
    def data_protection_mode(self) -> str:
        """Return the active at-rest protection mode after migration succeeds."""
        return self._protector.mode

    @property
    def data_protection_verified(self) -> bool:
        return self._protector.verified

    def _actor_lookup_hash(self, actor: object) -> str:
        if not self._lookup_key:
            raise DataProtectionError("病例检索保护密钥尚未就绪。")
        plaintext = self._protector.unprotect_text(actor)
        return hmac.new(self._lookup_key, plaintext.encode("utf-8"), hashlib.sha256).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.database), timeout=10)
        protector = self._protector
        connection.text_factory = lambda value: protector.unprotect_text(value.decode("utf-8"))
        connection.create_function("protect_clinical_text", 1, protector.protect_text)
        connection.create_function("clinical_actor_hash", 1, self._actor_lookup_hash)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize_lookup_key(self, connection: sqlite3.Connection) -> None:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'clinical_lookup_key'"
        ).fetchone()
        if row is None:
            key = secrets.token_bytes(32)
            connection.execute(
                "INSERT INTO schema_meta(key, value) VALUES('clinical_lookup_key', ?)",
                (self._protector.protect_text(key.hex()),),
            )
        else:
            try:
                key = bytes.fromhex(str(row[0]))
            except ValueError as exc:
                raise DataProtectionError("病例检索保护密钥损坏，已阻止病例库启动。") from exc
        if len(key) != 32:
            raise DataProtectionError("病例检索保护密钥长度无效，已阻止病例库启动。")
        self._lookup_key = key

    def _upgrade_sensitive_schema(self, connection: sqlite3.Connection) -> None:
        video_sql_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'video_keyframe_reviews'"
        ).fetchone()
        video_sql = str(video_sql_row[0] or "") if video_sql_row else ""
        if "CHECK(label IN" in video_sql or "CHECK(decision IN" in video_sql:
            statements = (
                "ALTER TABLE video_keyframe_reviews RENAME TO video_keyframe_reviews_before_dpapi",
                """CREATE TABLE video_keyframe_reviews (
                    keyframe_review_id TEXT PRIMARY KEY,
                    exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
                    video_ai_run_id TEXT REFERENCES video_ai_runs(video_ai_run_id) ON DELETE RESTRICT,
                    video_source_hash TEXT NOT NULL,
                    keyframe_id TEXT NOT NULL,
                    frame_index INTEGER NOT NULL CHECK(frame_index >= 0),
                    timestamp_ms INTEGER NOT NULL CHECK(timestamp_ms >= 0),
                    thumbnail_hash TEXT NOT NULL,
                    label TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    note TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    training_candidate INTEGER NOT NULL DEFAULT 0 CHECK(training_candidate IN (0, 1)),
                    content_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL
                )""",
                """INSERT INTO video_keyframe_reviews(
                    keyframe_review_id, exam_id, video_source_hash, keyframe_id,
                    frame_index, timestamp_ms, thumbnail_hash, label, decision,
                    note, reviewer, training_candidate, content_hash, created_at, created_by
                )
                    SELECT keyframe_review_id, exam_id, video_source_hash, keyframe_id,
                           frame_index, timestamp_ms, thumbnail_hash, label, decision,
                           note, reviewer, training_candidate, content_hash, created_at, created_by
                    FROM video_keyframe_reviews_before_dpapi""",
                "DROP TABLE video_keyframe_reviews_before_dpapi",
                """CREATE INDEX IF NOT EXISTS idx_video_keyframe_reviews_exam
                    ON video_keyframe_reviews(exam_id, created_at)""",
            )
            connection.execute("SAVEPOINT migrate_video_reviews_dpapi")
            try:
                for statement in statements:
                    self._execute_schema_migration_statement(connection, statement)
            except Exception:
                connection.execute("ROLLBACK TO SAVEPOINT migrate_video_reviews_dpapi")
                connection.execute("RELEASE SAVEPOINT migrate_video_reviews_dpapi")
                raise
            else:
                connection.execute("RELEASE SAVEPOINT migrate_video_reviews_dpapi")

        video_review_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(video_keyframe_reviews)")
        }
        if "video_ai_run_id" not in video_review_columns:
            connection.execute(
                "ALTER TABLE video_keyframe_reviews ADD COLUMN video_ai_run_id TEXT "
                "REFERENCES video_ai_runs(video_ai_run_id) ON DELETE RESTRICT"
            )

        draft_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(working_drafts)")
        }
        if "actor_hash" not in draft_columns:
            connection.execute(
                "ALTER TABLE working_drafts ADD COLUMN actor_hash TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(
            "UPDATE working_drafts SET actor_hash = clinical_actor_hash(actor) WHERE actor_hash = ''"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_working_drafts_actor_hash "
            "ON working_drafts(exam_id, ai_run_id, actor_hash)"
        )

    def _execute_schema_migration_statement(
        self,
        connection: sqlite3.Connection,
        statement: str,
    ) -> None:
        connection.execute(statement)

    def _migrate_review_clinical_schema(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute("SELECT * FROM reviews ORDER BY rowid").fetchall()
        for row in rows:
            raw_clinical = str(row["doctor_clinical_json"] or "{}").strip()
            try:
                decoded_clinical = json.loads(raw_clinical)
                evidence = json.loads(str(row["evidence_json"] or "{}"))
            except json.JSONDecodeError as exc:
                raise ExamBindingError(
                    "REVIEW_CLINICAL_DATA_INVALID",
                    "历史医生结构化复核数据损坏，不能完成病例库迁移。",
                ) from exc
            if not isinstance(decoded_clinical, Mapping) or not decoded_clinical:
                continue
            original_clinical = dict(decoded_clinical)
            normalized_clinical = _normalize_doctor_clinical(original_clinical)
            if normalized_clinical == original_clinical:
                continue
            # A signed historical revision is immutable evidence. Runtime
            # readers normalize legacy aliases for display, but migration must
            # never rewrite its stored payload or content hash in place.
            if str(row["sign_status"] or "") == "signed":
                continue
            hash_content = {
                "exam_id": str(row["exam_id"] or ""),
                "lesion_id": str(row["lesion_id"] or ""),
                "ai_run_id": str(row["ai_run_id"] or ""),
                "reviewer": str(row["reviewer"] or ""),
                "conclusion": str(row["conclusion"] or ""),
                "evidence": evidence,
                "sign_status": str(row["sign_status"] or "draft"),
                "doctor_clinical": original_clinical,
            }
            if hash_payload(hash_content) != str(row["content_hash"] or "").lower():
                raise ExamBindingError(
                    "REVIEW_INTEGRITY_FAILED",
                    "历史医生复核记录完整性校验失败，不能完成病例库迁移。",
                )
            hash_content["doctor_clinical"] = normalized_clinical
            connection.execute(
                "UPDATE reviews SET doctor_clinical_json = ?, content_hash = ? WHERE review_id = ?",
                (
                    _json(normalized_clinical),
                    hash_payload(hash_content),
                    str(row["review_id"]),
                ),
            )

    def _initialize_data_protection(self, connection: sqlite3.Connection) -> None:
        if not self._protector.verified and self._protector.required:
            raise DataProtectionError("Windows 数据保护服务尚未通过自检。")
        prefix_pattern = PROTECTED_PREFIX.replace("'", "''") + "%"
        trigger_scripts: list[str] = []
        migrations: list[str] = []
        for table, (primary_key, columns) in self._PROTECTED_COLUMNS.items():
            assignments = ", ".join(
                f'"{column}" = protect_clinical_text(NEW."{column}")' for column in columns
            )
            update_columns = ", ".join(f'"{column}"' for column in columns)
            needs_protection = " OR ".join(
                f'(NEW."{column}" <> \'\' AND NEW."{column}" NOT LIKE \'{prefix_pattern}\')'
                for column in columns
            )
            trigger_scripts.append(
                f"""
                DROP TRIGGER IF EXISTS protect_{table}_insert;
                DROP TRIGGER IF EXISTS protect_{table}_update;
                CREATE TRIGGER IF NOT EXISTS protect_{table}_insert
                AFTER INSERT ON "{table}"
                WHEN {needs_protection}
                BEGIN
                    UPDATE "{table}" SET {assignments}
                    WHERE "{primary_key}" = NEW."{primary_key}";
                END;

                CREATE TRIGGER IF NOT EXISTS protect_{table}_update
                AFTER UPDATE OF {update_columns} ON "{table}"
                WHEN {needs_protection}
                BEGIN
                    UPDATE "{table}" SET {assignments}
                    WHERE "{primary_key}" = NEW."{primary_key}";
                END;
                """
            )
            migration_assignments = ", ".join(
                f'"{column}" = CASE '
                f'WHEN "{column}" <> \'\' AND "{column}" NOT LIKE \'{prefix_pattern}\' '
                f'THEN protect_clinical_text("{column}") ELSE "{column}" END'
                for column in columns
            )
            migration_filter = " OR ".join(
                f'("{column}" <> \'\' AND "{column}" NOT LIKE \'{prefix_pattern}\')'
                for column in columns
            )
            migrations.append(
                f'UPDATE "{table}" SET {migration_assignments} WHERE {migration_filter}'
            )
        connection.executescript("\n".join(trigger_scripts))
        connection.execute("BEGIN IMMEDIATE")
        for migration in migrations:
            connection.execute(migration)
        # Force DPAPI decoding of every protected value. Corrupt or foreign-user
        # ciphertext aborts initialization instead of being silently skipped.
        for table, (_, columns) in self._PROTECTED_COLUMNS.items():
            selected = ", ".join(f'"{column}"' for column in columns)
            connection.execute(f'SELECT {selected} FROM "{table}"').fetchall()
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('data_protection', ?)",
            (self._protector.mode,),
        )

    def _initialize(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS exams (
            exam_id TEXT PRIMARY KEY,
            patient_id TEXT NOT NULL,
            accession_number TEXT NOT NULL DEFAULT '',
            exam_type TEXT NOT NULL DEFAULT '',
            exam_time TEXT NOT NULL DEFAULT '',
            exam_info_json TEXT NOT NULL,
            info_hash TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            workspace_archived INTEGER NOT NULL DEFAULT 0,
            workspace_archived_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS media (
            media_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            media_type TEXT NOT NULL,
            source_path TEXT NOT NULL DEFAULT '',
            source_hash TEXT NOT NULL,
            exam_info_hash TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ocr_documents (
            ocr_document_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            source_path TEXT NOT NULL DEFAULT '',
            source_hash TEXT NOT NULL,
            exam_info_hash TEXT NOT NULL,
            extracted_text_hash TEXT NOT NULL DEFAULT '',
            result_hash TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'selected',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ai_runs (
            ai_run_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            media_id TEXT NOT NULL REFERENCES media(media_id) ON DELETE RESTRICT,
            source_hash TEXT NOT NULL,
            exam_info_hash TEXT NOT NULL,
            model_fingerprint_hash TEXT NOT NULL,
            result_hash TEXT NOT NULL,
            result_json TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fusion_confirmations (
            confirmation_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            media_id TEXT NOT NULL REFERENCES media(media_id) ON DELETE RESTRICT,
            ocr_document_id TEXT NOT NULL REFERENCES ocr_documents(ocr_document_id) ON DELETE RESTRICT,
            ai_run_id TEXT NOT NULL REFERENCES ai_runs(ai_run_id) ON DELETE RESTRICT,
            media_source_hash TEXT NOT NULL,
            document_source_hash TEXT NOT NULL,
            exam_info_hash TEXT NOT NULL,
            confirmation_json TEXT NOT NULL,
            confirmed_at TEXT NOT NULL,
            confirmed_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS lesions (
            lesion_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            media_id TEXT NOT NULL REFERENCES media(media_id) ON DELETE RESTRICT,
            ai_run_id TEXT NOT NULL REFERENCES ai_runs(ai_run_id) ON DELETE RESTRICT,
            label TEXT NOT NULL,
            confidence REAL,
            box_json TEXT NOT NULL DEFAULT '{}',
            attributes_json TEXT NOT NULL DEFAULT '{}',
            exam_info_hash TEXT NOT NULL,
            media_source_hash TEXT NOT NULL,
            ai_result_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            CHECK(confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0))
        );

        CREATE TABLE IF NOT EXISTS reviews (
            review_id TEXT PRIMARY KEY,
            root_review_id TEXT NOT NULL,
            previous_review_id TEXT REFERENCES reviews(review_id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL CHECK(revision >= 1),
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            lesion_id TEXT REFERENCES lesions(lesion_id) ON DELETE RESTRICT,
            ai_run_id TEXT REFERENCES ai_runs(ai_run_id) ON DELETE RESTRICT,
            reviewer TEXT NOT NULL,
            conclusion TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            doctor_clinical_json TEXT NOT NULL DEFAULT '{}',
            sign_status TEXT NOT NULL CHECK(sign_status IN ('draft', 'signed')),
            content_hash TEXT NOT NULL,
            signed_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            UNIQUE(root_review_id, revision)
        );

        CREATE TABLE IF NOT EXISTS video_keyframe_reviews (
            keyframe_review_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            video_ai_run_id TEXT REFERENCES video_ai_runs(video_ai_run_id) ON DELETE RESTRICT,
            video_source_hash TEXT NOT NULL,
            keyframe_id TEXT NOT NULL,
            frame_index INTEGER NOT NULL CHECK(frame_index >= 0),
            timestamp_ms INTEGER NOT NULL CHECK(timestamp_ms >= 0),
            thumbnail_hash TEXT NOT NULL,
            label TEXT NOT NULL,
            decision TEXT NOT NULL,
            note TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            training_candidate INTEGER NOT NULL DEFAULT 0 CHECK(training_candidate IN (0, 1)),
            content_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS video_sources (
            video_source_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            source_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS video_ai_runs (
            video_ai_run_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            video_source_hash TEXT NOT NULL,
            video_session_id TEXT NOT NULL,
            analysis_state TEXT NOT NULL CHECK(analysis_state IN ('partial', 'completed')),
            result_json TEXT NOT NULL,
            result_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reconstruction_records (
            reconstruction_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            video_source_hash TEXT NOT NULL,
            source_window_start_ms INTEGER NOT NULL CHECK(source_window_start_ms >= 0),
            source_window_end_ms INTEGER NOT NULL CHECK(source_window_end_ms > source_window_start_ms),
            frame_count_used INTEGER NOT NULL CHECK(frame_count_used >= 8),
            accepted_pairs INTEGER NOT NULL CHECK(accepted_pairs >= 3),
            calibration_used INTEGER NOT NULL CHECK(calibration_used IN (0, 1)),
            metric_scale_available INTEGER NOT NULL CHECK(metric_scale_available = 0),
            mesh_generated INTEGER NOT NULL CHECK(mesh_generated = 0),
            quality_state TEXT NOT NULL CHECK(quality_state IN ('relative_map_candidate', 'relative_map_only')),
            quality_score REAL NOT NULL CHECK(quality_score >= 0 AND quality_score <= 100),
            valid_frames INTEGER NOT NULL CHECK(valid_frames >= 0),
            checked_frames INTEGER NOT NULL CHECK(checked_frames >= valid_frames),
            result_json TEXT NOT NULL,
            result_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS training_candidates (
            candidate_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            source_type TEXT NOT NULL CHECK(source_type IN ('video_keyframe', 'image_review')),
            source_review_id TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            evidence_hash TEXT NOT NULL,
            label TEXT NOT NULL,
            doctor_decision TEXT NOT NULL,
            qc_status TEXT NOT NULL DEFAULT 'pending' CHECK(qc_status IN ('pending', 'approved', 'rejected')),
            qc_note TEXT NOT NULL DEFAULT '',
            qc_by TEXT NOT NULL DEFAULT '',
            qc_at TEXT NOT NULL DEFAULT '',
            dataset_version TEXT NOT NULL DEFAULT '',
            content_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            UNIQUE(source_type, source_review_id)
        );

        CREATE TABLE IF NOT EXISTS training_candidate_exports (
            export_id TEXT PRIMARY KEY,
            dataset_version TEXT NOT NULL,
            candidate_count INTEGER NOT NULL CHECK(candidate_count > 0),
            manifest_json TEXT NOT NULL,
            manifest_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS reports (
            report_id TEXT PRIMARY KEY,
            root_report_id TEXT NOT NULL,
            previous_report_id TEXT REFERENCES reports(report_id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL CHECK(revision >= 1),
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            review_id TEXT REFERENCES reviews(review_id) ON DELETE RESTRICT,
            fusion_confirmation_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN ('draft', 'signed', 'corrected', 'archived')),
            content_json TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            signed_by TEXT NOT NULL DEFAULT '',
            signed_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            UNIQUE(root_report_id, revision)
        );

        CREATE TABLE IF NOT EXISTS audit_events (
            audit_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            exam_id TEXT NOT NULL DEFAULT '',
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS working_drafts (
            draft_id TEXT PRIMARY KEY,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            media_id TEXT NOT NULL REFERENCES media(media_id) ON DELETE RESTRICT,
            ai_run_id TEXT NOT NULL REFERENCES ai_runs(ai_run_id) ON DELETE RESTRICT,
            actor TEXT NOT NULL,
            actor_hash TEXT NOT NULL DEFAULT '',
            draft_json TEXT NOT NULL,
            draft_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(exam_id, ai_run_id, actor)
        );

        CREATE TABLE IF NOT EXISTS external_ai_drafts (
            draft_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL UNIQUE,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            ai_run_id TEXT NOT NULL REFERENCES ai_runs(ai_run_id) ON DELETE RESTRICT,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            purpose TEXT NOT NULL,
            prompt_version TEXT NOT NULL DEFAULT 'legacy-v1',
            service_identity TEXT NOT NULL DEFAULT 'legacy-service',
            input_hash TEXT NOT NULL,
            output_text TEXT NOT NULL,
            output_hash TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS external_ai_adoptions (
            adoption_id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL UNIQUE REFERENCES external_ai_drafts(draft_id) ON DELETE RESTRICT,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            ai_run_id TEXT NOT NULL REFERENCES ai_runs(ai_run_id) ON DELETE RESTRICT,
            decision TEXT NOT NULL CHECK(decision IN ('quoted', 'rejected')),
            adopted_text_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS external_ai_source_drafts (
            draft_id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL UNIQUE,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            source_type TEXT NOT NULL CHECK(source_type IN ('image_ai', 'ocr_document', 'video_review_bundle')),
            source_id TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            purpose TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            service_identity TEXT NOT NULL,
            input_hash TEXT NOT NULL,
            output_text TEXT NOT NULL,
            output_hash TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS external_ai_source_adoptions (
            adoption_id TEXT PRIMARY KEY,
            draft_id TEXT NOT NULL UNIQUE REFERENCES external_ai_source_drafts(draft_id) ON DELETE RESTRICT,
            exam_id TEXT NOT NULL REFERENCES exams(exam_id) ON DELETE RESTRICT,
            source_type TEXT NOT NULL CHECK(source_type IN ('image_ai', 'ocr_document', 'video_review_bundle')),
            source_id TEXT NOT NULL,
            source_hash TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('quoted', 'rejected')),
            adopted_text_hash TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_media_exam ON media(exam_id);
        CREATE INDEX IF NOT EXISTS idx_ocr_documents_exam ON ocr_documents(exam_id);
        CREATE INDEX IF NOT EXISTS idx_ai_runs_exam ON ai_runs(exam_id);
        CREATE INDEX IF NOT EXISTS idx_fusion_confirmations_exam
            ON fusion_confirmations(exam_id, confirmed_at);
        CREATE INDEX IF NOT EXISTS idx_lesions_exam ON lesions(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_lesions_ai_run ON lesions(ai_run_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_reviews_exam ON reviews(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_reviews_root ON reviews(root_review_id, revision);
        CREATE INDEX IF NOT EXISTS idx_video_keyframe_reviews_exam
            ON video_keyframe_reviews(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_video_sources_exam ON video_sources(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_video_ai_runs_exam
            ON video_ai_runs(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_video_ai_runs_source
            ON video_ai_runs(exam_id, video_source_hash, created_at);
        CREATE INDEX IF NOT EXISTS idx_reconstruction_records_exam
            ON reconstruction_records(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_training_candidates_status
            ON training_candidates(qc_status, dataset_version, created_at);
        CREATE INDEX IF NOT EXISTS idx_training_candidates_exam
            ON training_candidates(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_training_exports_version
            ON training_candidate_exports(dataset_version, created_at);
        CREATE INDEX IF NOT EXISTS idx_reports_exam ON reports(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_reports_root ON reports(root_report_id, revision);
        CREATE INDEX IF NOT EXISTS idx_audit_events_exam ON audit_events(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_working_drafts_exam ON working_drafts(exam_id, updated_at);
        CREATE INDEX IF NOT EXISTS idx_external_ai_drafts_exam ON external_ai_drafts(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_external_ai_drafts_run ON external_ai_drafts(ai_run_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_external_ai_adoptions_exam ON external_ai_adoptions(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_external_ai_source_drafts_exam
            ON external_ai_source_drafts(exam_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_external_ai_source_drafts_source
            ON external_ai_source_drafts(exam_id, source_type, source_id, source_hash, created_at);
        CREATE INDEX IF NOT EXISTS idx_external_ai_source_drafts_cache
            ON external_ai_source_drafts(
                exam_id, source_type, source_id, source_hash, provider, model,
                purpose, service_identity, prompt_version, input_hash, created_at
            );
        CREATE INDEX IF NOT EXISTS idx_external_ai_source_adoptions_exam
            ON external_ai_source_adoptions(exam_id, created_at);
        """
        with closing(self._connect()) as connection, connection:
            connection.executescript(schema)
            self._initialize_lookup_key(connection)
            exam_columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(exams)")
            }
            if "workspace_archived" not in exam_columns:
                connection.execute(
                    "ALTER TABLE exams ADD COLUMN workspace_archived INTEGER NOT NULL DEFAULT 0"
                )
            if "workspace_archived_at" not in exam_columns:
                connection.execute(
                    "ALTER TABLE exams ADD COLUMN workspace_archived_at TEXT NOT NULL DEFAULT ''"
                )
            review_columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(reviews)")
            }
            if "doctor_clinical_json" not in review_columns:
                connection.execute(
                    "ALTER TABLE reviews ADD COLUMN doctor_clinical_json TEXT NOT NULL DEFAULT '{}'"
                )
            self._upgrade_sensitive_schema(connection)
            self._migrate_review_clinical_schema(connection)
            report_columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(reports)")
            }
            if "fusion_confirmation_id" not in report_columns:
                connection.execute(
                    "ALTER TABLE reports ADD COLUMN fusion_confirmation_id TEXT NOT NULL DEFAULT ''"
                )
            ocr_columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(ocr_documents)")
            }
            if "result_hash" not in ocr_columns:
                connection.execute(
                    "ALTER TABLE ocr_documents ADD COLUMN result_hash TEXT NOT NULL DEFAULT ''"
                )
            external_ai_columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(external_ai_drafts)")
            }
            if "prompt_version" not in external_ai_columns:
                connection.execute(
                    "ALTER TABLE external_ai_drafts ADD COLUMN prompt_version TEXT NOT NULL DEFAULT 'legacy-v1'"
                )
            if "service_identity" not in external_ai_columns:
                connection.execute(
                    "ALTER TABLE external_ai_drafts ADD COLUMN service_identity TEXT NOT NULL DEFAULT 'legacy-service'"
                )
            connection.execute("DROP INDEX IF EXISTS idx_external_ai_drafts_cache")
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_external_ai_drafts_cache
                ON external_ai_drafts(
                    exam_id, ai_run_id, provider, model, purpose, service_identity,
                    prompt_version, input_hash, created_at
                )
                """
            )
            self._initialize_data_protection(connection)
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_reports_fusion ON reports(fusion_confirmation_id)"
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (self.SCHEMA_VERSION,),
            )
            legacy_candidates = connection.execute(
                """
                SELECT * FROM video_keyframe_reviews
                WHERE training_candidate = 1
                  AND NOT EXISTS (
                    SELECT 1 FROM training_candidates
                    WHERE source_type = 'video_keyframe'
                      AND source_review_id = video_keyframe_reviews.keyframe_review_id
                  )
                """
            ).fetchall()
            for row in legacy_candidates:
                payload = {
                    "exam_id": str(row["exam_id"]),
                    "source_type": "video_keyframe",
                    "source_review_id": str(row["keyframe_review_id"]),
                    "source_hash": str(row["video_source_hash"]),
                    "evidence_hash": str(row["thumbnail_hash"]),
                    "label": str(row["label"]),
                    "doctor_decision": str(row["decision"]),
                }
                connection.execute(
                    """
                    INSERT INTO training_candidates(
                        candidate_id, exam_id, source_type, source_review_id,
                        source_hash, evidence_hash, label, doctor_decision,
                        qc_status, content_hash, created_at, created_by,
                        updated_at, updated_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                    """,
                    (
                        _new_id("candidate"), payload["exam_id"], payload["source_type"],
                        payload["source_review_id"], payload["source_hash"],
                        payload["evidence_hash"], payload["label"],
                        payload["doctor_decision"], hash_payload(payload),
                        str(row["created_at"]), str(row["created_by"]),
                        str(row["created_at"]), str(row["created_by"]),
                    ),
                )

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        event_type: str,
        entity_type: str,
        entity_id: str,
        exam_id: str,
        actor: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO audit_events(
                audit_id, event_type, entity_type, entity_id, exam_id,
                details_json, created_at, created_by
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _new_id("audit"),
                event_type,
                entity_type,
                entity_id,
                exam_id,
                _json(dict(details or {})),
                _now(),
                actor,
            ),
        )

    @staticmethod
    def _exam_info(
        patient_id: str,
        accession_number: str,
        exam_type: str,
        exam_time: str,
        details: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            "patient_id": patient_id,
            "accession_number": accession_number,
            "exam_type": exam_type,
            "exam_time": exam_time,
            "details": dict(details or {}),
        }

    def create_exam(
        self,
        exam_id: str,
        patient_id: str,
        *,
        accession_number: str = "",
        exam_type: str = "",
        exam_time: str = "",
        exam_info: Mapping[str, Any] | None = None,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未填写检查号，不能绑定资料。")
        patient_id = _required(
            patient_id,
            "PATIENT_UNBOUND",
            "未填写患者号，不能建立检查级关联。",
        )
        accession_number = str(accession_number or "").strip()
        exam_type = str(exam_type or "").strip()
        exam_time = str(exam_time or "").strip()
        actor = _required(actor, "ACTOR_MISSING", "缺少关联确认人，不能写入审计记录。")
        info = self._exam_info(
            patient_id, accession_number, exam_type, exam_time, exam_info
        )
        info_hash = hash_payload(info)
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            existing = connection.execute(
                "SELECT * FROM exams WHERE exam_id = ?", (exam_id,)
            ).fetchone()
            if existing is not None:
                if existing["info_hash"] != info_hash:
                    raise ExamBindingError(
                        "EXAM_INFO_MISMATCH",
                        "该检查号已存在，但患者号或检查信息不一致；已阻止覆盖和跨患者关联。",
                    )
                return dict(existing)
            connection.execute(
                """
                INSERT INTO exams(
                    exam_id, patient_id, accession_number, exam_type, exam_time,
                    exam_info_json, info_hash, status, created_at, updated_at,
                    created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    exam_id,
                    patient_id,
                    accession_number,
                    exam_type,
                    exam_time,
                    _json(info),
                    info_hash,
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "exam.created",
                "exam",
                exam_id,
                exam_id,
                actor,
                {"info_hash": info_hash},
            )
        return self.get_exam(exam_id)

    def get_exam(self, exam_id: str) -> dict[str, Any]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取检查信息。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM exams WHERE exam_id = ?", (exam_id,)
            ).fetchone()
        if row is None:
            raise ExamBindingError("EXAM_NOT_FOUND", f"检查 {exam_id} 不存在，不能绑定资料。")
        return dict(row)

    def set_workspace_archived(
        self,
        exam_id: str,
        archived: bool,
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        """Hide or restore one case without changing its clinical status or evidence."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能更改病例归档状态。")
        if not isinstance(archived, bool):
            raise ValueError("archived 必须为布尔值。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT workspace_archived FROM exams WHERE exam_id = ?",
                (exam_id,),
            ).fetchone()
            if row is None:
                raise ExamBindingError("EXAM_NOT_FOUND", f"检查 {exam_id} 不存在，不能归档。")
            current = bool(row["workspace_archived"])
            if current == archived:
                return dict(
                    connection.execute(
                        "SELECT * FROM exams WHERE exam_id = ?",
                        (exam_id,),
                    ).fetchone()
                )
            archived_at = timestamp if archived else ""
            connection.execute(
                """
                UPDATE exams
                SET workspace_archived = ?, workspace_archived_at = ?,
                    updated_at = ?, updated_by = ?
                WHERE exam_id = ?
                """,
                (int(archived), archived_at, timestamp, actor, exam_id),
            )
            self._audit(
                connection,
                "exam.workspace_archived" if archived else "exam.workspace_restored",
                "exam",
                exam_id,
                exam_id,
                actor,
                {"workspace_archived": archived},
            )
        return self.get_exam(exam_id)

    def create_video_exam(
        self,
        exam_id: str,
        patient_id: str,
        video_source_hash: str,
        *,
        accession_number: str = "",
        exam_type: str = "",
        exam_time: str = "",
        exam_info: Mapping[str, Any] | None = None,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        """Atomically create a new exam and bind one video hash to that exam."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未填写检查号，不能绑定视频。")
        patient_id = _required(patient_id, "PATIENT_UNBOUND", "未填写患者号，不能建立视频检查。")
        source_hash = _required_hash(video_source_hash, "检查视频")
        accession_number = str(accession_number or "").strip()
        exam_type = str(exam_type or "").strip()
        exam_time = str(exam_time or "").strip()
        actor = _required(actor, "ACTOR_MISSING", "缺少关联确认人，不能写入审计记录。")
        info = self._exam_info(patient_id, accession_number, exam_type, exam_time, exam_info)
        info_hash = hash_payload(info)
        timestamp = _now()
        video_source_id = _new_id("video_source")
        with closing(self._connect()) as connection, connection:
            if connection.execute("SELECT 1 FROM exams WHERE exam_id = ?", (exam_id,)).fetchone() is not None:
                raise ExamBindingError("EXAM_ALREADY_EXISTS", "该检查编号已经存在；为避免把视频绑定到错误病例，请使用新的检查编号。")
            existing_source = connection.execute(
                "SELECT exam_id FROM video_sources WHERE source_hash = ?", (source_hash,)
            ).fetchone()
            if existing_source is not None:
                raise ExamBindingError("VIDEO_SOURCE_ALREADY_BOUND", "该检查视频已经绑定到其他病例，已阻止重复关联。")
            connection.execute(
                """
                INSERT INTO exams(
                    exam_id, patient_id, accession_number, exam_type, exam_time,
                    exam_info_json, info_hash, status, created_at, updated_at,
                    created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (exam_id, patient_id, accession_number, exam_type, exam_time, _json(info), info_hash, timestamp, timestamp, actor, actor),
            )
            connection.execute(
                "INSERT INTO video_sources(video_source_id, exam_id, source_hash, created_at, created_by) VALUES(?, ?, ?, ?, ?)",
                (video_source_id, exam_id, source_hash, timestamp, actor),
            )
            self._audit(connection, "exam.created", "exam", exam_id, exam_id, actor, {"info_hash": info_hash})
            self._audit(
                connection,
                "video_source.bound",
                "video_source",
                video_source_id,
                exam_id,
                actor,
                {"source_hash": source_hash},
            )
        return self.get_exam(exam_id)

    def assert_video_source_bound(self, exam_id: str, video_source_hash: str) -> dict[str, Any]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能核对视频来源。")
        source_hash = _required_hash(video_source_hash, "检查视频")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM video_sources WHERE exam_id = ? AND source_hash = ?",
                (exam_id, source_hash),
            ).fetchone()
        if row is None:
            raise ExamBindingError("VIDEO_EXAM_MISMATCH", "当前视频没有绑定到该病例，已阻止跨病例保存关键帧复核。")
        return dict(row)

    def bind_video_source(self, exam_id: str, video_source_hash: str, *, actor: str = "local-user") -> dict[str, Any]:
        """Bind an imported video to an existing active exam without creating another exam."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能绑定视频。")
        source_hash = _required_hash(video_source_hash, "检查视频")
        actor = _required(actor, "ACTOR_MISSING", "缺少关联确认人，不能写入审计记录。")
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            exam = connection.execute(
                "SELECT status FROM exams WHERE exam_id = ?", (exam_id,)
            ).fetchone()
            if exam is None:
                raise ExamBindingError("EXAM_NOT_FOUND", f"检查 {exam_id} 不存在，不能绑定视频。")
            if str(exam["status"]) == "completed":
                raise ExamBindingError("EXAM_COMPLETED", "该病例已经结束，不能再导入新视频。")
            existing = connection.execute(
                "SELECT * FROM video_sources WHERE source_hash = ?", (source_hash,)
            ).fetchone()
            if existing is not None:
                if str(existing["exam_id"]) != exam_id:
                    raise ExamBindingError("VIDEO_SOURCE_ALREADY_BOUND", "该检查视频已经绑定到其他病例，已阻止重复关联。")
                return dict(existing)
            video_source_id = _new_id("video_source")
            connection.execute(
                "INSERT INTO video_sources(video_source_id, exam_id, source_hash, created_at, created_by) VALUES(?, ?, ?, ?, ?)",
                (video_source_id, exam_id, source_hash, timestamp, actor),
            )
            self._audit(
                connection,
                "video_source.bound",
                "video_source",
                video_source_id,
                exam_id,
                actor,
                {"source_hash": source_hash},
            )
        return self.assert_video_source_bound(exam_id, source_hash)

    def record_video_ai_run(
        self,
        exam_id: str,
        video_source_hash: str,
        video_session_id: str,
        result: Mapping[str, Any],
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        """Persist one completed or partial video analysis without using image AI tables."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存视频 AI 结果。")
        source_hash = _required_hash(video_source_hash, "检查视频")
        session_id = _required(video_session_id, "VIDEO_SESSION_MISSING", "视频分析缺少会话标识。")
        actor = _required(actor, "ACTOR_MISSING", "缺少视频分析记录人。")
        self.assert_video_source_bound(exam_id, source_hash)
        result_data = dict(result or {})
        if str(result_data.get("exam_id") or "") != exam_id:
            raise ExamBindingError("VIDEO_EXAM_MISMATCH", "视频 AI 结果与当前病例不一致，已阻止保存。")
        if str(result_data.get("video_session_id") or "") != session_id:
            raise ExamBindingError("VIDEO_SESSION_MISMATCH", "视频 AI 结果与当前视频会话不一致，已阻止保存。")
        if str(result_data.get("source_fingerprint") or "").lower() != source_hash:
            raise ExamBindingError("SOURCE_HASH_MISMATCH", "视频 AI 结果与原视频哈希不一致，已阻止保存。")
        analysis_state = str(result_data.get("analysis_state") or "")
        if analysis_state not in {"partial", "completed"}:
            raise ExamBindingError("VIDEO_ANALYSIS_STATE_INVALID", "视频 AI 结果状态无效，已阻止保存。")

        run_id = _new_id("video_ai")
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO video_ai_runs(
                    video_ai_run_id, exam_id, video_source_hash, video_session_id,
                    analysis_state, result_json, result_hash, created_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    exam_id,
                    source_hash,
                    session_id,
                    analysis_state,
                    _json(result_data),
                    hash_payload(result_data),
                    timestamp,
                    actor,
                ),
            )
            self._audit(
                connection,
                "video_ai_run.recorded",
                "video_ai_run",
                run_id,
                exam_id,
                actor,
                {
                    "video_source_hash": source_hash,
                    "analysis_state": analysis_state,
                    "sampled_frame_count": int(result_data.get("sampled_frame_count") or 0),
                    "segment_count": len(result_data.get("segments") or []),
                },
            )
        return self.get_video_ai_run(run_id)

    def get_video_ai_run(self, video_ai_run_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM video_ai_runs WHERE video_ai_run_id = ?",
                (video_ai_run_id,),
            ).fetchone()
        if row is None:
            raise ExamBindingError("VIDEO_AI_RUN_NOT_FOUND", "未找到对应的视频 AI 运行记录。")
        return dict(row)

    def list_video_ai_runs(self, exam_id: str) -> list[dict[str, Any]]:
        self.get_exam(exam_id)
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT * FROM video_ai_runs
                WHERE exam_id = ?
                ORDER BY created_at, rowid
                """,
                (exam_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _assert_source_not_bound_to_another_exam(
        connection: sqlite3.Connection,
        source_hash: str,
        exam_id: str,
        label: str,
    ) -> None:
        """Fail closed when one immutable source already belongs to another exam.

        A local user may add the same source more than once to the same exam,
        but moving it between exams requires an explicit, future transfer flow
        with its own audit event.  Silent cross-exam reuse is never allowed.
        """

        existing = connection.execute(
            """
            SELECT exam_id FROM media WHERE source_hash = ? AND exam_id <> ?
            UNION ALL
            SELECT exam_id FROM ocr_documents WHERE source_hash = ? AND exam_id <> ?
            LIMIT 1
            """,
            (source_hash, exam_id, source_hash, exam_id),
        ).fetchone()
        if existing is not None:
            raise ExamBindingError(
                "SOURCE_ALREADY_BOUND",
                f"{label}已绑定到另一检查，已阻止跨病例复用。"
                "如需转移，必须通过后续的审计化资料转移流程处理。",
            )

    def register_media(
        self,
        exam_id: str,
        *,
        source_path: str | Path = "",
        source_hash: str | None = None,
        media_type: str = "endoscopy_image",
        exam_info_hash: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        actor: str = "local-user",
        media_id: str | None = None,
    ) -> dict[str, Any]:
        exam = self.get_exam(exam_id)
        path = str(Path(source_path).expanduser().resolve()) if source_path else ""
        digest = _required_hash(source_hash or (sha256_file(path) if path else ""), "图像资料")
        expected_info_hash = exam_info_hash or exam["info_hash"]
        if expected_info_hash != exam["info_hash"]:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "图像资料携带的检查信息与当前检查不一致，已禁止绑定。",
            )
        media_id = str(media_id or _new_id("media"))
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            # Acquire SQLite's writer lock before reading the binding table.
            # A deferred transaction would allow two cases to both observe an
            # unbound source hash and then write conflicting associations.
            connection.execute("BEGIN IMMEDIATE")
            self._assert_source_not_bound_to_another_exam(
                connection, digest, exam_id, "图像资料"
            )
            connection.execute(
                """
                INSERT INTO media(
                    media_id, exam_id, media_type, source_path, source_hash,
                    exam_info_hash, metadata_json, created_at, updated_at,
                    created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    media_id,
                    exam_id,
                    media_type,
                    path,
                    digest,
                    expected_info_hash,
                    _json(dict(metadata or {})),
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "media.bound",
                "media",
                media_id,
                exam_id,
                actor,
                {"source_hash": digest, "media_type": media_type},
            )
        return self.get_media(media_id)

    def get_media(self, media_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM media WHERE media_id = ?", (media_id,)
            ).fetchone()
        if row is None:
            raise ExamBindingError("IMAGE_UNBOUND", "图像资料尚未绑定检查，禁止融合。")
        return dict(row)

    def register_ocr_document(
        self,
        exam_id: str,
        *,
        source_path: str | Path = "",
        source_hash: str | None = None,
        exam_info_hash: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        actor: str = "local-user",
        ocr_document_id: str | None = None,
    ) -> dict[str, Any]:
        exam = self.get_exam(exam_id)
        path = str(Path(source_path).expanduser().resolve()) if source_path else ""
        digest = _required_hash(source_hash or (sha256_file(path) if path else ""), "OCR报告")
        expected_info_hash = exam_info_hash or exam["info_hash"]
        if expected_info_hash != exam["info_hash"]:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "OCR报告携带的检查信息与当前检查不一致，已禁止绑定。",
            )
        document_id = str(ocr_document_id or _new_id("ocr"))
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_source_not_bound_to_another_exam(
                connection, digest, exam_id, "OCR报告"
            )
            connection.execute(
                """
                INSERT INTO ocr_documents(
                    ocr_document_id, exam_id, source_path, source_hash,
                    exam_info_hash, extracted_text_hash, status, metadata_json,
                    created_at, updated_at, created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, '', 'selected', ?, ?, ?, ?, ?)
                """,
                (
                    document_id,
                    exam_id,
                    path,
                    digest,
                    expected_info_hash,
                    _json(dict(metadata or {})),
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "ocr_document.bound",
                "ocr_document",
                document_id,
                exam_id,
                actor,
                {"source_hash": digest},
            )
        return self.get_ocr_document(document_id)

    def get_ocr_document(self, ocr_document_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM ocr_documents WHERE ocr_document_id = ?",
                (ocr_document_id,),
            ).fetchone()
        if row is None:
            raise ExamBindingError("REPORT_UNBOUND", "OCR报告尚未绑定检查，禁止融合。")
        return dict(row)

    def update_ocr_result(
        self,
        ocr_document_id: str,
        text: str,
        *,
        status: str = "analyzed",
        metadata: Mapping[str, Any] | None = None,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        document = self.get_ocr_document(ocr_document_id)
        text_hash = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
        stored_metadata = json.loads(document["metadata_json"] or "{}")
        stored_metadata.update(dict(metadata or {}))
        result_hash = hash_payload(stored_metadata)
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE ocr_documents
                SET extracted_text_hash = ?, result_hash = ?, status = ?, metadata_json = ?,
                    updated_at = ?, updated_by = ?
                WHERE ocr_document_id = ?
                """,
                (
                    text_hash,
                    result_hash,
                    status,
                    _json(stored_metadata),
                    timestamp,
                    actor,
                    ocr_document_id,
                ),
            )
            self._audit(
                connection,
                "ocr_document.analyzed",
                "ocr_document",
                ocr_document_id,
                document["exam_id"],
                actor,
                {"extracted_text_hash": text_hash, "result_hash": result_hash, "status": status},
            )
        return self.get_ocr_document(ocr_document_id)

    def register_ocr_document_and_record_result(
        self,
        exam_id: str,
        text: str,
        *,
        source_path: str | Path,
        source_hash: str | None = None,
        exam_info_hash: str | None = None,
        status: str = "analyzed",
        metadata: Mapping[str, Any] | None = None,
        actor: str = "local-user",
        ocr_document_id: str | None = None,
    ) -> dict[str, Any]:
        """Bind an OCR source and its result in one SQLite transaction."""

        exam = self.get_exam(exam_id)
        path = str(Path(source_path).expanduser().resolve())
        actual_digest = sha256_file(path)
        digest = _required_hash(source_hash or actual_digest, "OCR报告")
        if digest != actual_digest:
            raise ExamBindingError("SOURCE_HASH_MISMATCH", "OCR报告文件与调用方确认的 SHA-256 不一致，已禁止绑定。")
        expected_info_hash = exam_info_hash or exam["info_hash"]
        if expected_info_hash != exam["info_hash"]:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "OCR报告携带的检查信息与当前检查不一致，已禁止绑定。",
            )
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        status = _required(status, "OCR_STATUS_INVALID", "OCR结果状态不能为空。")
        document_id = str(ocr_document_id or _new_id("ocr"))
        text_hash = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
        metadata_payload = dict(metadata or {})
        result_hash = hash_payload(metadata_payload)
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_source_not_bound_to_another_exam(
                connection, digest, exam_id, "OCR报告"
            )
            connection.execute(
                """
                INSERT INTO ocr_documents(
                    ocr_document_id, exam_id, source_path, source_hash,
                    exam_info_hash, extracted_text_hash, result_hash, status, metadata_json,
                    created_at, updated_at, created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document_id,
                    exam_id,
                    path,
                    digest,
                    expected_info_hash,
                    text_hash,
                    result_hash,
                    status,
                    _json(metadata_payload),
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "ocr_document.analyzed",
                "ocr_document",
                document_id,
                exam_id,
                actor,
                {"source_hash": digest, "extracted_text_hash": text_hash, "result_hash": result_hash, "status": status},
            )
        return self.get_ocr_document(document_id)

    def record_ai_run(
        self,
        exam_id: str,
        media_id: str,
        result: Mapping[str, Any],
        *,
        source_hash: str | None = None,
        exam_info_hash: str | None = None,
        actor: str = "local-user",
        ai_run_id: str | None = None,
    ) -> dict[str, Any]:
        exam = self.get_exam(exam_id)
        media = self.get_media(media_id)
        if media["exam_id"] != exam_id:
            raise ExamBindingError(
                "EXAM_MISMATCH",
                "AI图像结果与所选检查不同，已禁止关联。",
            )
        digest = _required_hash(source_hash or media["source_hash"], "AI图像结果")
        if digest != media["source_hash"]:
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH",
                "AI结果引用的图像哈希与原图不一致，已禁止关联。",
            )
        expected_info_hash = exam_info_hash or exam["info_hash"]
        if expected_info_hash != exam["info_hash"] or media["exam_info_hash"] != exam["info_hash"]:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "AI结果的检查信息与当前检查不一致，已禁止关联。",
            )
        result_data = dict(result or {})
        run_id = str(ai_run_id or _new_id("ai"))
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO ai_runs(
                    ai_run_id, exam_id, media_id, source_hash, exam_info_hash,
                    model_fingerprint_hash, result_hash, result_json, status,
                    created_at, updated_at, created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    exam_id,
                    media_id,
                    digest,
                    expected_info_hash,
                    hash_payload(result_data.get("runtime_fingerprint") or {}),
                    hash_payload(result_data),
                    _json(result_data),
                    "failed" if result_data.get("error") else "completed",
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "ai_run.recorded",
                "ai_run",
                run_id,
                exam_id,
                actor,
                {"media_id": media_id, "source_hash": digest},
            )
        return self.get_ai_run(run_id)

    def register_media_and_record_ai_run(
        self,
        exam_id: str,
        result: Mapping[str, Any],
        *,
        source_path: str | Path,
        source_hash: str | None = None,
        media_type: str = "endoscopy_image",
        exam_info_hash: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        actor: str = "local-user",
        media_id: str | None = None,
        ai_run_id: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Bind one source image and its AI output in one SQLite transaction."""
        exam = self.get_exam(exam_id)
        path = str(Path(source_path).expanduser().resolve())
        actual_digest = sha256_file(path)
        digest = _required_hash(source_hash or actual_digest, "图像资料")
        if digest != actual_digest:
            raise ExamBindingError("SOURCE_HASH_MISMATCH", "图像文件与调用方确认的 SHA-256 不一致，已禁止绑定。")
        expected_info_hash = exam_info_hash or exam["info_hash"]
        if expected_info_hash != exam["info_hash"]:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "图像资料携带的检查信息与当前检查不一致，已禁止绑定。",
            )
        media_key = str(media_id or _new_id("media"))
        run_key = str(ai_run_id or _new_id("ai"))
        result_data = dict(result or {})
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_source_not_bound_to_another_exam(
                connection, digest, exam_id, "图像资料"
            )
            connection.execute(
                """
                INSERT INTO media(
                    media_id, exam_id, media_type, source_path, source_hash,
                    exam_info_hash, metadata_json, created_at, updated_at,
                    created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    media_key,
                    exam_id,
                    media_type,
                    path,
                    digest,
                    expected_info_hash,
                    _json(dict(metadata or {})),
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "media.bound",
                "media",
                media_key,
                exam_id,
                actor,
                {"source_hash": digest, "media_type": media_type},
            )
            connection.execute(
                """
                INSERT INTO ai_runs(
                    ai_run_id, exam_id, media_id, source_hash, exam_info_hash,
                    model_fingerprint_hash, result_hash, result_json, status,
                    created_at, updated_at, created_by, updated_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_key,
                    exam_id,
                    media_key,
                    digest,
                    expected_info_hash,
                    hash_payload(result_data.get("runtime_fingerprint") or {}),
                    hash_payload(result_data),
                    _json(result_data),
                    "failed" if result_data.get("error") else "completed",
                    timestamp,
                    timestamp,
                    actor,
                    actor,
                ),
            )
            self._audit(
                connection,
                "ai_run.recorded",
                "ai_run",
                run_key,
                exam_id,
                actor,
                {"media_id": media_key, "source_hash": digest},
            )
        return self.get_media(media_key), self.get_ai_run(run_key)

    def get_ai_run(self, ai_run_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM ai_runs WHERE ai_run_id = ?", (ai_run_id,)
            ).fetchone()
        if row is None:
            raise ExamBindingError("IMAGE_UNBOUND", "AI图像结果尚未绑定检查，禁止融合。")
        return dict(row)

    @staticmethod
    def _verify_stored_file(path: str, expected_hash: str, label: str) -> None:
        if not path:
            return
        source = Path(path)
        if not source.is_file():
            raise ExamBindingError(
                "SOURCE_UNAVAILABLE",
                f"{label}原始文件已移动或不存在，无法确认资料身份，已禁止融合。",
            )
        if sha256_file(source) != expected_hash:
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH",
                f"{label}内容在绑定后发生变化，来源哈希不匹配，已禁止融合。",
            )

    def _require_latest_analyzed_ocr_document(
        self, exam_id: str, ocr_document_id: str
    ) -> None:
        with closing(self._connect()) as connection, connection:
            latest = connection.execute(
                """
                SELECT ocr_document_id FROM ocr_documents
                WHERE exam_id = ? AND status = 'analyzed'
                ORDER BY created_at DESC, rowid DESC LIMIT 1
                """,
                (exam_id,),
            ).fetchone()
        if latest is None or str(latest["ocr_document_id"] or "") != ocr_document_id:
            raise ExamBindingError(
                "OCR_DOCUMENT_OUTDATED",
                "病例已有更新的 OCR 分析记录，请使用最新报告重新确认图文关联。",
            )

    def confirm_fusion(
        self,
        exam_id: str,
        ai_run_id: str,
        ocr_document_id: str,
        *,
        media_source_hash: str,
        document_source_hash: str,
        exam_info_hash: str,
        confirmed_by: str,
        confirmation: Mapping[str, Any] | None = None,
        verify_source_files: bool = True,
    ) -> dict[str, Any]:
        exam_id = _required(
            exam_id,
            "EXAM_UNBOUND",
            "未选择检查，图像结果和OCR报告不能融合。",
        )
        ai_run_id = _required(
            ai_run_id,
            "IMAGE_UNBOUND",
            "图像结果尚未显式绑定检查，禁止融合。",
        )
        ocr_document_id = _required(
            ocr_document_id,
            "REPORT_UNBOUND",
            "OCR报告尚未显式绑定检查，禁止融合。",
        )
        confirmed_by = _required(
            confirmed_by,
            "CONFIRMATION_MISSING",
            "缺少关联确认人，禁止融合。",
        )
        expected_media_hash = _required_hash(media_source_hash, "图像资料")
        expected_document_hash = _required_hash(document_source_hash, "OCR报告")
        expected_info_hash = _required_hash(exam_info_hash, "检查信息")

        exam = self.get_exam(exam_id)
        run = self.get_ai_run(ai_run_id)
        media = self.get_media(run["media_id"])
        document = self.get_ocr_document(ocr_document_id)
        self._require_latest_analyzed_ocr_document(exam_id, ocr_document_id)
        bound_exam_ids = {run["exam_id"], media["exam_id"], document["exam_id"]}
        if bound_exam_ids != {exam_id}:
            raise ExamBindingError(
                "EXAM_MISMATCH",
                "图像结果与OCR报告不属于同一次检查，可能涉及不同患者，已禁止融合。",
            )
        if run["media_id"] != media["media_id"]:
            raise ExamBindingError(
                "IMAGE_UNBOUND",
                "AI运行记录未绑定当前图像资料，禁止融合。",
            )

        stored_info_hashes = {
            exam["info_hash"],
            media["exam_info_hash"],
            run["exam_info_hash"],
            document["exam_info_hash"],
            expected_info_hash,
        }
        if len(stored_info_hashes) != 1:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "患者号或检查信息与资料绑定时不一致，已禁止融合，请重新选择检查。",
            )
        if run["source_hash"] != media["source_hash"] or media["source_hash"] != expected_media_hash:
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH",
                "AI结果与原始图像的来源哈希不匹配，已禁止融合。",
            )
        if document["source_hash"] != expected_document_hash:
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH",
                "当前OCR报告与已绑定报告的来源哈希不匹配，已禁止融合。",
            )
        if verify_source_files:
            self._verify_stored_file(media["source_path"], media["source_hash"], "图像资料")
            self._verify_stored_file(
                document["source_path"], document["source_hash"], "OCR报告"
            )

        confirmation_data = {
            **dict(confirmation or {}),
            "action": "explicit_image_report_fusion_confirmation",
            "exam_id": exam_id,
            "ai_run_id": ai_run_id,
            "media_id": media["media_id"],
            "ocr_document_id": ocr_document_id,
        }
        confirmation_id = _new_id("fusion")
        confirmed_at = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO fusion_confirmations(
                    confirmation_id, exam_id, media_id, ocr_document_id,
                    ai_run_id, media_source_hash, document_source_hash,
                    exam_info_hash, confirmation_json, confirmed_at, confirmed_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    confirmation_id,
                    exam_id,
                    media["media_id"],
                    ocr_document_id,
                    ai_run_id,
                    expected_media_hash,
                    expected_document_hash,
                    expected_info_hash,
                    _json(confirmation_data),
                    confirmed_at,
                    confirmed_by,
                ),
            )
            self._audit(
                connection,
                "fusion.confirmed",
                "fusion_confirmation",
                confirmation_id,
                exam_id,
                confirmed_by,
                confirmation_data,
            )
        return self.get_fusion_confirmation(confirmation_id)

    def get_fusion_confirmation(self, confirmation_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM fusion_confirmations WHERE confirmation_id = ?",
                (confirmation_id,),
            ).fetchone()
        if row is None:
            raise ExamBindingError("CONFIRMATION_MISSING", "未找到融合关联确认记录。")
        return dict(row)

    def validate_fusion_confirmation(
        self,
        exam_id: str,
        confirmation_id: str,
        *,
        media_id: str,
        ai_run_id: str,
        ocr_document_id: str,
        exam_info_hash: str,
        media_source_hash: str,
        document_source_hash: str,
        verify_source_files: bool = True,
    ) -> dict[str, Any]:
        """Validate one explicit image/report confirmation before formal use."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能使用图文融合结果。")
        confirmation_id = _required(
            confirmation_id,
            "CONFIRMATION_MISSING",
            "图像与报告尚未完成明确关联确认，不能写入正式报告。",
        )
        media_id = _required(media_id, "MEDIA_UNBOUND", "正式报告缺少已绑定的原始图像资料。")
        ai_run_id = _required(ai_run_id, "IMAGE_UNBOUND", "正式报告缺少已绑定的图像分析记录。")
        ocr_document_id = _required(
            ocr_document_id,
            "REPORT_UNBOUND",
            "正式报告缺少已绑定的 OCR 报告资料。",
        )
        expected_info_hash = _required_hash(exam_info_hash, "检查信息")
        expected_media_hash = _required_hash(media_source_hash, "图像资料")
        expected_document_hash = _required_hash(document_source_hash, "OCR 报告")

        exam = self.get_exam(exam_id)
        confirmation = self.get_fusion_confirmation(confirmation_id)
        if (
            confirmation["exam_id"] != exam_id
            or confirmation["media_id"] != media_id
            or confirmation["ai_run_id"] != ai_run_id
            or confirmation["ocr_document_id"] != ocr_document_id
        ):
            raise ExamBindingError(
                "FUSION_CONFIRMATION_MISMATCH",
                "图文关联确认记录与当前检查、图像或报告不一致，已阻止写入正式报告。",
            )
        if (
            confirmation["exam_info_hash"] != expected_info_hash
            or confirmation["media_source_hash"] != expected_media_hash
            or confirmation["document_source_hash"] != expected_document_hash
            or exam["info_hash"] != expected_info_hash
        ):
            raise ExamBindingError(
                "FUSION_CONFIRMATION_HASH_MISMATCH",
                "图文关联确认记录的检查或来源哈希不一致，已阻止写入正式报告。",
            )

        run = self.get_ai_run(ai_run_id)
        media = self.get_media(media_id)
        document = self.get_ocr_document(ocr_document_id)
        self._require_latest_analyzed_ocr_document(exam_id, ocr_document_id)
        if (
            run["exam_id"] != exam_id
            or run["media_id"] != media_id
            or media["exam_id"] != exam_id
            or document["exam_id"] != exam_id
            or run["source_hash"] != expected_media_hash
            or media["source_hash"] != expected_media_hash
            or document["source_hash"] != expected_document_hash
            or run["exam_info_hash"] != expected_info_hash
            or media["exam_info_hash"] != expected_info_hash
            or document["exam_info_hash"] != expected_info_hash
        ):
            raise ExamBindingError(
                "FUSION_BINDING_INVALID",
                "当前图像、OCR 报告与关联确认记录不再属于同一检查，已阻止写入正式报告。",
            )
        if verify_source_files:
            self._verify_stored_file(media["source_path"], expected_media_hash, "图像资料")
            self._verify_stored_file(document["source_path"], expected_document_hash, "OCR 报告")
        return confirmation

    def _validated_ai_binding(
        self,
        exam_id: str,
        ai_run_id: str,
        media_id: str | None = None,
        *,
        verify_source_file: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        exam = self.get_exam(exam_id)
        run = self.get_ai_run(ai_run_id)
        bound_media_id = media_id or run["media_id"]
        media = self.get_media(bound_media_id)
        if run["exam_id"] != exam_id or media["exam_id"] != exam_id:
            raise ExamBindingError(
                "EXAM_MISMATCH",
                "病灶或复核记录引用的 AI 运行不属于当前检查，已阻止写入。",
            )
        if run["media_id"] != media["media_id"]:
            raise ExamBindingError(
                "IMAGE_UNBOUND",
                "AI 运行与图像资料的绑定关系不一致，已阻止写入。",
            )
        if {
            exam["info_hash"],
            media["exam_info_hash"],
            run["exam_info_hash"],
        } != {exam["info_hash"]}:
            raise ExamBindingError(
                "EXAM_INFO_MISMATCH",
                "AI 运行、图像资料与当前检查的信息哈希不一致，已阻止写入。",
            )
        if run["source_hash"] != media["source_hash"]:
            raise ExamBindingError(
                "SOURCE_HASH_MISMATCH",
                "AI 运行引用的文件 SHA-256 与图像资料不一致，已阻止写入。",
            )
        if verify_source_file:
            self._verify_stored_file(
                media["source_path"], media["source_hash"], "图像资料"
            )
        return exam, run, media

    def create_lesion(
        self,
        exam_id: str,
        ai_run_id: str,
        media_id: str,
        label: str,
        *,
        confidence: float | None = None,
        box: Any = None,
        attributes: Mapping[str, Any] | None = None,
        actor: str = "local-user",
        lesion_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist one caller-supplied model finding against immutable sources."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存病灶。")
        ai_run_id = _required(ai_run_id, "IMAGE_UNBOUND", "未指定 AI 运行，不能保存病灶。")
        media_id = _required(media_id, "IMAGE_UNBOUND", "未指定图像资料，不能保存病灶。")
        label = _required(label, "LESION_LABEL_MISSING", "病灶标签为空，不能保存。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        exam, run, media = self._validated_ai_binding(exam_id, ai_run_id, media_id)
        if run["status"] != "completed":
            raise ExamBindingError(
                "AI_RUN_NOT_COMPLETED",
                "AI 运行未成功完成，不能据此创建病灶记录。",
            )
        normalized_confidence: float | None = None
        if confidence is not None:
            try:
                normalized_confidence = float(confidence)
            except (TypeError, ValueError) as exc:
                raise ExamBindingError(
                    "LESION_CONFIDENCE_INVALID", "病灶置信度必须是 0 到 1 之间的数值。"
                ) from exc
            if not math.isfinite(normalized_confidence) or not 0.0 <= normalized_confidence <= 1.0:
                raise ExamBindingError(
                    "LESION_CONFIDENCE_INVALID", "病灶置信度必须是 0 到 1 之间的数值。"
                )

        entity_id = str(lesion_id or _new_id("lesion"))
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO lesions(
                    lesion_id, exam_id, media_id, ai_run_id, label, confidence,
                    box_json, attributes_json, exam_info_hash,
                    media_source_hash, ai_result_hash, created_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    exam_id,
                    media_id,
                    ai_run_id,
                    label,
                    normalized_confidence,
                    _json({} if box is None else box),
                    _json(dict(attributes or {})),
                    exam["info_hash"],
                    media["source_hash"],
                    run["result_hash"],
                    timestamp,
                    actor,
                ),
            )
            self._audit(
                connection,
                "lesion.created",
                "lesion",
                entity_id,
                exam_id,
                actor,
                {
                    "ai_run_id": ai_run_id,
                    "media_id": media_id,
                    "label": label,
                    "confidence": normalized_confidence,
                    "ai_result_hash": run["result_hash"],
                },
            )
        return self.get_lesion(entity_id)

    def get_lesion(self, lesion_id: str) -> dict[str, Any]:
        lesion_id = _required(lesion_id, "LESION_NOT_FOUND", "未指定病灶记录。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM lesions WHERE lesion_id = ?", (lesion_id,)
            ).fetchone()
        if row is None:
            raise ExamBindingError("LESION_NOT_FOUND", "未找到病灶记录。")
        return dict(row)

    def list_lesions(
        self,
        exam_id: str,
        *,
        ai_run_id: str | None = None,
        media_id: str | None = None,
    ) -> list[dict[str, Any]]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取病灶。")
        clauses = ["exam_id = ?"]
        values: list[Any] = [exam_id]
        if ai_run_id:
            clauses.append("ai_run_id = ?")
            values.append(ai_run_id)
        if media_id:
            clauses.append("media_id = ?")
            values.append(media_id)
        sql = "SELECT * FROM lesions WHERE " + " AND ".join(clauses) + " ORDER BY created_at, lesion_id"
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(sql, values).fetchall()
        return [dict(row) for row in rows]

    def create_video_keyframe_review(
        self,
        exam_id: str,
        *,
        video_ai_run_id: str,
        video_session_id: str,
        video_source_hash: str,
        keyframe_id: str,
        frame_index: int,
        timestamp_ms: int,
        thumbnail_hash: str,
        label: str,
        decision: str,
        note: str,
        reviewer: str,
        training_candidate: bool = False,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        """Append one doctor-authored keyframe review without storing video bytes."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存视频关键帧复核。")
        source_hash = _required_hash(video_source_hash, "检查视频")
        self.get_exam(exam_id)
        self.assert_video_source_bound(exam_id, source_hash)
        run_id = _required(video_ai_run_id, "VIDEO_AI_RUN_MISSING", "视频复核缺少对应的 AI 运行标识。")
        session_id = _required(video_session_id, "VIDEO_SESSION_MISSING", "视频复核缺少对应的视频会话标识。")
        run = self.get_video_ai_run(run_id)
        if (
            str(run.get("exam_id") or "") != exam_id
            or str(run.get("video_source_hash") or "").lower() != source_hash
            or str(run.get("video_session_id") or "") != session_id
        ):
            raise ExamBindingError("VIDEO_AI_RUN_MISMATCH", "视频复核与所选 AI 运行不属于同一病例、视频或分析会话。")
        thumbnail_hash = _required_hash(thumbnail_hash, "关键帧缩略图")
        keyframe_id = _required(keyframe_id, "VIDEO_KEYFRAME_NOT_FOUND", "未指定视频关键帧。")
        note = _required(note, "VIDEO_REVIEW_NOTE_MISSING", "请填写关键帧复核说明。")
        reviewer = _required(reviewer, "REVIEWER_MISSING", "请填写复核医生。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        if label not in {"normal", "suspected_polyp", "residue_or_occlusion", "quality_insufficient", "other"}:
            raise ExamBindingError("VIDEO_REVIEW_LABEL_INVALID", "视频关键帧标签无效。")
        if decision not in {"pending", "confirmed", "excluded"}:
            raise ExamBindingError("VIDEO_REVIEW_DECISION_INVALID", "视频关键帧复核判断无效。")
        try:
            frame_index = int(frame_index)
            timestamp_ms = int(timestamp_ms)
        except (TypeError, ValueError) as exc:
            raise ExamBindingError("VIDEO_KEYFRAME_POSITION_INVALID", "视频关键帧位置无效。") from exc
        if frame_index < 0 or timestamp_ms < 0:
            raise ExamBindingError("VIDEO_KEYFRAME_POSITION_INVALID", "视频关键帧位置不能小于零。")
        payload = {
            "exam_id": exam_id,
            "video_ai_run_id": run_id,
            "video_source_hash": source_hash,
            "keyframe_id": keyframe_id,
            "frame_index": frame_index,
            "timestamp_ms": timestamp_ms,
            "thumbnail_hash": thumbnail_hash,
            "label": label,
            "decision": decision,
            "note": note,
            "reviewer": reviewer,
            "training_candidate": bool(training_candidate),
        }
        entity_id = _new_id("video_review")
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO video_keyframe_reviews(
                    keyframe_review_id, exam_id, video_ai_run_id, video_source_hash, keyframe_id,
                    frame_index, timestamp_ms, thumbnail_hash, label, decision,
                    note, reviewer, training_candidate, content_hash, created_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id, exam_id, run_id, source_hash, keyframe_id, frame_index,
                    timestamp_ms, thumbnail_hash, label, decision, note, reviewer,
                    int(bool(training_candidate)), hash_payload(payload), timestamp, actor,
                ),
            )
            self._audit(
                connection,
                "video_keyframe_review.created",
                "video_keyframe_review",
                entity_id,
                exam_id,
                actor,
                {
                    "frame_index": frame_index,
                    "timestamp_ms": timestamp_ms,
                    "label": label,
                    "decision": decision,
                    "training_candidate": bool(training_candidate),
                    "video_ai_run_id": run_id,
                    "video_source_hash": source_hash,
                    "thumbnail_hash": thumbnail_hash,
                },
            )
            if training_candidate:
                candidate_payload = {
                    "exam_id": exam_id,
                    "source_type": "video_keyframe",
                    "source_review_id": entity_id,
                    "source_hash": source_hash,
                    "evidence_hash": thumbnail_hash,
                    "label": label,
                    "doctor_decision": decision,
                }
                candidate_id = _new_id("candidate")
                connection.execute(
                    """
                    INSERT INTO training_candidates(
                        candidate_id, exam_id, source_type, source_review_id,
                        source_hash, evidence_hash, label, doctor_decision,
                        qc_status, content_hash, created_at, created_by,
                        updated_at, updated_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                    """,
                    (
                        candidate_id, exam_id, "video_keyframe", entity_id,
                        source_hash, thumbnail_hash, label, decision,
                        hash_payload(candidate_payload), timestamp, actor,
                        timestamp, actor,
                    ),
                )
                self._audit(
                    connection,
                    "training_candidate.created",
                    "training_candidate",
                    candidate_id,
                    exam_id,
                    actor,
                    {
                        "source_type": "video_keyframe",
                        "source_review_id": entity_id,
                        "qc_status": "pending",
                    },
                )
        return self.get_video_keyframe_review(entity_id)

    def get_video_keyframe_review(self, keyframe_review_id: str) -> dict[str, Any]:
        keyframe_review_id = _required(keyframe_review_id, "VIDEO_REVIEW_NOT_FOUND", "未指定视频关键帧复核记录。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM video_keyframe_reviews WHERE keyframe_review_id = ?",
                (keyframe_review_id,),
            ).fetchone()
        if row is None:
            raise ExamBindingError("VIDEO_REVIEW_NOT_FOUND", "未找到视频关键帧复核记录。")
        return dict(row)

    def create_image_review_training_candidate(
        self,
        exam_id: str,
        review_id: str,
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        """Create a reviewed image candidate without starting or changing a model."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能建立训练候选。")
        review_id = _required(review_id, "REVIEW_NOT_FOUND", "未指定医生复核记录。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能建立训练候选。")
        review = self.get_review(review_id)
        if str(review.get("exam_id") or "") != exam_id:
            raise ExamBindingError("EXAM_MISMATCH", "医生复核不属于当前检查，不能建立训练候选。")
        ai_run_id = str(review.get("ai_run_id") or "")
        if not ai_run_id:
            raise ExamBindingError(
                "IMAGE_REVIEW_REQUIRED",
                "只有绑定图像 AI 运行的医生复核可以进入图像训练候选库。",
            )
        evidence = json.loads(str(review.get("evidence_json") or "{}"))
        decision = str(evidence.get("decision") or "")
        if decision == "pending":
            raise ExamBindingError(
                "REVIEW_DECISION_REQUIRED",
                "医生判断仍为待确认，不能进入训练候选库。",
            )
        doctor_clinical = json.loads(str(review.get("doctor_clinical_json") or "{}"))
        label = str(doctor_clinical.get("doctor_result") or decision or "not_documented")
        run = self.get_ai_run(ai_run_id)
        if str(run.get("exam_id") or "") != exam_id or str(run.get("status") or "") != "completed":
            raise ExamBindingError(
                "AI_RUN_MISMATCH",
                "医生复核引用的图像 AI 运行无效，不能进入训练候选库。",
            )
        with closing(self._connect()) as connection, connection:
            existing = connection.execute(
                """
                SELECT candidate_id FROM training_candidates
                WHERE source_type = 'image_review' AND source_review_id = ?
                """,
                (review_id,),
            ).fetchone()
            if existing is not None:
                return self.get_training_candidate(str(existing["candidate_id"]))
            payload = {
                "exam_id": exam_id,
                "source_type": "image_review",
                "source_review_id": review_id,
                "source_hash": str(run["source_hash"]),
                "evidence_hash": str(review["content_hash"]),
                "label": label,
                "doctor_decision": decision,
            }
            candidate_id = _new_id("candidate")
            timestamp = _now()
            connection.execute(
                """
                INSERT INTO training_candidates(
                    candidate_id, exam_id, source_type, source_review_id,
                    source_hash, evidence_hash, label, doctor_decision,
                    qc_status, content_hash, created_at, created_by,
                    updated_at, updated_by
                ) VALUES(?, ?, 'image_review', ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                """,
                (
                    candidate_id,
                    exam_id,
                    review_id,
                    payload["source_hash"],
                    payload["evidence_hash"],
                    label,
                    decision,
                    hash_payload(payload),
                    timestamp,
                    actor,
                    timestamp,
                    actor,
                ),
            )
            self._audit(
                connection,
                "training_candidate.created",
                "training_candidate",
                candidate_id,
                exam_id,
                actor,
                {
                    "source_type": "image_review",
                    "source_review_id": review_id,
                    "qc_status": "pending",
                },
            )
        return self.get_training_candidate(candidate_id)

    def list_video_keyframe_reviews(self, exam_id: str) -> list[dict[str, Any]]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取视频关键帧复核。")
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM video_keyframe_reviews WHERE exam_id = ? ORDER BY created_at, keyframe_review_id",
                (exam_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_reconstruction(
        self,
        exam_id: str,
        *,
        video_source_hash: str,
        result: Mapping[str, Any],
        actor: str = "local-user",
    ) -> dict[str, Any]:
        """Append a bounded relative-map result without touching image AI runs.

        The storage contract intentionally accepts only the current non-metric
        relative sparse-map mode. A future dense mesh needs a separate,
        independently verified admission path rather than a schema shortcut.
        """
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存空间重建记录。")
        source_hash = _required_hash(video_source_hash, "检查视频")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能保存空间重建记录。")
        self.get_exam(exam_id)
        self.assert_video_source_bound(exam_id, source_hash)
        result_data = dict(result or {})
        if str(result_data.get("state") or "") != "completed":
            raise ExamBindingError("RECONSTRUCTION_RESULT_INVALID", "仅能保存已完成的空间重建结果。")
        if bool(result_data.get("metric_scale_available")) or bool(result_data.get("mesh_generated")):
            raise ExamBindingError("RECONSTRUCTION_SCOPE_INVALID", "当前版本只能保存非计量相对点云，不允许保存网格或毫米尺度结论。")
        quality = result_data.get("reconstruction_quality")
        if not isinstance(quality, Mapping):
            raise ExamBindingError("RECONSTRUCTION_QUALITY_MISSING", "空间重建结果缺少质量门记录，已拒绝保存。")
        quality_state = str(quality.get("state") or "")
        if quality_state not in {"relative_map_candidate", "relative_map_only"}:
            raise ExamBindingError("RECONSTRUCTION_QUALITY_INVALID", "空间重建质量状态不允许写入病例库。")
        try:
            start_ms = int(result_data.get("source_window_start_ms"))
            end_ms = int(result_data.get("source_window_end_ms"))
            frame_count = int(result_data.get("frame_count_used"))
            accepted_pairs = int(result_data.get("accepted_pairs"))
            quality_score = float(quality.get("score"))
            valid_frames = int(quality.get("valid_frames"))
            checked_frames = int(quality.get("checked_frames"))
        except (TypeError, ValueError) as exc:
            raise ExamBindingError("RECONSTRUCTION_RESULT_INVALID", "空间重建结果字段格式无效。") from exc
        if (
            start_ms < 0 or end_ms <= start_ms or frame_count < 8 or accepted_pairs < 3
            or not math.isfinite(quality_score) or not 0 <= quality_score <= 100
            or valid_frames < 0 or checked_frames < valid_frames
        ):
            raise ExamBindingError("RECONSTRUCTION_RESULT_INVALID", "空间重建结果未满足保存边界。")
        result_data["source_video_sha256"] = source_hash
        record_id = _new_id("reconstruction")
        timestamp = _now()
        result_hash = hash_payload(result_data)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO reconstruction_records(
                    reconstruction_id, exam_id, video_source_hash,
                    source_window_start_ms, source_window_end_ms, frame_count_used,
                    accepted_pairs, calibration_used, metric_scale_available,
                    mesh_generated, quality_state, quality_score, valid_frames,
                    checked_frames, result_json, result_hash, created_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id, exam_id, source_hash, start_ms, end_ms, frame_count,
                    accepted_pairs, int(bool(result_data.get("calibration_used"))),
                    quality_state, quality_score, valid_frames, checked_frames,
                    _json(result_data), result_hash, timestamp, actor,
                ),
            )
            self._audit(
                connection,
                "reconstruction.recorded",
                "reconstruction",
                record_id,
                exam_id,
                actor,
                {
                    "video_source_hash": source_hash,
                    "result_hash": result_hash,
                    "quality_state": quality_state,
                    "frame_count_used": frame_count,
                    "accepted_pairs": accepted_pairs,
                },
            )
        return self.get_reconstruction_record(record_id)

    def get_reconstruction_record(self, reconstruction_id: str) -> dict[str, Any]:
        reconstruction_id = _required(reconstruction_id, "RECONSTRUCTION_NOT_FOUND", "未指定空间重建记录。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM reconstruction_records WHERE reconstruction_id = ?",
                (reconstruction_id,),
            ).fetchone()
        if row is None:
            raise ExamBindingError("RECONSTRUCTION_NOT_FOUND", "未找到空间重建记录。")
        return dict(row)

    def list_reconstruction_records(self, exam_id: str) -> list[dict[str, Any]]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取空间重建记录。")
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM reconstruction_records WHERE exam_id = ? ORDER BY created_at, reconstruction_id",
                (exam_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_training_candidate(self, candidate_id: str) -> dict[str, Any]:
        candidate_id = _required(candidate_id, "TRAINING_CANDIDATE_NOT_FOUND", "未指定训练候选记录。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM training_candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            raise ExamBindingError("TRAINING_CANDIDATE_NOT_FOUND", "未找到训练候选记录。")
        return dict(row)

    def list_training_candidates(
        self,
        *,
        exam_id: str | None = None,
        qc_status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        values: list[Any] = []
        if exam_id:
            clauses.append("exam_id = ?")
            values.append(str(exam_id))
        if qc_status:
            if qc_status not in {"pending", "approved", "rejected"}:
                raise ExamBindingError("TRAINING_QC_STATUS_INVALID", "训练候选质控状态无效。")
            clauses.append("qc_status = ?")
            values.append(qc_status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM training_candidates" + where + " ORDER BY created_at DESC, candidate_id DESC",
                values,
            ).fetchall()
        return [dict(row) for row in rows]

    def review_training_candidate(
        self,
        candidate_id: str,
        *,
        qc_status: str,
        qc_note: str,
        qc_by: str,
        dataset_version: str = "",
        actor: str = "local-user",
    ) -> dict[str, Any]:
        candidate = self.get_training_candidate(candidate_id)
        if qc_status not in {"approved", "rejected"}:
            raise ExamBindingError("TRAINING_QC_STATUS_INVALID", "质控只能选择批准或拒绝。")
        qc_note = _required(qc_note, "TRAINING_QC_NOTE_MISSING", "请填写训练候选质控依据。")
        qc_by = _required(qc_by, "TRAINING_QC_REVIEWER_MISSING", "请填写质控人员。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        version = str(dataset_version or "").strip()
        if qc_status == "approved":
            if candidate["doctor_decision"] == "pending":
                raise ExamBindingError("TRAINING_DOCTOR_DECISION_PENDING", "医生判断仍为待确认，不能批准进入训练数据集。")
            if not version or len(version) > 64 or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for char in version):
                raise ExamBindingError("DATASET_VERSION_INVALID", "批准候选时请填写由字母、数字、点、下划线或短横线组成的数据集版本。")
        else:
            version = ""
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT qc_status FROM training_candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
            if current is None:
                raise ExamBindingError("TRAINING_CANDIDATE_NOT_FOUND", "未找到训练候选记录。")
            if str(current["qc_status"]) != "pending":
                raise ExamBindingError("TRAINING_QC_ALREADY_COMPLETED", "该候选已经完成质控，不能覆盖原质控结论。")
            connection.execute(
                """
                UPDATE training_candidates
                SET qc_status = ?, qc_note = ?, qc_by = ?, qc_at = ?,
                    dataset_version = ?, updated_at = ?, updated_by = ?
                WHERE candidate_id = ?
                """,
                (qc_status, qc_note, qc_by, timestamp, version, timestamp, actor, candidate_id),
            )
            self._audit(
                connection,
                "training_candidate.qc_completed",
                "training_candidate",
                candidate_id,
                str(candidate["exam_id"]),
                actor,
                {"qc_status": qc_status, "dataset_version": version, "qc_by": qc_by},
            )
        return self.get_training_candidate(candidate_id)

    def create_training_candidate_export(
        self,
        dataset_version: str,
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        version = _required(dataset_version, "DATASET_VERSION_INVALID", "未指定要导出的数据集版本。")
        actor = _required(actor, "ACTOR_MISSING", "缺少导出操作人。")
        candidates = [
            row for row in self.list_training_candidates(qc_status="approved")
            if str(row.get("dataset_version") or "") == version
        ]
        if not candidates:
            raise ExamBindingError("TRAINING_EXPORT_EMPTY", "该数据集版本没有已批准的训练候选。")
        records = []
        for row in candidates:
            records.append({
                "candidate_id": str(row["candidate_id"]),
                "exam_reference_hash": hashlib.sha256(str(row["exam_id"]).encode("utf-8")).hexdigest(),
                "source_type": str(row["source_type"]),
                "source_hash": str(row["source_hash"]),
                "evidence_hash": str(row["evidence_hash"]),
                "label": str(row["label"]),
                "doctor_decision": str(row["doctor_decision"]),
                "qc_note": str(row["qc_note"]),
                "qc_by": str(row["qc_by"]),
                "qc_at": str(row["qc_at"]),
            })
        timestamp = _now()
        manifest = {
            "schema_version": "1.0",
            "dataset_version": version,
            "created_at": timestamp,
            "candidate_count": len(records),
            "records": records,
            "media_included": False,
            "media_notice": "本清单不包含患者图像或视频；训练前必须在授权环境中按哈希重新取证、脱敏并完成独立验证。",
            "model_action": "none",
            "notice": "该导出仅为医生复核后的训练候选清单，不会自动训练或替换模型。",
        }
        export_id = _new_id("training_export")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO training_candidate_exports(
                    export_id, dataset_version, candidate_count, manifest_json,
                    manifest_hash, created_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (export_id, version, len(records), _json(manifest), hash_payload(manifest), timestamp, actor),
            )
            self._audit(
                connection,
                "training_candidate.exported",
                "training_candidate_export",
                export_id,
                "",
                actor,
                {"dataset_version": version, "candidate_count": len(records)},
            )
        return {
            "export_id": export_id,
            "dataset_version": version,
            "candidate_count": len(records),
            "manifest": manifest,
            "manifest_hash": hash_payload(manifest),
            "created_at": timestamp,
        }

    def save_working_draft(
        self,
        exam_id: str,
        ai_run_id: str,
        media_id: str,
        draft: Mapping[str, Any],
        *,
        actor: str,
    ) -> dict[str, Any]:
        """Upsert a recoverable, case-bound review draft without creating a revision."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存复核草稿。")
        ai_run_id = _required(ai_run_id, "IMAGE_UNBOUND", "未指定图像分析记录，不能保存复核草稿。")
        media_id = _required(media_id, "MEDIA_UNBOUND", "未指定原始图像资料，不能保存复核草稿。")
        actor = _required(actor, "ACTOR_MISSING", "缺少草稿保存人，不能保存复核草稿。")
        if not isinstance(draft, Mapping):
            raise ExamBindingError("DRAFT_INVALID", "复核草稿格式无效，不能保存。")
        _, run, media = self._validated_ai_binding(
            exam_id, ai_run_id, media_id, verify_source_file=True
        )
        payload = dict(draft)
        payload.update(
            exam_id=exam_id,
            ai_run_id=run["ai_run_id"],
            media_id=media["media_id"],
        )
        draft_json = _json(payload)
        draft_hash = hash_payload(payload)
        actor_hash = self._actor_lookup_hash(actor)
        timestamp = _now()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    """
                    SELECT draft_id FROM working_drafts
                    WHERE exam_id = ? AND ai_run_id = ? AND actor_hash = ?
                    """,
                    (exam_id, ai_run_id, actor_hash),
                ).fetchone()
                if existing is None:
                    draft_id = _new_id("draft")
                    connection.execute(
                        """
                        INSERT INTO working_drafts(
                            draft_id, exam_id, media_id, ai_run_id, actor, actor_hash,
                            draft_json, draft_hash, created_at, updated_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            draft_id,
                            exam_id,
                            media_id,
                            ai_run_id,
                            actor,
                            actor_hash,
                            draft_json,
                            draft_hash,
                            timestamp,
                            timestamp,
                        ),
                    )
                    event_type = "review_draft.created"
                else:
                    draft_id = str(existing["draft_id"])
                    connection.execute(
                        """
                        UPDATE working_drafts
                        SET media_id = ?, draft_json = ?, draft_hash = ?, updated_at = ?
                        WHERE draft_id = ?
                        """,
                        (media_id, draft_json, draft_hash, timestamp, draft_id),
                    )
                    event_type = "review_draft.updated"
                self._audit(
                    connection,
                    event_type,
                    "working_draft",
                    draft_id,
                    exam_id,
                    actor,
                    {"ai_run_id": ai_run_id, "media_id": media_id, "draft_hash": draft_hash},
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_working_draft(exam_id, ai_run_id, actor) or {}

    def get_working_draft(
        self,
        exam_id: str,
        ai_run_id: str,
        actor: str,
    ) -> dict[str, Any] | None:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取复核草稿。")
        ai_run_id = _required(ai_run_id, "IMAGE_UNBOUND", "未指定图像分析记录，不能读取复核草稿。")
        actor = _required(actor, "ACTOR_MISSING", "缺少草稿保存人，不能读取复核草稿。")
        actor_hash = self._actor_lookup_hash(actor)
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT * FROM working_drafts
                WHERE exam_id = ? AND ai_run_id = ? AND actor_hash = ?
                """,
                (exam_id, ai_run_id, actor_hash),
            ).fetchone()
        return dict(row) if row is not None else None

    def clear_working_draft(
        self,
        exam_id: str,
        ai_run_id: str,
        actor: str,
    ) -> bool:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能清除复核草稿。")
        ai_run_id = _required(ai_run_id, "IMAGE_UNBOUND", "未指定图像分析记录，不能清除复核草稿。")
        actor = _required(actor, "ACTOR_MISSING", "缺少草稿保存人，不能清除复核草稿。")
        actor_hash = self._actor_lookup_hash(actor)
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT draft_id FROM working_drafts
                WHERE exam_id = ? AND ai_run_id = ? AND actor_hash = ?
                """,
                (exam_id, ai_run_id, actor_hash),
            ).fetchone()
            if row is None:
                return False
            draft_id = str(row["draft_id"])
            connection.execute("DELETE FROM working_drafts WHERE draft_id = ?", (draft_id,))
            self._audit(
                connection,
                "review_draft.cleared",
                "working_draft",
                draft_id,
                exam_id,
                actor,
                {"ai_run_id": ai_run_id},
            )
        return True

    def record_external_ai_draft(
        self,
        exam_id: str,
        ai_run_id: str,
        *,
        request_id: str,
        provider: str,
        model: str,
        purpose: str,
        prompt_version: str = "legacy-v1",
        service_identity: str = "legacy-service",
        input_hash: str,
        output_text: str,
        output_hash: str,
        actor: str,
    ) -> dict[str, Any]:
        """Persist one immutable cloud-assistance result without any credential."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能记录云端辅助结果。")
        ai_run_id = _required(ai_run_id, "AI_RUN_NOT_FOUND", "未指定 AI 运行，不能记录云端辅助结果。")
        request_id = _required(request_id, "EXTERNAL_AI_REQUEST_MISSING", "云端辅助请求编号为空。")
        provider = _required(provider, "EXTERNAL_AI_PROVIDER_MISSING", "云端辅助服务商为空。")
        model = _required(model, "EXTERNAL_AI_MODEL_MISSING", "云端辅助模型为空。")
        purpose = _required(purpose, "EXTERNAL_AI_PURPOSE_MISSING", "云端辅助用途为空。")
        prompt_version = _required(prompt_version, "EXTERNAL_AI_PROMPT_VERSION_MISSING", "云端辅助提示词版本为空。")
        if len(prompt_version) > 160 or not all(
            char.isascii() and (char.isalnum() or char in "._-") for char in prompt_version
        ):
            raise ExamBindingError("EXTERNAL_AI_PROMPT_VERSION_INVALID", "云端辅助提示词版本格式无效。")
        service_identity = _required(
            service_identity,
            "EXTERNAL_AI_SERVICE_IDENTITY_MISSING",
            "云端辅助服务身份为空。",
        )
        if len(service_identity) > 2048:
            raise ExamBindingError("EXTERNAL_AI_SERVICE_IDENTITY_INVALID", "云端辅助服务身份过长。")
        input_hash = _required_hash(input_hash, "云端辅助输入")
        output_hash = _required_hash(output_hash, "云端辅助输出")
        output_text = _required(output_text, "EXTERNAL_AI_OUTPUT_MISSING", "云端辅助输出为空。")
        actor = _required(actor, "ACTOR_MISSING", "缺少云端辅助操作人。")
        actual_output_hash = hashlib.sha256(output_text.encode("utf-8")).hexdigest()
        if actual_output_hash != output_hash:
            raise ExamBindingError("EXTERNAL_AI_OUTPUT_HASH_MISMATCH", "云端辅助输出哈希不匹配，已阻止保存。")
        draft_id = _new_id("external_ai_draft")
        timestamp = _now()
        payload = {
            "draft_id": draft_id,
            "request_id": request_id,
            "exam_id": exam_id,
            "ai_run_id": ai_run_id,
            "provider": provider,
            "model": model,
            "purpose": purpose,
            "prompt_version": prompt_version,
            "service_identity": service_identity,
            "input_hash": input_hash,
            "output_text": output_text,
            "output_hash": output_hash,
        }
        content_hash = _external_ai_draft_integrity_hash(payload)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                run = connection.execute(
                    "SELECT exam_id, status FROM ai_runs WHERE ai_run_id = ?", (ai_run_id,)
                ).fetchone()
                if run is None:
                    raise ExamBindingError("AI_RUN_NOT_FOUND", "当前 AI 运行不存在，不能记录云端辅助结果。")
                if str(run["exam_id"]) != exam_id:
                    raise ExamBindingError("AI_RUN_MISMATCH", "云端辅助结果与当前病例的 AI 运行不一致。")
                if str(run["status"]) != "completed":
                    raise ExamBindingError("AI_RUN_NOT_COMPLETED", "当前 AI 运行尚未完成，不能记录云端辅助结果。")
                connection.execute(
                    """
                    INSERT INTO external_ai_drafts(
                        draft_id, request_id, exam_id, ai_run_id, provider, model,
                        purpose, prompt_version, service_identity, input_hash, output_text, output_hash, content_hash,
                        created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        draft_id, request_id, exam_id, ai_run_id, provider, model,
                        purpose, prompt_version, service_identity, input_hash, output_text, output_hash, content_hash,
                        timestamp, actor,
                    ),
                )
                self._audit(
                    connection,
                    "external_ai.generated",
                    "external_ai_draft",
                    draft_id,
                    exam_id,
                    actor,
                    {
                        "request_id": request_id,
                        "ai_run_id": ai_run_id,
                        "provider": provider,
                        "model": model,
                        "purpose": purpose,
                        "prompt_version": prompt_version,
                        "service_identity": service_identity,
                        "input_hash": input_hash,
                        "output_hash": output_hash,
                        "content_hash": content_hash,
                    },
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_external_ai_draft(draft_id)

    def get_external_ai_draft(self, draft_id: str) -> dict[str, Any]:
        draft_id = _required(draft_id, "EXTERNAL_AI_DRAFT_NOT_FOUND", "未指定云端辅助草稿。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM external_ai_drafts WHERE draft_id = ?", (draft_id,)
            ).fetchone()
            source_row = None
            if row is None:
                source_row = connection.execute(
                    "SELECT * FROM external_ai_source_drafts WHERE draft_id = ?", (draft_id,)
                ).fetchone()
        if row is None and source_row is None:
            raise ExamBindingError("EXTERNAL_AI_DRAFT_NOT_FOUND", "未找到云端辅助草稿。")
        if source_row is not None:
            result = dict(source_row)
            expected = _external_ai_source_draft_integrity_hash(result)
            if expected != str(result.get("content_hash") or ""):
                raise ExamBindingError("EXTERNAL_AI_DRAFT_INTEGRITY_FAILED", "云端辅助草稿完整性校验失败。")
            return result
        if row is None:
            raise ExamBindingError("EXTERNAL_AI_DRAFT_NOT_FOUND", "未找到云端辅助草稿。")
        result = dict(row)
        expected = _external_ai_draft_integrity_hash(result)
        if expected != str(result.get("content_hash") or ""):
            raise ExamBindingError("EXTERNAL_AI_DRAFT_INTEGRITY_FAILED", "云端辅助草稿完整性校验失败。")
        return result

    def find_cached_external_ai_draft(
        self,
        exam_id: str,
        ai_run_id: str,
        *,
        provider: str,
        model: str,
        purpose: str,
        prompt_version: str,
        service_identity: str,
        input_hash: str,
    ) -> dict[str, Any] | None:
        """Find a prior immutable draft only when all evidence-affecting keys match."""
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT draft_id FROM external_ai_drafts
                WHERE exam_id = ? AND ai_run_id = ? AND provider = ? AND model = ?
                  AND purpose = ? AND prompt_version = ? AND service_identity = ? AND input_hash = ?
                ORDER BY created_at DESC, draft_id DESC
                LIMIT 1
                """,
                (exam_id, ai_run_id, provider, model, purpose, prompt_version, service_identity, input_hash),
            ).fetchone()
        return self.get_external_ai_draft(str(row["draft_id"])) if row is not None else None

    def record_external_ai_adoption(
        self,
        exam_id: str,
        ai_run_id: str,
        draft_id: str,
        *,
        decision: str,
        adopted_text_hash: str,
        actor: str,
    ) -> dict[str, Any]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能记录云端建议采纳。")
        ai_run_id = _required(ai_run_id, "AI_RUN_NOT_FOUND", "未指定 AI 运行，不能记录云端建议采纳。")
        draft_id = _required(draft_id, "EXTERNAL_AI_DRAFT_NOT_FOUND", "未指定云端辅助草稿。")
        decision = str(decision or "").strip().lower()
        if decision not in {"quoted", "rejected"}:
            raise ExamBindingError("EXTERNAL_AI_DECISION_INVALID", "云端辅助草稿只能记录为引用或排除。")
        adopted_text_hash = _required_hash(adopted_text_hash, "云端辅助引用文字")
        actor = _required(actor, "ACTOR_MISSING", "缺少云端辅助采纳操作人。")
        adoption_id = _new_id("external_ai_adoption")
        timestamp = _now()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                draft = connection.execute(
                    "SELECT * FROM external_ai_drafts WHERE draft_id = ?", (draft_id,)
                ).fetchone()
                if draft is None:
                    raise ExamBindingError("EXTERNAL_AI_DRAFT_NOT_FOUND", "未找到云端辅助草稿。")
                if str(draft["exam_id"]) != exam_id or str(draft["ai_run_id"]) != ai_run_id:
                    raise ExamBindingError("EXTERNAL_AI_BINDING_MISMATCH", "云端辅助草稿不属于当前病例和 AI 运行。")
                if decision == "quoted" and adopted_text_hash != str(draft["output_hash"]):
                    raise ExamBindingError(
                        "EXTERNAL_AI_ADOPTION_HASH_MISMATCH",
                        "云端辅助引用哈希与原始建议稿不一致，已阻止记录。",
                    )
                existing = connection.execute(
                    "SELECT * FROM external_ai_adoptions WHERE draft_id = ?",
                    (draft_id,),
                ).fetchone()
                if existing is not None:
                    same_adoption = (
                        str(existing["exam_id"]) == exam_id
                        and str(existing["ai_run_id"]) == ai_run_id
                        and str(existing["decision"]) == decision
                        and str(existing["adopted_text_hash"]) == adopted_text_hash
                    )
                    if not same_adoption:
                        raise ExamBindingError(
                            "EXTERNAL_AI_ADOPTION_CONFLICT",
                            "该 AI 建议稿已有不同的复核决定，请刷新病例后查看现有记录。",
                        )
                    connection.commit()
                    return dict(existing)
                connection.execute(
                    """
                    INSERT INTO external_ai_adoptions(
                        adoption_id, draft_id, exam_id, ai_run_id, decision,
                        adopted_text_hash, created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (adoption_id, draft_id, exam_id, ai_run_id, decision, adopted_text_hash, timestamp, actor),
                )
                self._audit(
                    connection,
                    "external_ai.quoted" if decision == "quoted" else "external_ai.rejected",
                    "external_ai_adoption",
                    adoption_id,
                    exam_id,
                    actor,
                    {
                        "draft_id": draft_id,
                        "ai_run_id": ai_run_id,
                        "decision": decision,
                        "adopted_text_hash": adopted_text_hash,
                        "output_hash": str(draft["output_hash"]),
                    },
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM external_ai_adoptions WHERE adoption_id = ?", (adoption_id,)
            ).fetchone()
        return dict(row) if row is not None else {}

    def validate_external_ai_review_links(
        self, exam_id: str, ai_run_id: str, draft_ids: list[str]
    ) -> list[dict[str, Any]]:
        validated: list[dict[str, Any]] = []
        seen: set[str] = set()
        with closing(self._connect()) as connection, connection:
            for raw_id in draft_ids:
                draft_id = _required(raw_id, "EXTERNAL_AI_DRAFT_NOT_FOUND", "云端辅助草稿编号为空。")
                if draft_id in seen:
                    continue
                seen.add(draft_id)
                row = connection.execute(
                    """
                    SELECT d.*, a.decision, a.adopted_text_hash, a.adoption_id
                    FROM external_ai_drafts d
                    JOIN external_ai_adoptions a ON a.draft_id = d.draft_id
                    WHERE d.draft_id = ?
                    """,
                    (draft_id,),
                ).fetchone()
                if row is None:
                    raise ExamBindingError("EXTERNAL_AI_ADOPTION_REQUIRED", "云端辅助草稿尚未记录医生引用，不能进入复核。")
                if str(row["exam_id"]) != exam_id or str(row["ai_run_id"]) != ai_run_id:
                    raise ExamBindingError("EXTERNAL_AI_BINDING_MISMATCH", "云端辅助草稿不属于当前病例和 AI 运行。")
                if str(row["decision"]) != "quoted":
                    raise ExamBindingError("EXTERNAL_AI_DRAFT_REJECTED", "已排除的云端辅助草稿不能进入医生复核。")
                item = dict(row)
                expected = _external_ai_draft_integrity_hash(item)
                if expected != str(item.get("content_hash") or ""):
                    raise ExamBindingError("EXTERNAL_AI_DRAFT_INTEGRITY_FAILED", "云端辅助草稿完整性校验失败。")
                if str(item["adopted_text_hash"]) != str(item["output_hash"]):
                    raise ExamBindingError("EXTERNAL_AI_ADOPTION_HASH_MISMATCH", "云端辅助引用记录与原始建议稿不一致。")
                validated.append(item)
        return validated

    @staticmethod
    def _normalize_external_ai_source(
        source_type: str,
        source_id: str,
        source_hash: str,
    ) -> tuple[str, str, str]:
        normalized_type = str(source_type or "").strip()
        if normalized_type not in {"image_ai", "ocr_document", "video_review_bundle"}:
            raise ExamBindingError("EXTERNAL_AI_SOURCE_TYPE_INVALID", "云端辅助证据来源类型无效。")
        normalized_id = _required(
            source_id,
            "EXTERNAL_AI_SOURCE_ID_MISSING",
            "云端辅助证据来源编号为空。",
        )
        normalized_hash = _required_hash(source_hash, "云端辅助证据来源")
        return normalized_type, normalized_id, normalized_hash

    def record_external_ai_source_draft(
        self,
        exam_id: str,
        *,
        source_type: str,
        source_id: str,
        source_hash: str,
        request_id: str,
        provider: str,
        model: str,
        purpose: str,
        prompt_version: str,
        service_identity: str,
        input_hash: str,
        output_text: str,
        output_hash: str,
        actor: str,
    ) -> dict[str, Any]:
        """Persist an immutable cloud draft bound to a verified evidence snapshot."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能记录云端辅助结果。")
        source_type, source_id, source_hash = self._normalize_external_ai_source(
            source_type, source_id, source_hash
        )
        request_id = _required(request_id, "EXTERNAL_AI_REQUEST_MISSING", "云端辅助请求编号为空。")
        provider = _required(provider, "EXTERNAL_AI_PROVIDER_MISSING", "云端辅助服务商为空。")
        model = _required(model, "EXTERNAL_AI_MODEL_MISSING", "云端辅助模型为空。")
        purpose = _required(purpose, "EXTERNAL_AI_PURPOSE_MISSING", "云端辅助用途为空。")
        prompt_version = _required(
            prompt_version,
            "EXTERNAL_AI_PROMPT_VERSION_MISSING",
            "云端辅助提示词版本为空。",
        )
        if len(prompt_version) > 160 or not all(
            char.isascii() and (char.isalnum() or char in "._-") for char in prompt_version
        ):
            raise ExamBindingError("EXTERNAL_AI_PROMPT_VERSION_INVALID", "云端辅助提示词版本格式无效。")
        service_identity = _required(
            service_identity,
            "EXTERNAL_AI_SERVICE_IDENTITY_MISSING",
            "云端辅助服务身份为空。",
        )
        if len(service_identity) > 2048:
            raise ExamBindingError("EXTERNAL_AI_SERVICE_IDENTITY_INVALID", "云端辅助服务身份过长。")
        input_hash = _required_hash(input_hash, "云端辅助输入")
        output_hash = _required_hash(output_hash, "云端辅助输出")
        output_text = _required(output_text, "EXTERNAL_AI_OUTPUT_MISSING", "云端辅助输出为空。")
        actor = _required(actor, "ACTOR_MISSING", "缺少云端辅助操作人。")
        if hashlib.sha256(output_text.encode("utf-8")).hexdigest() != output_hash:
            raise ExamBindingError("EXTERNAL_AI_OUTPUT_HASH_MISMATCH", "云端辅助输出哈希不匹配，已阻止保存。")
        draft_id = _new_id("external_ai_source_draft")
        timestamp = _now()
        payload = {
            "draft_id": draft_id,
            "request_id": request_id,
            "exam_id": exam_id,
            "source_type": source_type,
            "source_id": source_id,
            "source_hash": source_hash,
            "provider": provider,
            "model": model,
            "purpose": purpose,
            "prompt_version": prompt_version,
            "service_identity": service_identity,
            "input_hash": input_hash,
            "output_text": output_text,
            "output_hash": output_hash,
        }
        content_hash = _external_ai_source_draft_integrity_hash(payload)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if connection.execute(
                    "SELECT 1 FROM exams WHERE exam_id = ?", (exam_id,)
                ).fetchone() is None:
                    raise ExamBindingError("EXAM_NOT_FOUND", "当前病例不存在，不能记录云端辅助结果。")
                connection.execute(
                    """
                    INSERT INTO external_ai_source_drafts(
                        draft_id, request_id, exam_id, source_type, source_id, source_hash,
                        provider, model, purpose, prompt_version, service_identity,
                        input_hash, output_text, output_hash, content_hash, created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        draft_id, request_id, exam_id, source_type, source_id, source_hash,
                        provider, model, purpose, prompt_version, service_identity,
                        input_hash, output_text, output_hash, content_hash, timestamp, actor,
                    ),
                )
                self._audit(
                    connection,
                    "external_ai.generated",
                    "external_ai_source_draft",
                    draft_id,
                    exam_id,
                    actor,
                    {
                        "request_id": request_id,
                        "source_type": source_type,
                        "source_id": source_id,
                        "source_hash": source_hash,
                        "provider": provider,
                        "model": model,
                        "purpose": purpose,
                        "prompt_version": prompt_version,
                        "service_identity": service_identity,
                        "input_hash": input_hash,
                        "output_hash": output_hash,
                        "content_hash": content_hash,
                    },
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_external_ai_draft(draft_id)

    def find_cached_external_ai_source_draft(
        self,
        exam_id: str,
        *,
        source_type: str,
        source_id: str,
        source_hash: str,
        provider: str,
        model: str,
        purpose: str,
        prompt_version: str,
        service_identity: str,
        input_hash: str,
    ) -> dict[str, Any] | None:
        source_type, source_id, source_hash = self._normalize_external_ai_source(
            source_type, source_id, source_hash
        )
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT draft_id FROM external_ai_source_drafts
                WHERE exam_id = ? AND source_type = ? AND source_id = ? AND source_hash = ?
                  AND provider = ? AND model = ? AND purpose = ? AND prompt_version = ?
                  AND service_identity = ? AND input_hash = ?
                ORDER BY created_at DESC, draft_id DESC
                LIMIT 1
                """,
                (
                    exam_id, source_type, source_id, source_hash, provider, model,
                    purpose, prompt_version, service_identity, input_hash,
                ),
            ).fetchone()
        return self.get_external_ai_draft(str(row["draft_id"])) if row is not None else None

    def record_external_ai_source_adoption(
        self,
        exam_id: str,
        *,
        source_type: str,
        source_id: str,
        source_hash: str,
        draft_id: str,
        decision: str,
        adopted_text_hash: str,
        actor: str,
    ) -> dict[str, Any]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能记录云端建议采纳。")
        source_type, source_id, source_hash = self._normalize_external_ai_source(
            source_type, source_id, source_hash
        )
        draft_id = _required(draft_id, "EXTERNAL_AI_DRAFT_NOT_FOUND", "未指定云端辅助草稿。")
        decision = str(decision or "").strip().lower()
        if decision not in {"quoted", "rejected"}:
            raise ExamBindingError("EXTERNAL_AI_DECISION_INVALID", "云端辅助草稿只能记录为引用或排除。")
        adopted_text_hash = _required_hash(adopted_text_hash, "云端辅助引用文字")
        actor = _required(actor, "ACTOR_MISSING", "缺少云端辅助采纳操作人。")
        timestamp = _now()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                draft = connection.execute(
                    "SELECT * FROM external_ai_source_drafts WHERE draft_id = ?", (draft_id,)
                ).fetchone()
                if draft is None:
                    raise ExamBindingError("EXTERNAL_AI_DRAFT_NOT_FOUND", "未找到云端辅助草稿。")
                if (
                    str(draft["exam_id"]) != exam_id
                    or str(draft["source_type"]) != source_type
                    or str(draft["source_id"]) != source_id
                    or str(draft["source_hash"]).lower() != source_hash
                ):
                    raise ExamBindingError("EXTERNAL_AI_BINDING_MISMATCH", "云端辅助草稿不属于当前病例和证据来源。")
                if decision == "quoted" and adopted_text_hash != str(draft["output_hash"]):
                    raise ExamBindingError(
                        "EXTERNAL_AI_ADOPTION_HASH_MISMATCH",
                        "云端辅助引用哈希与原始建议稿不一致，已阻止记录。",
                    )
                existing = connection.execute(
                    "SELECT * FROM external_ai_source_adoptions WHERE draft_id = ?",
                    (draft_id,),
                ).fetchone()
                if existing is not None:
                    same = (
                        str(existing["exam_id"]) == exam_id
                        and str(existing["source_type"]) == source_type
                        and str(existing["source_id"]) == source_id
                        and str(existing["source_hash"]).lower() == source_hash
                        and str(existing["decision"]) == decision
                        and str(existing["adopted_text_hash"]) == adopted_text_hash
                    )
                    if not same:
                        raise ExamBindingError(
                            "EXTERNAL_AI_ADOPTION_CONFLICT",
                            "该 AI 建议稿已有不同的复核决定，请刷新病例后查看现有记录。",
                        )
                    connection.commit()
                    return dict(existing)
                adoption_id = _new_id("external_ai_source_adoption")
                payload = {
                    "adoption_id": adoption_id,
                    "draft_id": draft_id,
                    "exam_id": exam_id,
                    "source_type": source_type,
                    "source_id": source_id,
                    "source_hash": source_hash,
                    "decision": decision,
                    "adopted_text_hash": adopted_text_hash,
                }
                content_hash = _external_ai_source_adoption_integrity_hash(payload)
                connection.execute(
                    """
                    INSERT INTO external_ai_source_adoptions(
                        adoption_id, draft_id, exam_id, source_type, source_id, source_hash,
                        decision, adopted_text_hash, content_hash, created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        adoption_id, draft_id, exam_id, source_type, source_id, source_hash,
                        decision, adopted_text_hash, content_hash, timestamp, actor,
                    ),
                )
                self._audit(
                    connection,
                    "external_ai.quoted" if decision == "quoted" else "external_ai.rejected",
                    "external_ai_source_adoption",
                    adoption_id,
                    exam_id,
                    actor,
                    {**payload, "output_hash": str(draft["output_hash"]), "content_hash": content_hash},
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM external_ai_source_adoptions WHERE draft_id = ?", (draft_id,)
            ).fetchone()
        return dict(row) if row is not None else {}

    def validate_external_ai_source_review_links(
        self,
        exam_id: str,
        *,
        source_type: str,
        source_id: str,
        source_hash: str,
        draft_ids: list[str],
    ) -> list[dict[str, Any]]:
        source_type, source_id, source_hash = self._normalize_external_ai_source(
            source_type, source_id, source_hash
        )
        validated: list[dict[str, Any]] = []
        seen: set[str] = set()
        with closing(self._connect()) as connection, connection:
            for raw_id in draft_ids:
                draft_id = _required(raw_id, "EXTERNAL_AI_DRAFT_NOT_FOUND", "云端辅助草稿编号为空。")
                if draft_id in seen:
                    continue
                seen.add(draft_id)
                row = connection.execute(
                    """
                    SELECT d.*, a.decision, a.adopted_text_hash, a.adoption_id,
                           a.content_hash AS adoption_content_hash
                    FROM external_ai_source_drafts d
                    JOIN external_ai_source_adoptions a ON a.draft_id = d.draft_id
                    WHERE d.draft_id = ?
                    """,
                    (draft_id,),
                ).fetchone()
                if row is None:
                    raise ExamBindingError("EXTERNAL_AI_ADOPTION_REQUIRED", "云端辅助草稿尚未记录医生引用，不能进入复核。")
                item = dict(row)
                if (
                    str(item["exam_id"]) != exam_id
                    or str(item["source_type"]) != source_type
                    or str(item["source_id"]) != source_id
                    or str(item["source_hash"]).lower() != source_hash
                ):
                    raise ExamBindingError("EXTERNAL_AI_BINDING_MISMATCH", "云端辅助草稿不属于当前病例和证据来源。")
                if str(item["decision"]) != "quoted":
                    raise ExamBindingError("EXTERNAL_AI_DRAFT_REJECTED", "已排除的云端辅助草稿不能进入医生复核。")
                if _external_ai_source_draft_integrity_hash(item) != str(item.get("content_hash") or ""):
                    raise ExamBindingError("EXTERNAL_AI_DRAFT_INTEGRITY_FAILED", "云端辅助草稿完整性校验失败。")
                adoption_payload = {
                    "adoption_id": item["adoption_id"],
                    "draft_id": item["draft_id"],
                    "exam_id": item["exam_id"],
                    "source_type": item["source_type"],
                    "source_id": item["source_id"],
                    "source_hash": item["source_hash"],
                    "decision": item["decision"],
                    "adopted_text_hash": item["adopted_text_hash"],
                }
                if _external_ai_source_adoption_integrity_hash(adoption_payload) != str(
                    item.get("adoption_content_hash") or ""
                ):
                    raise ExamBindingError("EXTERNAL_AI_ADOPTION_INTEGRITY_FAILED", "云端辅助采纳记录完整性校验失败。")
                if str(item["adopted_text_hash"]) != str(item["output_hash"]):
                    raise ExamBindingError("EXTERNAL_AI_ADOPTION_HASH_MISMATCH", "云端辅助引用记录与原始建议稿不一致。")
                validated.append(item)
        return validated

    def _validate_review_targets(
        self,
        exam_id: str,
        lesion_id: str | None,
        ai_run_id: str | None,
    ) -> tuple[str, str]:
        self.get_exam(exam_id)
        normalized_lesion_id = str(lesion_id or "").strip()
        normalized_ai_run_id = str(ai_run_id or "").strip()
        if normalized_lesion_id:
            lesion = self.get_lesion(normalized_lesion_id)
            if lesion["exam_id"] != exam_id:
                raise ExamBindingError(
                    "EXAM_MISMATCH", "病灶记录不属于当前检查，不能创建医生复核。"
                )
            if normalized_ai_run_id and lesion["ai_run_id"] != normalized_ai_run_id:
                raise ExamBindingError(
                    "AI_RUN_MISMATCH", "病灶记录与医生复核引用的 AI 运行不一致。"
                )
            normalized_ai_run_id = lesion["ai_run_id"]
        if normalized_ai_run_id:
            self._validated_ai_binding(
                exam_id, normalized_ai_run_id, verify_source_file=True
            )
        return normalized_lesion_id, normalized_ai_run_id

    def create_review(
        self,
        exam_id: str,
        reviewer: str,
        conclusion: str,
        evidence: Any,
        *,
        doctor_clinical: Mapping[str, Any] | None = None,
        lesion_id: str | None = None,
        ai_run_id: str | None = None,
        sign_status: str = "draft",
        actor: str = "local-user",
        review_id: str | None = None,
        previous_review_id: str | None = None,
        training_candidate: bool = False,
    ) -> dict[str, Any]:
        """Create an immutable doctor-review revision."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存医生复核。")
        reviewer = _required(reviewer, "REVIEWER_MISSING", "未填写复核医生，不能保存。")
        conclusion = _required(conclusion, "REVIEW_CONCLUSION_MISSING", "复核结论为空，不能保存。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        sign_status = str(sign_status or "").strip().lower()
        if sign_status not in {"draft", "signed"}:
            raise ExamBindingError(
                "REVIEW_SIGN_STATUS_INVALID", "复核签署状态只能是 draft 或 signed。"
            )
        if evidence is None or evidence == "" or evidence == {} or evidence == []:
            raise ExamBindingError(
                "REVIEW_EVIDENCE_MISSING", "复核依据为空，不能保存医生复核。"
            )
        lesion_id, ai_run_id = self._validate_review_targets(
            exam_id, lesion_id, ai_run_id
        )
        training_decision = str(evidence.get("decision") or "") if isinstance(evidence, Mapping) else ""
        if training_candidate and not ai_run_id:
            raise ExamBindingError(
                "IMAGE_REVIEW_REQUIRED",
                "只有绑定图像 AI 运行的医生复核可以进入图像训练候选库。",
            )
        if training_candidate and training_decision == "pending":
            raise ExamBindingError(
                "REVIEW_DECISION_REQUIRED",
                "医生判断仍为待确认，不能进入训练候选库。",
            )

        entity_id = str(review_id or _new_id("review"))
        previous_id = str(previous_review_id or "").strip()
        evidence_json = _json(evidence)
        normalized_doctor_clinical = dict(doctor_clinical or {})
        doctor_clinical_json = _json(normalized_doctor_clinical)
        timestamp = _now()
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if previous_id:
                    previous = connection.execute(
                        "SELECT * FROM reviews WHERE review_id = ?", (previous_id,)
                    ).fetchone()
                    if previous is None:
                        raise ExamBindingError(
                            "REVIEW_NOT_FOUND", "未找到上一版医生复核记录。"
                        )
                    if previous["exam_id"] != exam_id:
                        raise ExamBindingError(
                            "EXAM_MISMATCH", "上一版医生复核不属于当前检查。"
                        )
                    if (previous["lesion_id"] or "") != lesion_id or (previous["ai_run_id"] or "") != ai_run_id:
                        raise ExamBindingError(
                            "REVIEW_TARGET_MISMATCH",
                            "医生复核修订不能更换病灶或 AI 运行绑定。",
                        )
                    latest = connection.execute(
                        """
                        SELECT review_id FROM reviews
                        WHERE root_review_id = ?
                        ORDER BY revision DESC LIMIT 1
                        """,
                        (previous["root_review_id"],),
                    ).fetchone()
                    if latest is None or latest["review_id"] != previous_id:
                        raise ExamBindingError(
                            "REVIEW_NOT_LATEST",
                            "只能从最新一版医生复核继续修订，已阻止产生分叉版本。",
                        )
                    root_id = previous["root_review_id"]
                    revision = int(previous["revision"]) + 1
                else:
                    existing_root = connection.execute(
                        """
                        SELECT review_id FROM reviews
                        WHERE exam_id = ?
                          AND COALESCE(ai_run_id, '') = ?
                          AND COALESCE(lesion_id, '') = ?
                        ORDER BY created_at DESC, revision DESC
                        LIMIT 1
                        """,
                        (exam_id, ai_run_id, lesion_id),
                    ).fetchone()
                    if existing_root is not None:
                        raise ExamBindingError(
                            "REVIEW_PRECONDITION_REQUIRED",
                            "当前检查已存在医生复核版本；请重新载入最新版本后继续修订。",
                        )
                    root_id = entity_id
                    revision = 1

                hash_content = {
                        "exam_id": exam_id,
                        "lesion_id": lesion_id,
                        "ai_run_id": ai_run_id,
                        "reviewer": reviewer,
                        "conclusion": conclusion,
                        "evidence": evidence,
                        "sign_status": sign_status,
                    }
                if normalized_doctor_clinical:
                    hash_content["doctor_clinical"] = normalized_doctor_clinical
                content_hash = hash_payload(hash_content)
                connection.execute(
                    """
                    INSERT INTO reviews(
                        review_id, root_review_id, previous_review_id, revision,
                        exam_id, lesion_id, ai_run_id, reviewer, conclusion,
                        evidence_json, doctor_clinical_json, sign_status, content_hash, signed_at,
                        created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        root_id,
                        previous_id or None,
                        revision,
                        exam_id,
                        lesion_id or None,
                        ai_run_id or None,
                        reviewer,
                        conclusion,
                        evidence_json,
                        doctor_clinical_json,
                        sign_status,
                        content_hash,
                        timestamp if sign_status == "signed" else "",
                        timestamp,
                        actor,
                    ),
                )
                self._audit(
                    connection,
                    "review.revised" if previous_id else "review.created",
                    "review",
                    entity_id,
                    exam_id,
                    actor,
                    {
                        "root_review_id": root_id,
                        "previous_review_id": previous_id,
                        "revision": revision,
                        "reviewer": reviewer,
                        "sign_status": sign_status,
                        "content_hash": content_hash,
                    },
                )
                if training_candidate:
                    run = connection.execute(
                        "SELECT source_hash FROM ai_runs WHERE ai_run_id = ?",
                        (ai_run_id,),
                    ).fetchone()
                    if run is None:
                        raise ExamBindingError(
                            "AI_RUN_NOT_FOUND",
                            "当前图像 AI 运行不存在，不能建立训练候选。",
                        )
                    candidate_payload = {
                        "exam_id": exam_id,
                        "source_type": "image_review",
                        "source_review_id": entity_id,
                        "source_hash": str(run["source_hash"]),
                        "evidence_hash": content_hash,
                        "label": str(
                            normalized_doctor_clinical.get("doctor_result")
                            or training_decision
                            or "not_documented"
                        ),
                        "doctor_decision": training_decision,
                    }
                    candidate_id = _new_id("candidate")
                    connection.execute(
                        """
                        INSERT INTO training_candidates(
                            candidate_id, exam_id, source_type, source_review_id,
                            source_hash, evidence_hash, label, doctor_decision,
                            qc_status, content_hash, created_at, created_by,
                            updated_at, updated_by
                        ) VALUES(?, ?, 'image_review', ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                        """,
                        (
                            candidate_id,
                            exam_id,
                            entity_id,
                            candidate_payload["source_hash"],
                            content_hash,
                            candidate_payload["label"],
                            training_decision,
                            hash_payload(candidate_payload),
                            timestamp,
                            actor,
                            timestamp,
                            actor,
                        ),
                    )
                    self._audit(
                        connection,
                        "training_candidate.created",
                        "training_candidate",
                        candidate_id,
                        exam_id,
                        actor,
                        {
                            "source_type": "image_review",
                            "source_review_id": entity_id,
                            "qc_status": "pending",
                        },
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_review(entity_id)

    def create_review_revision(
        self,
        previous_review_id: str,
        reviewer: str,
        conclusion: str,
        evidence: Any,
        *,
        doctor_clinical: Mapping[str, Any] | None = None,
        sign_status: str = "draft",
        actor: str = "local-user",
        review_id: str | None = None,
        training_candidate: bool = False,
    ) -> dict[str, Any]:
        previous = self.get_review(previous_review_id)
        return self.create_review(
            previous["exam_id"],
            reviewer,
            conclusion,
            evidence,
            doctor_clinical=doctor_clinical,
            lesion_id=previous["lesion_id"],
            ai_run_id=previous["ai_run_id"],
            sign_status=sign_status,
            actor=actor,
            review_id=review_id,
            previous_review_id=previous_review_id,
            training_candidate=training_candidate,
        )

    def get_review(self, review_id: str) -> dict[str, Any]:
        review_id = _required(review_id, "REVIEW_NOT_FOUND", "未指定医生复核记录。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM reviews WHERE review_id = ?", (review_id,)
            ).fetchone()
        if row is None:
            raise ExamBindingError("REVIEW_NOT_FOUND", "未找到医生复核记录。")
        return dict(row)

    def list_reviews(
        self,
        exam_id: str,
        *,
        lesion_id: str | None = None,
        ai_run_id: str | None = None,
        root_review_id: str | None = None,
    ) -> list[dict[str, Any]]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取医生复核。")
        clauses = ["exam_id = ?"]
        values: list[Any] = [exam_id]
        for column, value in (
            ("lesion_id", lesion_id),
            ("ai_run_id", ai_run_id),
            ("root_review_id", root_review_id),
        ):
            if value:
                clauses.append(f"{column} = ?")
                values.append(value)
        sql = "SELECT * FROM reviews WHERE " + " AND ".join(clauses) + " ORDER BY created_at, revision, rowid"
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(sql, values).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _report_content(
        content: Any,
        *,
        review_id: str = "",
        require_review_reference: bool = False,
    ) -> tuple[str, str]:
        if content is None or content == "" or content == {} or content == []:
            raise ExamBindingError("REPORT_CONTENT_MISSING", "报告内容为空，不能保存。")
        embedded_review_id = ""
        if isinstance(content, Mapping):
            embedded_review_id = str(content.get("review_id") or "").strip()
        if embedded_review_id and embedded_review_id != review_id:
            raise ExamBindingError(
                "REPORT_REVIEW_MISMATCH",
                "报告内容引用的医生复核与数据库绑定不一致。",
            )
        if require_review_reference and embedded_review_id != review_id:
            raise ExamBindingError(
                "REPORT_REVIEW_MISSING",
                "签署或更正报告内容必须明确引用本次已签署医生复核。",
            )
        return _json(content), hash_payload(content)

    def _validate_report_review(
        self,
        exam_id: str,
        review_id: str | None,
        *,
        require_signed: bool = False,
    ) -> str:
        self.get_exam(exam_id)
        normalized = str(review_id or "").strip()
        if require_signed and not normalized:
            raise ExamBindingError(
                "SIGNED_REVIEW_REQUIRED", "签署或更正报告必须绑定已签署的医生复核。"
            )
        if normalized:
            review = self.get_review(normalized)
            if review["exam_id"] != exam_id:
                raise ExamBindingError(
                    "EXAM_MISMATCH", "报告引用的医生复核不属于当前检查。"
                )
            if require_signed and review["sign_status"] != "signed":
                raise ExamBindingError(
                    "SIGNED_REVIEW_REQUIRED",
                    "签署或更正报告只能引用已签署的医生复核记录。",
                )
        return normalized

    @staticmethod
    def _contains_ocr_evidence(value: Any) -> bool:
        evidence_keys = {
            "ocr_document_id",
            "ocr_source_hash",
            "ocr_fields",
            "ocr_structured_fields",
            "raw_ocr_text",
            "raw_text",
            "extracted_text",
            "document_hash",
            "document_source_hash",
        }
        if isinstance(value, Mapping):
            for key, nested in value.items():
                normalized_key = str(key).strip().casefold()
                if normalized_key.startswith("ocr_") or normalized_key in evidence_keys:
                    return True
                if ExamStore._contains_ocr_evidence(nested):
                    return True
            return False
        if isinstance(value, (list, tuple)):
            return any(ExamStore._contains_ocr_evidence(item) for item in value)
        return False

    def _validate_report_fusion(
        self,
        exam_id: str,
        content: Any,
        fusion_confirmation_id: str | None,
    ) -> str:
        """Require an explicit, exact fusion confirmation when a report embeds OCR."""

        normalized_confirmation_id = str(fusion_confirmation_id or "").strip()
        if not isinstance(content, Mapping):
            if normalized_confirmation_id:
                raise ExamBindingError(
                    "FUSION_CONFIRMATION_UNEXPECTED",
                    "不含结构化图文资料的报告不能引用图文关联确认记录。",
                )
            return ""
        embedded_confirmation_id = str(content.get("fusion_confirmation_id") or "").strip()
        if embedded_confirmation_id != normalized_confirmation_id:
            raise ExamBindingError(
                "FUSION_CONFIRMATION_MISMATCH",
                "报告内容引用的图文关联确认与数据库写入参数不一致。",
            )
        ocr_document_id = str(content.get("ocr_document_id") or "").strip()
        has_ocr_evidence = self._contains_ocr_evidence(content)
        if not ocr_document_id:
            if has_ocr_evidence:
                raise ExamBindingError(
                    "OCR_DOCUMENT_REFERENCE_MISSING",
                    "报告包含 OCR 证据字段，但未绑定对应的 OCR 报告资料。",
                )
            if normalized_confirmation_id:
                raise ExamBindingError(
                    "FUSION_CONFIRMATION_UNEXPECTED",
                    "报告未引用 OCR 资料，不能引用图文关联确认记录。",
                )
            return ""
        if str(content.get("source_type") or "").strip() == "ocr_document":
            if normalized_confirmation_id:
                raise ExamBindingError(
                    "FUSION_CONFIRMATION_UNEXPECTED",
                    "仅含 OCR 报告事实的病例不需要图文关联确认。",
                )
            document = self.get_ocr_document(ocr_document_id)
            if str(document.get("exam_id") or "") != exam_id:
                raise ExamBindingError(
                    "OCR_DOCUMENT_EXAM_MISMATCH",
                    "报告引用的 OCR 资料不属于当前病例。",
                )
            expected = {
                "ocr_source_hash": str(document.get("source_hash") or "").strip().lower(),
                "ocr_extracted_text_hash": str(document.get("extracted_text_hash") or "").strip().lower(),
                "ocr_result_hash": str(document.get("result_hash") or "").strip().lower(),
            }
            if any(
                len(value) != 64
                or any(character not in "0123456789abcdef" for character in value)
                or str(content.get(key) or "").strip().lower() != value
                for key, value in expected.items()
            ):
                raise ExamBindingError(
                    "OCR_REPORT_BINDING_MISMATCH",
                    "报告引用的 OCR 原始资料或分析结果已变化，已阻止保存。",
                )
            return ""
        confirmation = self.validate_fusion_confirmation(
            exam_id,
            normalized_confirmation_id,
            media_id=str(content.get("media_id") or ""),
            ai_run_id=str(content.get("ai_run_id") or ""),
            ocr_document_id=ocr_document_id,
            exam_info_hash=str(content.get("exam_info_hash") or ""),
            media_source_hash=str(content.get("source_hash") or ""),
            document_source_hash=str(content.get("ocr_source_hash") or ""),
        )
        document = self.get_ocr_document(ocr_document_id)
        report_text_hash = str(content.get("ocr_extracted_text_hash") or "").strip().lower()
        try:
            confirmation_data = json.loads(confirmation.get("confirmation_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            confirmation_data = {}
        confirmed_text_hash = (
            str(confirmation_data.get("ocr_extracted_text_hash") or "").strip().lower()
            if isinstance(confirmation_data, Mapping)
            else ""
        )
        current_text_hash = str(document.get("extracted_text_hash") or "").strip().lower()
        if not report_text_hash or report_text_hash != current_text_hash or confirmed_text_hash != current_text_hash:
            raise ExamBindingError(
                "OCR_RESULT_CHANGED",
                "OCR识别文字与图文确认时的版本不一致，请重新确认后生成报告。",
            )
        return str(confirmation["confirmation_id"])

    def create_report(
        self,
        exam_id: str,
        content: Any,
        *,
        status: str = "draft",
        review_id: str | None = None,
        fusion_confirmation_id: str | None = None,
        signer: str = "",
        actor: str = "local-user",
        report_id: str | None = None,
    ) -> dict[str, Any]:
        """Create the immutable first revision of a report."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能保存报告。")
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        status = str(status or "").strip().lower()
        if status not in {"draft", "signed"}:
            raise ExamBindingError(
                "REPORT_STATUS_INVALID", "首版报告状态只能是 draft 或 signed。"
            )
        signer = str(signer or "").strip()
        if status == "signed" and not signer:
            raise ExamBindingError("REPORT_SIGNER_MISSING", "签署报告必须填写签署人。")
        review_id = self._validate_report_review(
            exam_id, review_id, require_signed=status == "signed"
        )
        content_json, content_hash = self._report_content(
            content,
            review_id=review_id,
            require_review_reference=status == "signed",
        )
        fusion_confirmation_id = self._validate_report_fusion(
            exam_id, content, fusion_confirmation_id
        )
        entity_id = str(report_id or _new_id("report"))
        timestamp = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO reports(
                    report_id, root_report_id, previous_report_id, revision,
                    exam_id, review_id, fusion_confirmation_id, status, content_json, content_hash,
                    signed_by, signed_at, created_at, created_by
                ) VALUES(?, ?, NULL, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_id,
                    entity_id,
                    exam_id,
                    review_id or None,
                    fusion_confirmation_id,
                    status,
                    content_json,
                    content_hash,
                    signer,
                    timestamp if status == "signed" else "",
                    timestamp,
                    actor,
                ),
            )
            self._audit(
                connection,
                "report.created",
                "report",
                entity_id,
                exam_id,
                actor,
                {
                    "root_report_id": entity_id,
                    "revision": 1,
                    "status": status,
                    "content_hash": content_hash,
                    "fusion_confirmation_id": fusion_confirmation_id,
                    "signed_by": signer,
                },
            )
        return self.get_report(entity_id)

    def create_report_revision(
        self,
        previous_report_id: str,
        content: Any = None,
        *,
        status: str,
        review_id: str | None = None,
        fusion_confirmation_id: str | None = None,
        signer: str = "",
        actor: str = "local-user",
        report_id: str | None = None,
    ) -> dict[str, Any]:
        """Append a report revision; signed rows are never updated in place."""

        previous_report_id = _required(
            previous_report_id, "REPORT_NOT_FOUND", "未指定上一版报告。"
        )
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        status = str(status or "").strip().lower()
        if status not in {"draft", "signed", "corrected", "archived"}:
            raise ExamBindingError("REPORT_STATUS_INVALID", "报告状态无效。")
        signer = str(signer or "").strip()
        entity_id = str(report_id or _new_id("report"))
        timestamp = _now()

        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                previous = connection.execute(
                    "SELECT * FROM reports WHERE report_id = ?", (previous_report_id,)
                ).fetchone()
                if previous is None:
                    raise ExamBindingError("REPORT_NOT_FOUND", "未找到上一版报告。")
                requested_review_id = (
                    str(previous["review_id"] or "") if review_id is None else review_id
                )
                requested_fusion_confirmation_id = (
                    str(previous["fusion_confirmation_id"] or "")
                    if fusion_confirmation_id is None
                    else fusion_confirmation_id
                )
                next_review_id = self._validate_report_review(
                    previous["exam_id"],
                    requested_review_id,
                    require_signed=status in {"signed", "corrected"},
                )
                latest = connection.execute(
                    """
                    SELECT report_id FROM reports
                    WHERE root_report_id = ?
                    ORDER BY revision DESC LIMIT 1
                    """,
                    (previous["root_report_id"],),
                ).fetchone()
                if latest is None or latest["report_id"] != previous_report_id:
                    raise ExamBindingError(
                        "REPORT_NOT_LATEST", "只能从最新一版报告继续修订。"
                    )

                allowed_transitions = {
                    "draft": {"draft", "signed"},
                    "signed": {"corrected", "archived"},
                    "corrected": {"corrected", "archived"},
                    "archived": set(),
                }
                if status not in allowed_transitions[previous["status"]]:
                    raise ExamBindingError(
                        "REPORT_TRANSITION_INVALID",
                        "报告状态转换无效；已签署报告只能新增更正版或归档版。",
                    )

                previous_content = json.loads(previous["content_json"])
                next_content = previous_content if content is None else content
                content_json, content_hash = self._report_content(
                    next_content,
                    review_id=next_review_id,
                    require_review_reference=status in {"signed", "corrected"},
                )
                next_fusion_confirmation_id = self._validate_report_fusion(
                    previous["exam_id"],
                    next_content,
                    requested_fusion_confirmation_id,
                )
                if status == "archived" and content_hash != previous["content_hash"]:
                    raise ExamBindingError(
                        "REPORT_ARCHIVE_CONTENT_CHANGED", "归档版不能改写原报告内容。"
                    )
                if status == "corrected" and content_hash == previous["content_hash"]:
                    raise ExamBindingError(
                        "REPORT_CORRECTION_UNCHANGED", "更正版内容与上一版相同，无需生成更正版。"
                    )
                if status in {"signed", "corrected"} and not signer:
                    raise ExamBindingError(
                        "REPORT_SIGNER_MISSING", "签署或更正报告必须填写签署人。"
                    )
                if status == "archived" and not signer:
                    signer = previous["signed_by"]
                if status == "archived" and (
                    previous["status"] not in {"signed", "corrected"}
                    or not str(previous["signed_by"] or "").strip()
                    or not str(previous["signed_at"] or "").strip()
                ):
                    raise ExamBindingError(
                        "SIGNED_REPORT_REQUIRED",
                        "只有已签署或已更正的报告才能归档。",
                    )

                revision = int(previous["revision"]) + 1
                signed_at = timestamp if status in {"signed", "corrected"} else previous["signed_at"]
                connection.execute(
                    """
                INSERT INTO reports(
                    report_id, root_report_id, previous_report_id, revision,
                    exam_id, review_id, fusion_confirmation_id, status, content_json, content_hash,
                    signed_by, signed_at, created_at, created_by
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entity_id,
                        previous["root_report_id"],
                        previous_report_id,
                        revision,
                        previous["exam_id"],
                        next_review_id or None,
                        next_fusion_confirmation_id,
                        status,
                        content_json,
                        content_hash,
                        signer,
                        signed_at,
                        timestamp,
                        actor,
                    ),
                )
                self._audit(
                    connection,
                    f"report.{status}",
                    "report",
                    entity_id,
                    previous["exam_id"],
                    actor,
                    {
                        "root_report_id": previous["root_report_id"],
                        "previous_report_id": previous_report_id,
                        "revision": revision,
                        "status": status,
                        "review_id": next_review_id,
                        "fusion_confirmation_id": next_fusion_confirmation_id,
                        "content_hash": content_hash,
                        "signed_by": signer,
                    },
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_report(entity_id)

    def sign_report(
        self,
        report_id: str,
        signer: str,
        *,
        review_id: str | None = None,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        return self.create_report_revision(
            report_id,
            status="signed",
            review_id=review_id,
            signer=signer,
            actor=actor,
        )

    def sign_review_and_report_revision(
        self,
        previous_review_id: str,
        reviewer: str,
        conclusion: str,
        evidence: Any,
        previous_report_id: str,
        content: Mapping[str, Any],
        *,
        doctor_clinical: Mapping[str, Any] | None = None,
        signer: str,
        fusion_confirmation_id: str | None = None,
        archive: bool = False,
        actor: str = "local-user",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Atomically append a signed review and its signed report revision."""

        previous_review_id = _required(
            previous_review_id, "REVIEW_NOT_FOUND", "未指定待签署的医生复核草稿。"
        )
        previous_report_id = _required(
            previous_report_id, "REPORT_NOT_FOUND", "未指定待签署的报告草稿。"
        )
        reviewer = _required(reviewer, "REVIEWER_MISSING", "签署前必须填写复核医生。")
        signer = _required(signer, "REPORT_SIGNER_MISSING", "签署报告必须填写签署人。")
        conclusion = _required(
            conclusion, "REVIEW_CONCLUSION_MISSING", "复核结论为空，不能签署。"
        )
        actor = _required(actor, "ACTOR_MISSING", "缺少操作人，不能写入审计记录。")
        if evidence is None or evidence == "" or evidence == {} or evidence == []:
            raise ExamBindingError("REVIEW_EVIDENCE_MISSING", "复核依据为空，不能签署。")
        previous_review = self.get_review(previous_review_id)
        lesion_id, ai_run_id = self._validate_review_targets(
            previous_review["exam_id"],
            previous_review["lesion_id"],
            previous_review["ai_run_id"],
        )
        review_id = _new_id("review")
        report_id = _new_id("report")
        final_report_id = report_id
        timestamp = _now()

        next_content = dict(content)
        next_content["review_id"] = review_id
        content_json, report_content_hash = self._report_content(
            next_content,
            review_id=review_id,
            require_review_reference=True,
        )
        fusion_confirmation_id = self._validate_report_fusion(
            previous_review["exam_id"], next_content, fusion_confirmation_id
        )
        evidence_json = _json(evidence)
        if doctor_clinical is None:
            raw_doctor_clinical = str(previous_review.get("doctor_clinical_json") or "{}").strip()
            try:
                decoded_doctor_clinical = json.loads(raw_doctor_clinical)
            except json.JSONDecodeError as exc:
                raise ExamBindingError(
                    "REVIEW_CLINICAL_DATA_INVALID", "医生结构化复核数据损坏，不能签署。"
                ) from exc
            normalized_doctor_clinical = (
                dict(decoded_doctor_clinical) if isinstance(decoded_doctor_clinical, Mapping) else {}
            )
        else:
            normalized_doctor_clinical = dict(doctor_clinical)
        doctor_clinical_json = _json(normalized_doctor_clinical)
        review_hash_content = {
                "exam_id": previous_review["exam_id"],
                "lesion_id": lesion_id,
                "ai_run_id": ai_run_id,
                "reviewer": reviewer,
                "conclusion": conclusion,
                "evidence": evidence,
                "sign_status": "signed",
            }
        if normalized_doctor_clinical:
            review_hash_content["doctor_clinical"] = normalized_doctor_clinical
        review_content_hash = hash_payload(review_hash_content)

        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                review_row = connection.execute(
                    "SELECT * FROM reviews WHERE review_id = ?", (previous_review_id,)
                ).fetchone()
                report_row = connection.execute(
                    "SELECT * FROM reports WHERE report_id = ?", (previous_report_id,)
                ).fetchone()
                if review_row is None:
                    raise ExamBindingError("REVIEW_NOT_FOUND", "未找到待签署的医生复核草稿。")
                if report_row is None:
                    raise ExamBindingError("REPORT_NOT_FOUND", "未找到待签署的报告草稿。")
                if review_row["exam_id"] != report_row["exam_id"]:
                    raise ExamBindingError("EXAM_MISMATCH", "医生复核与报告草稿不属于同一检查。")
                if review_row["sign_status"] != "draft" or report_row["status"] != "draft":
                    raise ExamBindingError(
                        "DRAFT_REQUIRED", "只能从最新的医生复核草稿和报告草稿执行签署。"
                    )
                if str(report_row["review_id"] or "") != previous_review_id:
                    raise ExamBindingError(
                        "REPORT_REVIEW_MISMATCH", "报告草稿没有绑定当前医生复核草稿。"
                    )
                if str(report_row["fusion_confirmation_id"] or "") != fusion_confirmation_id:
                    raise ExamBindingError(
                        "FUSION_CONFIRMATION_MISMATCH",
                        "报告草稿与待签署内容引用的图文关联确认记录不一致。",
                    )
                latest_review = connection.execute(
                    "SELECT review_id FROM reviews WHERE root_review_id = ? ORDER BY revision DESC LIMIT 1",
                    (review_row["root_review_id"],),
                ).fetchone()
                latest_report = connection.execute(
                    "SELECT report_id FROM reports WHERE root_report_id = ? ORDER BY revision DESC LIMIT 1",
                    (report_row["root_report_id"],),
                ).fetchone()
                if latest_review is None or latest_review["review_id"] != previous_review_id:
                    raise ExamBindingError("REVIEW_NOT_LATEST", "医生复核草稿不是最新版本。")
                if latest_report is None or latest_report["report_id"] != previous_report_id:
                    raise ExamBindingError("REPORT_NOT_LATEST", "报告草稿不是最新版本。")

                review_revision = int(review_row["revision"]) + 1
                report_revision = int(report_row["revision"]) + 1
                connection.execute(
                    """
                    INSERT INTO reviews(
                        review_id, root_review_id, previous_review_id, revision,
                        exam_id, lesion_id, ai_run_id, reviewer, conclusion,
                        evidence_json, doctor_clinical_json, sign_status, content_hash, signed_at,
                        created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'signed', ?, ?, ?, ?)
                    """,
                    (
                        review_id,
                        review_row["root_review_id"],
                        previous_review_id,
                        review_revision,
                        review_row["exam_id"],
                        lesion_id or None,
                        ai_run_id or None,
                        reviewer,
                        conclusion,
                        evidence_json,
                        doctor_clinical_json,
                        review_content_hash,
                        timestamp,
                        timestamp,
                        actor,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO reports(
                        report_id, root_report_id, previous_report_id, revision,
                        exam_id, review_id, fusion_confirmation_id, status, content_json, content_hash,
                        signed_by, signed_at, created_at, created_by
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, 'signed', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report_id,
                        report_row["root_report_id"],
                        previous_report_id,
                        report_revision,
                        report_row["exam_id"],
                        review_id,
                        fusion_confirmation_id,
                        content_json,
                        report_content_hash,
                        signer,
                        timestamp,
                        timestamp,
                        actor,
                    ),
                )
                self._audit(
                    connection,
                    "review.revised",
                    "review",
                    review_id,
                    review_row["exam_id"],
                    actor,
                    {
                        "root_review_id": review_row["root_review_id"],
                        "previous_review_id": previous_review_id,
                        "revision": review_revision,
                        "sign_status": "signed",
                        "content_hash": review_content_hash,
                    },
                )
                self._audit(
                    connection,
                    "report.signed",
                    "report",
                    report_id,
                    report_row["exam_id"],
                    actor,
                    {
                        "root_report_id": report_row["root_report_id"],
                        "previous_report_id": previous_report_id,
                        "revision": report_revision,
                        "review_id": review_id,
                        "fusion_confirmation_id": fusion_confirmation_id,
                        "content_hash": report_content_hash,
                        "signed_by": signer,
                    },
                )
                if archive:
                    archived_report_id = _new_id("report")
                    archive_revision = report_revision + 1
                    connection.execute(
                        """
                        INSERT INTO reports(
                            report_id, root_report_id, previous_report_id, revision,
                            exam_id, review_id, fusion_confirmation_id, status, content_json, content_hash,
                            signed_by, signed_at, created_at, created_by
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, 'archived', ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            archived_report_id,
                            report_row["root_report_id"],
                            report_id,
                            archive_revision,
                            report_row["exam_id"],
                            review_id,
                            fusion_confirmation_id,
                            content_json,
                            report_content_hash,
                            signer,
                            timestamp,
                            timestamp,
                            actor,
                        ),
                    )
                    self._audit(
                        connection,
                        "report.archived",
                        "report",
                        archived_report_id,
                        report_row["exam_id"],
                        actor,
                        {
                            "root_report_id": report_row["root_report_id"],
                            "previous_report_id": report_id,
                            "revision": archive_revision,
                            "review_id": review_id,
                            "fusion_confirmation_id": fusion_confirmation_id,
                            "content_hash": report_content_hash,
                            "signed_by": signer,
                        },
                    )
                    final_report_id = archived_report_id
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_review(review_id), self.get_report(final_report_id)

    def correct_report(
        self,
        report_id: str,
        content: Any,
        signer: str,
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        return self.create_report_revision(
            report_id,
            content,
            status="corrected",
            signer=signer,
            actor=actor,
        )

    def archive_report(
        self,
        report_id: str,
        *,
        actor: str = "local-user",
    ) -> dict[str, Any]:
        return self.create_report_revision(report_id, status="archived", actor=actor)

    def get_report(self, report_id: str) -> dict[str, Any]:
        report_id = _required(report_id, "REPORT_NOT_FOUND", "未指定报告记录。")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM reports WHERE report_id = ?", (report_id,)
            ).fetchone()
        if row is None:
            raise ExamBindingError("REPORT_NOT_FOUND", "未找到报告记录。")
        return dict(row)

    def list_reports(
        self,
        exam_id: str,
        *,
        status: str | None = None,
        review_id: str | None = None,
        root_report_id: str | None = None,
    ) -> list[dict[str, Any]]:
        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取报告。")
        clauses = ["exam_id = ?"]
        values: list[Any] = [exam_id]
        for column, value in (
            ("status", status),
            ("review_id", review_id),
            ("root_report_id", root_report_id),
        ):
            if value:
                clauses.append(f"{column} = ?")
                values.append(value)
        sql = "SELECT * FROM reports WHERE " + " AND ".join(clauses) + " ORDER BY created_at, revision, rowid"
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(sql, values).fetchall()
        return [dict(row) for row in rows]

    def list_exams(self, *, limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
        """Return recent exam rows for a local case queue.

        This is a read-only public query used by the desktop adapter.  It does
        not change exam identity, evidence bindings, revisions, or audit data.
        """

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 至 500 之间的整数。")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset 必须是非负整数。")
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT * FROM exams
                ORDER BY updated_at DESC, created_at DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_media(self, exam_id: str) -> list[dict[str, Any]]:
        """Return media bound to one exam without changing source bindings."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取图像资料。")
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM media WHERE exam_id = ? ORDER BY created_at, rowid",
                (exam_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_ocr_documents(self, exam_id: str) -> list[dict[str, Any]]:
        """Return OCR-document metadata bound to one exam."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取 OCR 报告资料。")
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM ocr_documents WHERE exam_id = ? ORDER BY created_at, rowid",
                (exam_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_ai_runs(self, exam_id: str) -> list[dict[str, Any]]:
        """Return immutable AI-run rows bound to one exam."""

        exam_id = _required(exam_id, "EXAM_UNBOUND", "未指定检查，不能读取 AI 分析记录。")
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM ai_runs WHERE exam_id = ? ORDER BY created_at, rowid",
                (exam_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def count(self, table: str) -> int:
        allowed = {
            "exams",
            "media",
            "ocr_documents",
            "ai_runs",
            "fusion_confirmations",
            "lesions",
            "reviews",
            "reports",
            "audit_events",
            "working_drafts",
        }
        if table not in allowed:
            raise ValueError(f"Unsupported table: {table}")
        with closing(self._connect()) as connection, connection:
            return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

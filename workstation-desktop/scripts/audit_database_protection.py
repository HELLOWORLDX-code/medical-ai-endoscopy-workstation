from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys


# Release audit policy is intentionally independent from ExamStore's runtime
# map so an implementation omission cannot make its own audit pass.
AUDITED_PROTECTED_COLUMNS = {
    "exams": ("patient_id", "accession_number", "exam_time", "exam_info_json", "created_by", "updated_by"),
    "media": ("source_path", "metadata_json", "created_by", "updated_by"),
    "ocr_documents": ("source_path", "metadata_json", "created_by", "updated_by"),
    "ai_runs": ("result_json", "created_by", "updated_by"),
    "fusion_confirmations": ("confirmation_json", "confirmed_by"),
    "lesions": ("label", "box_json", "attributes_json", "created_by"),
    "reviews": ("reviewer", "conclusion", "evidence_json", "created_by"),
    "video_keyframe_reviews": ("label", "decision", "note", "reviewer", "created_by"),
    "training_candidates": ("label", "doctor_decision", "qc_note", "qc_by", "created_by", "updated_by"),
    "training_candidate_exports": ("manifest_json", "created_by"),
    "reports": ("content_json", "signed_by", "created_by"),
    "audit_events": ("details_json", "created_by"),
    "working_drafts": ("actor", "draft_json"),
    "external_ai_drafts": ("output_text", "created_by"),
    "external_ai_adoptions": ("created_by",),
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Count protected and plaintext clinical SQLite values.")
    parser.add_argument("--database", required=True)
    parser.add_argument("--legacy-root", required=True)
    parser.add_argument("--require-encrypted", action="store_true")
    args = parser.parse_args()

    database = Path(args.database).expanduser().resolve()
    legacy_root = Path(args.legacy_root).expanduser().resolve()
    if not database.is_file() or not legacy_root.is_dir():
        raise SystemExit("Database or preserved business root is missing.")

    sys.path.insert(0, str(legacy_root))
    from core.data_protection import PROTECTED_PREFIX

    totals = {
        "protected_table_rows": 0,
        "nonempty_sensitive_values": 0,
        "encrypted_values": 0,
        "plaintext_values": 0,
    }
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "schema_meta" in tables:
            metadata = dict(
                connection.execute(
                    "SELECT key, value FROM schema_meta WHERE key IN ('schema_version', 'data_protection')"
                )
            )
            totals["schema_version"] = metadata.get("schema_version", "")
            totals["data_protection"] = metadata.get("data_protection", "")
        for table, columns in AUDITED_PROTECTED_COLUMNS.items():
            if table not in tables:
                continue
            totals["protected_table_rows"] += int(
                connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
            available = {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
            for column in columns:
                if column not in available:
                    continue
                total, encrypted = connection.execute(
                    f'''SELECT COUNT(*),
                        SUM(CASE WHEN CAST("{column}" AS TEXT) LIKE ? THEN 1 ELSE 0 END)
                        FROM "{table}"
                        WHERE "{column}" IS NOT NULL AND CAST("{column}" AS TEXT) <> '' ''',
                    (PROTECTED_PREFIX + "%",),
                ).fetchone()
                totals["nonempty_sensitive_values"] += int(total or 0)
                totals["encrypted_values"] += int(encrypted or 0)
    finally:
        connection.close()

    totals["plaintext_values"] = totals["nonempty_sensitive_values"] - totals["encrypted_values"]
    print(json.dumps(totals, ensure_ascii=True, sort_keys=True))
    if args.require_encrypted and totals["plaintext_values"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

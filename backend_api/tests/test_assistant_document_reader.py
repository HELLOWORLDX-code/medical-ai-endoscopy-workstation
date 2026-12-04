from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend_api.app import create_app
from backend_api.document_reader import extract_document_text
from backend_api.media_grants import LocalFileGrantStore


class AssistantDocumentReaderTests(unittest.TestCase):
    def test_text_document_is_granted_and_extracted_locally(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "reference.md"
            path.write_text("# 复核要点\n结肠息肉建议结合病理结果复核。", encoding="utf-8")
            grant = LocalFileGrantStore().grant(str(path))
            result = extract_document_text(path)

        self.assertEqual(grant.media_kind, "document")
        self.assertEqual(result["document_kind"], "text")
        self.assertIn("结肠息肉", result["text"])

    def test_word_and_excel_are_extracted_with_bounded_structure(self) -> None:
        from docx import Document
        from openpyxl import Workbook

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            word_path = root / "reference.docx"
            document = Document()
            document.add_paragraph("检查所见：结肠息肉待复核")
            document.save(word_path)

            excel_path = root / "reference.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.title = "复核清单"
            worksheet.append(["项目", "内容"])
            worksheet.append(["病灶", "息肉候选"])
            workbook.save(excel_path)

            grants = LocalFileGrantStore()
            self.assertEqual(grants.grant(str(word_path)).media_kind, "document")
            self.assertEqual(grants.grant(str(excel_path)).media_kind, "document")
            self.assertIn("结肠息肉", extract_document_text(word_path)["text"])
            self.assertIn("复核清单", extract_document_text(excel_path)["text"])

    def test_unknown_binary_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "unsafe.txt"
            path.write_bytes(b"\x00\x01\x02\x03")
            with self.assertRaises(ValueError):
                LocalFileGrantStore().grant(str(path))

    def test_local_api_extracts_only_an_explicitly_granted_document(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "reference.txt"
            path.write_text("医学复核资料", encoding="utf-8")
            client = TestClient(create_app(api_token="document-test-token"))
            headers = {"X-Workstation-Token": "document-test-token"}
            grant_response = client.post(
                "/api/v1/media/grants",
                headers=headers,
                json={"source_path": str(path.resolve())},
            )
            self.assertEqual(grant_response.status_code, 200)
            grant = grant_response.json()
            self.assertEqual(grant["media_kind"], "document")

            extract_response = client.post(
                "/api/v1/documents/extract",
                headers=headers,
                json={"source_grant_id": grant["grant_id"]},
            )
            self.assertEqual(extract_response.status_code, 200)
            self.assertIn("医学复核资料", extract_response.json()["text"])


if __name__ == "__main__":
    unittest.main()

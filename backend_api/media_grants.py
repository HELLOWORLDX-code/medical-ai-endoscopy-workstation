"""In-memory local-file grants for a future Tauri file-picker bridge."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import secrets
import shutil
import threading
import time
import zipfile

from .schemas import ApiErrorCode


_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
_VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm"}
_DOCUMENT_EXTENSIONS = {".txt", ".md", ".json", ".csv", ".docx", ".xlsx"}
_MAX_TASK_LEASE_SECONDS = 6 * 60 * 60 + 30 * 60


@dataclass(frozen=True)
class LocalFileGrant:
    grant_id: str
    path: Path
    media_kind: str
    size: int
    modified_ns: int
    fingerprint: str
    expires_at: float


class LocalFileGrantStore:
    """Accept only paths explicitly granted by the desktop shell.

    Grants are process-local and expire, so a raw HTTP caller cannot turn the
    local FastAPI service into an arbitrary file reader.
    """

    def __init__(self, lifetime_seconds: int = 15 * 60) -> None:
        self._lifetime_seconds = lifetime_seconds
        self._grants: dict[str, LocalFileGrant] = {}
        self._lock = threading.Lock()

    def grant(self, selected_path: str) -> LocalFileGrant:
        path = Path(selected_path).expanduser().resolve()
        if not path.exists() or not path.is_file():
            raise ValueError("所选资料不存在或不是常规文件。")
        suffix = path.suffix.lower()
        if suffix not in _IMAGE_EXTENSIONS | _VIDEO_EXTENSIONS | _DOCUMENT_EXTENSIONS | {".pdf"}:
            raise ValueError("仅支持常用图片、视频、PDF、文本、Word 和 Excel 文件。")
        stat = path.stat()
        maximum_size = (
            2 * 1024 * 1024 * 1024
            if suffix in _VIDEO_EXTENSIONS
            else 25 * 1024 * 1024
            if suffix in {".pdf", ".docx", ".xlsx"}
            else 5 * 1024 * 1024
            if suffix in _DOCUMENT_EXTENSIONS
            else 100 * 1024 * 1024
        )
        if stat.st_size > maximum_size:
            limit = "2 GB" if suffix in _VIDEO_EXTENSIONS else "25 MB" if suffix in {".pdf", ".docx", ".xlsx"} else "5 MB" if suffix in _DOCUMENT_EXTENSIONS else "100 MB"
            raise ValueError(f"所选资料超过 {limit}，暂不允许导入。")
        media_kind = _sniff_media_kind(path)
        expected_kind = "video" if suffix in _VIDEO_EXTENSIONS else "report" if suffix == ".pdf" else "document" if suffix in _DOCUMENT_EXTENSIONS else "image"
        if media_kind != expected_kind:
            raise ValueError("文件内容与扩展名不一致，已阻止导入。")
        grant = LocalFileGrant(
            secrets.token_urlsafe(24),
            path,
            media_kind,
            stat.st_size,
            stat.st_mtime_ns,
            _file_fingerprint(path),
            time.monotonic() + self._lifetime_seconds,
        )
        with self._lock:
            self._grants[grant.grant_id] = grant
            self._purge_locked()
        return grant

    def resolve(self, grant_id: str) -> Path:
        return self.resolve_grant(grant_id).path

    def resolve_grant(self, grant_id: str) -> LocalFileGrant:
        with self._lock:
            self._purge_locked()
            return self._resolve_grant_locked(grant_id)

    def lease_for_task(self, grant_id: str, *, minimum_lifetime_seconds: int) -> LocalFileGrant:
        """Keep an already-authorized source available for one bounded local task.

        A video task can legitimately outlive the short picker grant used for
        ordinary imports. The lease remains in-memory and is still tied to the
        exact file fingerprint, so it does not broaden the local file boundary.
        """

        requested = max(1, int(minimum_lifetime_seconds))
        bounded = min(_MAX_TASK_LEASE_SECONDS, max(self._lifetime_seconds, requested))
        with self._lock:
            self._purge_locked()
            grant = self._resolve_grant_locked(grant_id)
            expires_at = max(grant.expires_at, time.monotonic() + bounded)
            if expires_at <= grant.expires_at:
                return grant
            renewed = replace(grant, expires_at=expires_at)
            self._grants[grant_id] = renewed
            return renewed

    def _resolve_grant_locked(self, grant_id: str) -> LocalFileGrant:
        grant = self._grants.get(grant_id)
        if grant is None:
            raise PermissionError(ApiErrorCode.INVALID_LOCAL_FILE.value)
        if not grant.path.exists() or not grant.path.is_file():
            self._grants.pop(grant_id, None)
            raise FileNotFoundError("授权的本地资料已不存在。")
        stat = grant.path.stat()
        if (
            stat.st_size != grant.size
            or stat.st_mtime_ns != grant.modified_ns
            or _sniff_media_kind(grant.path) != grant.media_kind
            or _file_fingerprint(grant.path) != grant.fingerprint
        ):
            self._grants.pop(grant_id, None)
            raise PermissionError(ApiErrorCode.INVALID_LOCAL_FILE.value)
        return grant

    def materialize_grant(self, grant_id: str, destination_root: Path, expected_kinds: set[str]) -> tuple[Path, LocalFileGrant]:
        """Copy an unchanged grant into app-controlled storage for queued work."""

        grant = self.resolve_grant(grant_id)
        if grant.media_kind not in expected_kinds:
            raise PermissionError(ApiErrorCode.INVALID_LOCAL_FILE.value)
        destination_root.mkdir(parents=True, exist_ok=True)
        snapshot = destination_root / f"authorized_{secrets.token_hex(12)}{grant.path.suffix.lower()}"
        try:
            shutil.copyfile(grant.path, snapshot)
            if (
                _file_fingerprint(snapshot) != grant.fingerprint
                or _sniff_media_kind(snapshot) != grant.media_kind
            ):
                raise PermissionError(ApiErrorCode.INVALID_LOCAL_FILE.value)
            self.resolve_grant(grant_id)
            _preflight_media(snapshot, grant.media_kind)
            return snapshot, grant
        except Exception:
            snapshot.unlink(missing_ok=True)
            raise

    def _purge_locked(self) -> None:
        now = time.monotonic()
        for key, grant in list(self._grants.items()):
            if grant.expires_at <= now:
                self._grants.pop(key, None)


def _sniff_media_kind(path: Path) -> str:
    with path.open("rb") as stream:
        header = stream.read(32)
    if header.startswith(b"%PDF-"):
        return "report"
    if (
        header.startswith(b"\xff\xd8\xff")
        or header.startswith(b"\x89PNG\r\n\x1a\n")
        or header.startswith(b"BM")
        or header.startswith((b"II*\x00", b"MM\x00*"))
        or (header.startswith(b"RIFF") and header[8:12] == b"WEBP")
    ):
        return "image"
    if (
        len(header) >= 12 and header[4:8] == b"ftyp"
        or header.startswith(b"\x1aE\xdf\xa3")
        or (header.startswith(b"RIFF") and header[8:12] == b"AVI ")
    ):
        return "video"
    suffix = path.suffix.lower()
    if suffix in {".docx", ".xlsx"} and header.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
            if suffix == ".docx" and "word/document.xml" in names:
                return "document"
            if suffix == ".xlsx" and "xl/workbook.xml" in names:
                return "document"
        except (OSError, zipfile.BadZipFile):
            return "unknown"
    if suffix in {".txt", ".md", ".json", ".csv"} and b"\x00" not in header:
        return "document"
    return "unknown"


def _file_fingerprint(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _preflight_media(path: Path, media_kind: str) -> None:
    if media_kind == "document":
        return
    if media_kind == "video":
        return
    if media_kind == "report":
        try:
            import fitz

            with fitz.open(path) as document:
                if document.page_count < 1 or document.page_count > 20:
                    raise ValueError("PDF 页数必须在 1 到 20 页之间。")
                total_pixels = 0
                for page in document:
                    pixels = int(page.rect.width * 2) * int(page.rect.height * 2)
                    if pixels <= 0 or pixels > 40_000_000:
                        raise ValueError("PDF 单页栅格化尺寸过大，已阻止 OCR。")
                    total_pixels += pixels
                if total_pixels > 80_000_000:
                    raise ValueError("PDF 总栅格化规模过大，已阻止 OCR。")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF 结构无效或无法安全读取。") from exc
        return
    try:
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
            if width <= 0 or height <= 0 or width > 16_384 or height > 16_384 or width * height > 40_000_000:
                raise ValueError("图片像素尺寸过大，已阻止解码。")
            image.verify()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("图片结构无效或无法安全读取。") from exc

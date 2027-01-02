import hashlib
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, PayloadTooLargeError

logger = logging.getLogger(__name__)

# Allowed MIME types mapped per extension (generic octet-stream is allowed only when magic-byte checks pass).
ALLOWED_CONTENT_TYPES: dict[str, set[str]] = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "application/octet-stream",
    },
    ".md": {
        "text/markdown",
        "text/plain",
        "text/x-markdown",
        "application/octet-stream",
    },
}

_ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


@dataclass(frozen=True)
class StoredFile:
    original_filename: str
    content_type: str
    relative_storage_path: str
    file_size_bytes: int
    sha256_checksum: str


class StorageService:
    """Validates and persists uploaded policy files safely within UPLOAD_DIR."""

    def __init__(self, base_dir: Path | None = None, max_size_bytes: int | None = None) -> None:
        settings = get_settings()
        self.base_dir = (base_dir if base_dir is not None else settings.upload_dir).resolve()
        self.max_size_bytes = (
            max_size_bytes if max_size_bytes is not None else settings.max_upload_size_bytes
        )
        self.allowed_extensions = tuple(ext.lower() for ext in settings.allowed_upload_extensions)

    def _sanitize_filename(self, raw_filename: str | None) -> tuple[str, str]:
        if not raw_filename or "\x00" in raw_filename:
            raise BadRequestError("Uploaded file must have a valid filename")

        safe_name = Path(raw_filename.replace("\\", "/")).name.strip()
        if not safe_name or safe_name in {".", ".."}:
            raise BadRequestError("Uploaded file must have a valid filename")

        ext = Path(safe_name).suffix.lower()
        if ext not in self.allowed_extensions:
            allowed = ", ".join(self.allowed_extensions)
            raise BadRequestError(f"Unsupported file type '{ext or 'none'}'. Allowed types: {allowed}")

        return safe_name, ext

    def _validate_content_signature(self, data: bytes, ext: str, content_type: str) -> str:
        allowed_mimes = ALLOWED_CONTENT_TYPES.get(ext, set())
        normalized_mime = content_type.split(";")[0].strip().lower() or "application/octet-stream"
        if allowed_mimes and normalized_mime not in allowed_mimes:
            raise BadRequestError(
                f"Content type '{normalized_mime}' is not valid for '{ext}' files"
            )

        if ext == ".pdf" and not data.startswith(b"%PDF-"):
            raise BadRequestError("Uploaded .pdf file does not have a valid PDF header")

        if ext == ".docx" and not data.startswith(_ZIP_SIGNATURES):
            raise BadRequestError("Uploaded .docx file does not have a valid DOCX archive header")

        if ext == ".md":
            if b"\x00" in data:
                raise BadRequestError("Uploaded .md file must be plain UTF-8 text")
            try:
                data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BadRequestError("Uploaded .md file must be valid UTF-8 text") from exc

        return normalized_mime[:150]

    async def save_upload(
        self,
        *,
        upload: UploadFile,
        document_id: uuid.UUID,
        version_number: int,
    ) -> StoredFile:
        safe_name, ext = self._sanitize_filename(upload.filename)
        raw_content_type = upload.content_type or "application/octet-stream"

        # Bounded read prevents buffering huge files in memory.
        data = await upload.read(self.max_size_bytes + 1)
        if not data:
            raise BadRequestError("Uploaded file cannot be empty")
        if len(data) > self.max_size_bytes:
            raise PayloadTooLargeError(
                f"File exceeds maximum allowed size of {self.max_size_bytes} bytes"
            )

        normalized_content_type = self._validate_content_signature(data, ext, raw_content_type)

        checksum = hashlib.sha256(data).hexdigest()
        doc_dir = (self.base_dir / str(document_id)).resolve()
        if not doc_dir.is_relative_to(self.base_dir):
            raise BadRequestError("Invalid storage path")

        doc_dir.mkdir(parents=True, exist_ok=True)
        stored_name = f"v{version_number}_{uuid.uuid4().hex}{ext}"
        target_path = (doc_dir / stored_name).resolve()
        if not target_path.is_relative_to(self.base_dir):
            raise BadRequestError("Invalid storage path")

        target_path.write_bytes(data)
        relative_path = target_path.relative_to(self.base_dir).as_posix()

        return StoredFile(
            original_filename=safe_name,
            content_type=normalized_content_type,
            relative_storage_path=relative_path,
            file_size_bytes=len(data),
            sha256_checksum=checksum,
        )

    def remove_file(self, relative_storage_path: str | None) -> bool:
        if not relative_storage_path:
            return False

        target_path = (self.base_dir / relative_storage_path).resolve()
        if not target_path.is_relative_to(self.base_dir):
            logger.warning("Refused to delete path outside upload directory")
            return False

        if target_path.is_file():
            target_path.unlink()
            parent = target_path.parent
            if parent != self.base_dir and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
            return True

        return False

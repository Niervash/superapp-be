import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.core.config import get_settings

ALLOWED_DOCUMENTS: dict[str, tuple[str, tuple[bytes, ...]]] = {
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".doc": ("application/msword", (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        (b"PK\x03\x04",),
    ),
}
ALLOWED_EXTENSIONS_LABEL = "PDF, DOC, atau DOCX"


class DocumentValidationError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class StoredDocument:
    storage_name: str
    original_name: str
    content_type: str
    size: int


def resolve_storage_dir() -> Path:
    """Resolve protected archive storage directory, relative to backend root."""
    settings = get_settings()
    configured = settings.ARSIP_UPLOAD_DIR.strip() or "storage/arsip-surat"
    path = Path(configured).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[3] / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sanitize_filename(filename: str) -> str:
    raw_name = filename.replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in raw_name if ch >= " " and ch != "\x7f").strip()
    if not cleaned:
        return "dokumen"
    if len(cleaned) > 200:
        stem = Path(cleaned).stem[:190]
        suffix = Path(cleaned).suffix
        cleaned = f"{stem}{suffix}"
    return cleaned


def _validate_file_signature(extension: str, data: bytes) -> None:
    _, signatures = ALLOWED_DOCUMENTS[extension]
    if not any(data.startswith(signature) for signature in signatures):
        raise DocumentValidationError(
            f"Isi file tidak sesuai dengan format {extension.lstrip('.').upper()}."
        )


async def store_document(upload: UploadFile) -> StoredDocument:
    """Validate and save an uploaded archive document with a server-generated filename."""
    settings = get_settings()
    max_size_mb = max(1, settings.ARSIP_MAX_DOCUMENT_MB)
    max_size = max_size_mb * 1024 * 1024

    original_name = _sanitize_filename(upload.filename or "")
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_DOCUMENTS:
        raise DocumentValidationError(f"Format dokumen harus {ALLOWED_EXTENSIONS_LABEL}.")

    data = await upload.read(max_size + 1)
    if not data:
        raise DocumentValidationError("File dokumen kosong atau tidak dapat dibaca.")
    if len(data) > max_size:
        raise DocumentValidationError(
            f"Ukuran dokumen melebihi batas {max_size_mb} MB.", status_code=413
        )

    _validate_file_signature(extension, data)
    content_type = ALLOWED_DOCUMENTS[extension][0]
    storage_name = f"{uuid.uuid4().hex}{extension}"
    directory = resolve_storage_dir()
    temp_path = directory / f".{storage_name}.tmp"
    target_path = directory / storage_name

    try:
        temp_path.write_bytes(data)
        temp_path.replace(target_path)
    except OSError as exc:
        temp_path.unlink(missing_ok=True)
        target_path.unlink(missing_ok=True)
        raise DocumentValidationError(
            "Gagal menyimpan dokumen ke penyimpanan server.", status_code=500
        ) from exc

    return StoredDocument(
        storage_name=storage_name,
        original_name=original_name,
        content_type=content_type,
        size=len(data),
    )


def resolve_document_path(storage_name: str) -> Path:
    directory = resolve_storage_dir().resolve()
    candidate = (directory / storage_name).resolve()
    if candidate.parent != directory:
        raise DocumentValidationError("Lokasi dokumen tidak valid.", status_code=404)
    return candidate


def delete_document(storage_name: str | None) -> None:
    if not storage_name:
        return
    try:
        resolve_document_path(storage_name).unlink(missing_ok=True)
    except (OSError, DocumentValidationError):
        pass

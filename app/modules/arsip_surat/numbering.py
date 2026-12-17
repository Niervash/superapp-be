import re
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.modules.arsip_surat.models import (
    GLOBAL_NUMBER_SCOPE,
    ArsipSurat,
    ArsipSuratCounter,
)
from app.modules.arsip_surat.service import normalize_letter_number

CODE_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
TOKEN_PATTERN = re.compile(r"\{([^{}]*)\}")
NUMBER_TOKEN_PATTERN = re.compile(r"^nomor:(\d{1,2})$")
ROMAN_MONTHS = (
    "I",
    "II",
    "III",
    "IV",
    "V",
    "VI",
    "VII",
    "VIII",
    "IX",
    "X",
    "XI",
    "XII",
)
ALLOWED_STATIC_TOKENS = {"kode", "bulan", "bulan_romawi", "tahun", "tahun_2"}


class NumberingError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def validate_category_name(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise NumberingError("Nama kategori surat wajib diisi.")
    if len(cleaned) > 100:
        raise NumberingError("Nama kategori surat maksimal 100 karakter.")
    return cleaned


def normalize_category_code(value: str) -> str:
    return value.strip().lower()


def validate_category_code(value: str) -> tuple[str, str]:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise NumberingError("Kode kategori surat wajib diisi.")
    if len(cleaned) > 30:
        raise NumberingError("Kode kategori surat maksimal 30 karakter.")
    if not CODE_PATTERN.fullmatch(cleaned):
        raise NumberingError(
            "Kode kategori hanya boleh berisi huruf, angka, titik, garis bawah, atau tanda hubung."
        )
    return cleaned, normalize_category_code(cleaned)


def validate_number_format(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise NumberingError("Format nomor surat wajib diisi.")
    if len(cleaned) > 120:
        raise NumberingError("Format nomor surat maksimal 120 karakter.")

    outside_tokens = TOKEN_PATTERN.sub("", cleaned)
    if "{" in outside_tokens or "}" in outside_tokens:
        raise NumberingError("Kurung kurawal pada format nomor tidak lengkap atau tidak valid.")

    has_number = False
    for token in TOKEN_PATTERN.findall(cleaned):
        if token == "nomor":
            has_number = True
            continue
        padded = NUMBER_TOKEN_PATTERN.fullmatch(token)
        if padded:
            width = int(padded.group(1))
            if width < 1 or width > 10:
                raise NumberingError(
                    "Lebar token nomor harus antara 1 dan 10, contoh {nomor:3}."
                )
            has_number = True
            continue
        if token not in ALLOWED_STATIC_TOKENS:
            raise NumberingError(
                f"Token format tidak dikenal: {{{token}}}. Gunakan {{nomor}}, {{nomor:3}}, "
                "{kode}, {bulan}, {bulan_romawi}, {tahun}, atau {tahun_2}."
            )
    if not has_number:
        raise NumberingError(
            "Format nomor wajib memuat token nomor, misalnya {nomor} atau {nomor:3}."
        )
    return cleaned


def render_number_format(
    number_format: str,
    *,
    sequence: int,
    code: str,
    letter_date: date,
) -> str:
    def replace_token(match: re.Match[str]) -> str:
        token = match.group(1)
        if token == "nomor":
            return str(sequence)
        padded = NUMBER_TOKEN_PATTERN.fullmatch(token)
        if padded:
            return str(sequence).zfill(int(padded.group(1)))
        if token == "kode":
            return code
        if token == "bulan":
            return f"{letter_date.month:02d}"
        if token == "bulan_romawi":
            return ROMAN_MONTHS[letter_date.month - 1]
        if token == "tahun":
            return f"{letter_date.year:04d}"
        if token == "tahun_2":
            return f"{letter_date.year % 100:02d}"
        raise NumberingError(f"Token format tidak dikenal: {{{token}}}.")

    rendered = TOKEN_PATTERN.sub(replace_token, number_format)
    rendered = " ".join(rendered.strip().split())
    if not rendered:
        raise NumberingError("Format nomor surat menghasilkan nomor kosong.")
    if len(rendered) > 120:
        raise NumberingError(
            "Nomor surat yang dihasilkan melebihi 120 karakter. Persingkat format kategori."
        )
    return rendered


def _number_taken(db: Session, rendered_number: str) -> bool:
    normalized = normalize_letter_number(rendered_number)
    return (
        db.scalar(
            select(ArsipSurat.id)
            .where(ArsipSurat.number_normalized == normalized)
            .limit(1)
        )
        is not None
    )


def preview_next_number(
    db: Session,
    *,
    number_format: str,
    code: str,
    letter_date: date | None = None,
) -> tuple[int, str]:
    """Preview the next free global sequence without reserving or incrementing it."""
    effective_date = letter_date or date.today()
    counter = db.get(ArsipSuratCounter, GLOBAL_NUMBER_SCOPE)
    sequence = (counter.last_number if counter else 0) + 1
    while True:
        rendered = render_number_format(
            number_format,
            sequence=sequence,
            code=code,
            letter_date=effective_date,
        )
        if not _number_taken(db, rendered):
            return sequence, rendered
        sequence += 1


def _lock_global_counter(db: Session) -> ArsipSuratCounter:
    stmt = (
        select(ArsipSuratCounter)
        .where(ArsipSuratCounter.scope == GLOBAL_NUMBER_SCOPE)
        .with_for_update()
    )
    counter = db.scalar(stmt)
    if counter is not None:
        return counter

    now = datetime.now(UTC)
    db.execute(
        pg_insert(ArsipSuratCounter)
        .values(scope=GLOBAL_NUMBER_SCOPE, last_number=0, updated_at=now)
        .on_conflict_do_nothing(index_elements=["scope"])
    )
    counter = db.scalar(stmt)
    if counter is None:
        raise NumberingError(
            "Counter penomoran surat belum tersedia. Jalankan migrasi database.",
            status_code=500,
        )
    return counter


def reserve_next_number(
    db: Session,
    *,
    number_format: str,
    code: str,
    letter_date: date,
) -> tuple[int, str]:
    """Atomically allocate the next global number; caller must commit the transaction."""
    counter = _lock_global_counter(db)
    sequence = counter.last_number + 1
    while True:
        rendered = render_number_format(
            number_format,
            sequence=sequence,
            code=code,
            letter_date=letter_date,
        )
        if not _number_taken(db, rendered):
            counter.last_number = sequence
            counter.updated_at = datetime.now(UTC)
            return sequence, rendered
        sequence += 1

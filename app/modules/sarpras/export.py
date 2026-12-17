import copy
import io
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from docx import Document
from docx.table import _Row

from app.core.config import get_settings
from app.modules.sarpras.models import SaranaSubmission

WIB = timezone(timedelta(hours=7))
BULAN_INDONESIA = [
    "Januari",
    "Februari",
    "Maret",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Agustus",
    "September",
    "Oktober",
    "November",
    "Desember",
]

ITEM_PLACEHOLDER_KEYS = (
    "{{item_no}}",
    "{{item_name}}",
    "{{unit_price}}",
    "{{quantity}}",
    "{{line_total}}",
)


class ExportTemplateError(Exception):
    """Raised when the configured DOCX export template is missing or invalid."""


def resolve_template_path() -> Path:
    """Resolve the DOCX template path from env/config or the built-in default."""
    settings = get_settings()
    configured = settings.SARPRAS_TEMPLATE_PATH.strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            candidates = [Path.cwd() / path, Path(__file__).resolve().parents[3] / path]
            for candidate in candidates:
                if candidate.is_file():
                    return candidate
            return candidates[0]
        return path
    return Path(__file__).resolve().parents[2] / "templates" / "sarpras_submission.docx"


def _format_rupiah(value: Decimal) -> str:
    amount = Decimal(value).quantize(Decimal("0.01"))
    formatted = f"{abs(amount):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    sign = "-" if amount < 0 else ""
    return f"{sign}Rp {formatted}"


def _format_quantity(value: Decimal) -> str:
    quantity = Decimal(value)
    if quantity == quantity.to_integral_value():
        return str(int(quantity))
    text = f"{quantity:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _format_month_label(month_value: str) -> str:
    try:
        year, month = month_value.split("-")
        month_number = int(month)
        if 1 <= month_number <= 12:
            return f"{BULAN_INDONESIA[month_number - 1]} {year}"
    except (ValueError, IndexError):
        pass
    return month_value


def _format_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(WIB).strftime("%d-%m-%Y %H:%M WIB")


def _replace_text(text: str, mapping: dict[str, str]) -> str:
    result = text
    for key, value in mapping.items():
        if key in result:
            result = result.replace(key, value)
    return result


def _replace_in_paragraph(paragraph, mapping: dict[str, str]) -> None:
    if "{{" not in paragraph.text:
        return

    for run in paragraph.runs:
        if "{{" in run.text:
            updated = _replace_text(run.text, mapping)
            if updated != run.text:
                run.text = updated

    full_text = paragraph.text
    if "{{" not in full_text:
        return
    updated_full = _replace_text(full_text, mapping)
    if updated_full == full_text:
        return

    if paragraph.runs:
        paragraph.runs[0].text = updated_full
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(updated_full)


def _iter_tables(container):
    for table in getattr(container, "tables", []):
        yield table
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_tables(cell)


def _iter_paragraphs(container):
    for paragraph in container.paragraphs:
        yield paragraph
    for table in container.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_paragraphs(cell)


def _expand_item_rows(table, item_mappings: list[dict[str, str]]) -> None:
    template_row = None
    for row in table.rows:
        row_text = "\n".join(cell.text for cell in row.cells)
        if any(key in row_text for key in ITEM_PLACEHOLDER_KEYS):
            template_row = row
            break
    if template_row is None:
        return

    template_tr = template_row._tr
    parent = template_tr.getparent()
    for row_mapping in item_mappings:
        new_tr = copy.deepcopy(template_tr)
        template_tr.addprevious(new_tr)
        new_row = _Row(new_tr, table)
        for cell in new_row.cells:
            for paragraph in cell.paragraphs:
                _replace_in_paragraph(paragraph, row_mapping)
    parent.remove(template_tr)


def _build_main_mapping(submission: SaranaSubmission) -> dict[str, str]:
    items = list(submission.items)
    level = submission.education_level
    education_level_label = f"{level.code} — {level.name}"
    return {
        "{{receipt_number}}": submission.receipt_number,
        "{{submitted_at}}": _format_datetime(submission.submitted_at),
        "{{status}}": submission.status,
        "{{teacher_name}}": submission.teacher_name,
        "{{education_level_code}}": level.code,
        "{{education_level_name}}": level.name,
        "{{education_level}}": education_level_label,
        "{{subject}}": submission.subject,
        "{{classroom}}": submission.classroom,
        "{{submission_month}}": submission.submission_month,
        "{{submission_month_label}}": _format_month_label(submission.submission_month),
        "{{item_count}}": str(len(items)),
        "{{total_amount}}": _format_rupiah(submission.total_amount),
        "{{generated_at}}": _format_datetime(datetime.now(UTC)),
    }


def _build_item_mappings(submission: SaranaSubmission) -> list[dict[str, str]]:
    mappings: list[dict[str, str]] = []
    for index, item in enumerate(submission.items, start=1):
        mappings.append(
            {
                "{{item_no}}": str(index),
                "{{item_name}}": item.item_name,
                "{{unit_price}}": _format_rupiah(item.unit_price),
                "{{quantity}}": _format_quantity(item.quantity),
                "{{line_total}}": _format_rupiah(item.line_total),
            }
        )
    return mappings


def render_submission_docx(submission: SaranaSubmission) -> bytes:
    """Render a submission into DOCX using the configured template placeholders."""
    template_path = resolve_template_path()
    if not template_path.is_file():
        raise ExportTemplateError(f"Template ekspor tidak ditemukan di: {template_path}")

    try:
        document = Document(str(template_path))
    except Exception as exc:
        raise ExportTemplateError(
            f"Template ekspor tidak dapat dibaca sebagai dokumen DOCX: {template_path}"
        ) from exc

    containers = [document]
    for section in document.sections:
        containers.extend([section.header, section.footer])

    item_mappings = _build_item_mappings(submission)
    main_mapping = _build_main_mapping(submission)

    for container in containers:
        for table in list(_iter_tables(container)):
            _expand_item_rows(table, item_mappings)

    for container in containers:
        for paragraph in list(_iter_paragraphs(container)):
            _replace_in_paragraph(paragraph, main_mapping)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()

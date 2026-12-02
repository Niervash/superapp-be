import csv
import io
from dataclasses import dataclass
import openpyxl

from app.modules.importer.schemas import ImportErrorRow, ParsedStudentRow
from app.modules.students.schemas import normalize_name


@dataclass
class ParseResult:
    template_type: str
    detected_headers: list[str]
    detected_classroom: str | None
    detected_homeroom_teacher: str | None
    detected_academic_year: str | None
    valid_rows: list[ParsedStudentRow]
    errors: list[ImportErrorRow]


def _cell_str(val: object) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _is_ggis_template(wb: openpyxl.Workbook) -> bool:
    if "Semester 1" not in wb.sheetnames:
        return False
    ws = wb["Semester 1"]
    a5 = _cell_str(ws["A5"].value).lower()
    b9 = _cell_str(ws["B9"].value).lower()
    return a5 == "kelas" and "nama siswa" in b9


def parse_ggis_xlsx(file_bytes: bytes) -> ParseResult:
    """Parse Golden Gate International School attendance template (.xlsx)."""
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    ws = wb["Semester 1"]

    classroom_name = _cell_str(ws["C5"].value)
    homeroom_teacher = _cell_str(ws["C6"].value) or None
    academic_year = _cell_str(ws["Q5"].value) or "2026/2027"

    valid_rows: list[ParsedStudentRow] = []
    errors: list[ImportErrorRow] = []
    seen_in_file: set[str] = set()

    if not classroom_name:
        errors.append(
            ImportErrorRow(
                row_number=5,
                raw_name=None,
                classroom_name=None,
                reason="Nama kelas di sel C5 kosong pada template GGIS.",
            )
        )
        return ParseResult(
            template_type="ggis_xlsx",
            detected_headers=["No", "Nama Siswa"],
            detected_classroom=None,
            detected_homeroom_teacher=homeroom_teacher,
            detected_academic_year=academic_year,
            valid_rows=[],
            errors=errors,
        )

    for row_idx in range(12, ws.max_row + 1):
        col_a = _cell_str(ws.cell(row=row_idx, column=1).value)
        col_b = _cell_str(ws.cell(row=row_idx, column=2).value)

        # Stop when reaching footer summary/legend rows
        lower_a = col_a.lower()
        if lower_a.startswith("jumlah") or lower_a == "keterangan":
            break

        # Skip empty template slots
        if not col_a and not col_b:
            continue

        # Template rows can have numeric No in col A but empty Name in col B (e.g., unused slots)
        if col_a.isdigit() and not col_b:
            continue

        if not col_b:
            errors.append(
                ImportErrorRow(
                    row_number=row_idx,
                    raw_name=col_b or None,
                    classroom_name=classroom_name,
                    reason="Nama siswa kosong.",
                )
            )
            continue

        norm = normalize_name(col_b)
        if norm in seen_in_file:
            errors.append(
                ImportErrorRow(
                    row_number=row_idx,
                    raw_name=col_b,
                    classroom_name=classroom_name,
                    reason="Duplikat nama siswa di dalam berkas yang sama.",
                )
            )
            continue
        seen_in_file.add(norm)

        valid_rows.append(
            ParsedStudentRow(
                row_number=row_idx,
                name=col_b,
                classroom_name=classroom_name,
                homeroom_teacher=homeroom_teacher,
                academic_year=academic_year,
            )
        )

    return ParseResult(
        template_type="ggis_xlsx",
        detected_headers=["No", "Nama Siswa"],
        detected_classroom=classroom_name,
        detected_homeroom_teacher=homeroom_teacher,
        detected_academic_year=academic_year,
        valid_rows=valid_rows,
        errors=errors,
    )


def parse_tabular_file(
    file_bytes: bytes,
    filename: str,
    name_col: str | None = None,
    classroom_col: str | None = None,
    default_classroom: str | None = None,
    academic_year: str = "2026/2027",
) -> ParseResult:
    """Parse flat CSV or XLSX table with configurable column mapping."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    rows_matrix: list[list[str]] = []

    if ext == "csv":
        text = file_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(text))
        rows_matrix = [[_cell_str(c) for c in row] for row in reader]
    elif ext in ("xlsx", "xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        ws = wb.active
        for row in ws.iter_rows(values_only=True):
            rows_matrix.append([_cell_str(c) for c in row])
    else:
        return ParseResult(
            template_type="tabular",
            detected_headers=[],
            detected_classroom=default_classroom,
            detected_homeroom_teacher=None,
            detected_academic_year=academic_year,
            valid_rows=[],
            errors=[ImportErrorRow(row_number=1, reason=f"Format berkas '.{ext}' tidak didukung. Gunakan .xlsx atau .csv.")],
        )

    # Trim leading empty rows
    non_empty = [(idx + 1, r) for idx, r in enumerate(rows_matrix) if any(cell != "" for cell in r)]
    if not non_empty:
        return ParseResult(
            template_type="tabular",
            detected_headers=[],
            detected_classroom=default_classroom,
            detected_homeroom_teacher=None,
            detected_academic_year=academic_year,
            valid_rows=[],
            errors=[ImportErrorRow(row_number=1, reason="Berkas kosong.")],
        )

    header_row_num, headers = non_empty[0]
    header_lower = [h.lower() for h in headers]

    # Auto-resolve columns if not explicitly mapped
    def find_col(explicit: str | None, candidates: tuple[str, ...]) -> int | None:
        if explicit:
            exp_low = explicit.strip().lower()
            if exp_low in header_lower:
                return header_lower.index(exp_low)
        for cand in candidates:
            for i, h in enumerate(header_lower):
                if cand in h:
                    return i
        return None

    name_idx = find_col(name_col, ("nama siswa", "nama", "name", "student"))
    class_idx = find_col(classroom_col, ("kelas", "class", "kelompok", "group"))

    valid_rows: list[ParsedStudentRow] = []
    errors: list[ImportErrorRow] = []
    seen_in_file: set[tuple[str, str]] = set()

    if name_idx is None:
        errors.append(
            ImportErrorRow(
                row_number=header_row_num,
                reason="Kolom nama siswa tidak ditemukan. Pilih pemetaan kolom nama.",
            )
        )
        return ParseResult(
            template_type="tabular",
            detected_headers=headers,
            detected_classroom=default_classroom,
            detected_homeroom_teacher=None,
            detected_academic_year=academic_year,
            valid_rows=[],
            errors=errors,
        )

    for row_num, row in non_empty[1:]:
        raw_name = row[name_idx] if name_idx < len(row) else ""
        raw_class = row[class_idx] if (class_idx is not None and class_idx < len(row)) else ""
        cls_name = raw_class or (default_classroom.strip() if default_classroom else "")

        if not raw_name:
            errors.append(
                ImportErrorRow(
                    row_number=row_num,
                    raw_name=None,
                    classroom_name=cls_name or None,
                    reason="Nama siswa kosong.",
                )
            )
            continue
        if not cls_name:
            errors.append(
                ImportErrorRow(
                    row_number=row_num,
                    raw_name=raw_name,
                    classroom_name=None,
                    reason="Nama kelas kosong.",
                )
            )
            continue

        key = (normalize_name(cls_name), normalize_name(raw_name))
        if key in seen_in_file:
            errors.append(
                ImportErrorRow(
                    row_number=row_num,
                    raw_name=raw_name,
                    classroom_name=cls_name,
                    reason="Duplikat siswa pada kelas yang sama di dalam berkas.",
                )
            )
            continue
        seen_in_file.add(key)

        valid_rows.append(
            ParsedStudentRow(
                row_number=row_num,
                name=raw_name,
                classroom_name=cls_name,
                academic_year=academic_year,
            )
        )

    return ParseResult(
        template_type="tabular",
        detected_headers=headers,
        detected_classroom=default_classroom,
        detected_homeroom_teacher=None,
        detected_academic_year=academic_year,
        valid_rows=valid_rows,
        errors=errors,
    )


def parse_spreadsheet(
    file_bytes: bytes,
    filename: str,
    mode: str = "auto",
    name_col: str | None = None,
    classroom_col: str | None = None,
    default_classroom: str | None = None,
) -> ParseResult:
    """Detect template type (GGIS XLSX vs tabular CSV/XLSX) and parse rows."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if mode in ("auto", "ggis_xlsx") and ext in ("xlsx", "xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        if mode == "ggis_xlsx" or _is_ggis_template(wb):
            return parse_ggis_xlsx(file_bytes)

    return parse_tabular_file(
        file_bytes=file_bytes,
        filename=filename,
        name_col=name_col,
        classroom_col=classroom_col,
        default_classroom=default_classroom,
    )

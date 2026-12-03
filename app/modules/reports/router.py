import calendar
import csv
import io
import uuid
from datetime import date
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_roles, resolve_owner_id
from app.modules.attendance.models import Attendance
from app.modules.attendance.router import (
    _ensure_attendance_classroom_access,
    _get_teacher_assigned_classrooms,
)
from app.modules.auth.models import User
from app.modules.reports.schemas import (
    AttendanceBand,
    RecapPeriod,
    RecapResponse,
    RecapStudentRow,
    RecapSummaryTotals,
)
from app.modules.students.models import Classroom, Student
from app.modules.students.schemas import normalize_name

router = APIRouter(prefix="/reports", tags=["reports"])


def _resolve_date_range(period: RecapPeriod, year: int, month: int) -> tuple[date, date, str]:
    if period == "month":
        last_day = calendar.monthrange(year, month)[1]
        month_names = [
            "Januari", "Februari", "Maret", "April", "Mei", "Juni",
            "Juli", "Agustus", "September", "Oktober", "November", "Desember",
        ]
        return date(year, month, 1), date(year, month, last_day), f"{month_names[month - 1]} {year}"
    if period == "semester_1":
        return date(year, 7, 1), date(year, 12, 31), f"Semester 1 (Jul–Des {year})"
    if period == "semester_2":
        return date(year + 1, 1, 1), date(year + 1, 6, 30), f"Semester 2 (Jan–Jun {year + 1})"
    return date(year, 7, 1), date(year + 1, 6, 30), f"Keseluruhan TA {year}/{year + 1}"


def _band_for_pct(pct: float | None) -> AttendanceBand:
    if pct is None:
        return "none"
    if pct >= 85.0:
        return "high"
    if pct >= 75.0:
        return "medium"
    return "low"


def _build_recap(
    db: Session,
    current_user: User,
    period: RecapPeriod,
    year: int,
    month: int,
    classroom_id: uuid.UUID | None,
    status_filter: str | None,
    q: str | None,
) -> RecapResponse:
    owner_id = resolve_owner_id(current_user)
    start_date, end_date, label = _resolve_date_range(period, year, month)

    allowed_classroom_ids: set[uuid.UUID] | None = None
    if current_user.role == "pengguna":
        if classroom_id is not None:
            _ensure_attendance_classroom_access(db, current_user, classroom_id)
            allowed_classroom_ids = {classroom_id}
        else:
            _, assigned = _get_teacher_assigned_classrooms(db, current_user.id)
            allowed_classroom_ids = {c.id for c in assigned}

    student_stmt = (
        select(Student, Classroom.name)
        .join(Classroom, Student.classroom_id == Classroom.id)
        .where(Student.active.is_(True))
    )
    if allowed_classroom_ids is not None:
        if not allowed_classroom_ids:
            return RecapResponse(
                period=period,
                period_label=label,
                start_date=start_date,
                end_date=end_date,
                totals=RecapSummaryTotals(),
                rows=[],
            )
        student_stmt = student_stmt.where(Student.classroom_id.in_(allowed_classroom_ids))
    if classroom_id is not None:
        student_stmt = student_stmt.where(Student.classroom_id == classroom_id)
    if q and q.strip():
        student_stmt = student_stmt.where(Student.name_normalized.like(f"%{normalize_name(q)}%"))

    student_rows = db.execute(student_stmt.order_by(Classroom.name.asc(), Student.name.asc())).all()
    student_ids = [s.id for s, _ in student_rows]

    counts_by_student: dict[uuid.UUID, dict[str, int]] = {
        sid: {"H": 0, "S": 0, "I": 0, "A": 0} for sid in student_ids
    }

    if student_ids:
        owner_clause = (
            Attendance.owner_id == owner_id if owner_id is not None else Attendance.owner_id.is_(None)
        )
        att_stmt = select(Attendance).where(
            owner_clause,
            Attendance.student_id.in_(student_ids),
            Attendance.attendance_date >= start_date,
            Attendance.attendance_date <= end_date,
        )
        for rec in db.scalars(att_stmt).all():
            if rec.status in counts_by_student[rec.student_id]:
                counts_by_student[rec.student_id][rec.status] += 1

    recap_rows: list[RecapStudentRow] = []
    totals = RecapSummaryTotals()

    for student, cls_name in student_rows:
        c = counts_by_student[student.id]
        if status_filter in ("H", "S", "I", "A") and c[status_filter] == 0:
            continue

        total_filled = c["H"] + c["S"] + c["I"] + c["A"]
        pct = round((c["H"] / total_filled) * 100, 1) if total_filled > 0 else None

        recap_rows.append(
            RecapStudentRow(
                student_id=student.id,
                student_name=student.name,
                classroom_id=student.classroom_id,
                classroom_name=cls_name,
                H=c["H"],
                S=c["S"],
                I=c["I"],
                A=c["A"],
                total_filled=total_filled,
                attendance_pct=pct,
                band=_band_for_pct(pct),
            )
        )
        totals.H += c["H"]
        totals.S += c["S"]
        totals.I += c["I"]
        totals.A += c["A"]
        totals.total_filled += total_filled

    if totals.total_filled > 0:
        totals.attendance_pct = round((totals.H / totals.total_filled) * 100, 1)

    return RecapResponse(
        period=period,
        period_label=label,
        start_date=start_date,
        end_date=end_date,
        totals=totals,
        rows=recap_rows,
    )


@router.get("/recap", response_model=RecapResponse)
def get_recap(
    period: RecapPeriod = Query(default="month"),
    year: int = Query(default=2026, ge=2020, le=2100),
    month: int = Query(default=7, ge=1, le=12),
    classroom_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    return _build_recap(db, current_user, period, year, month, classroom_id, status_filter, q)


@router.get("/export.csv")
def export_recap_csv(
    period: RecapPeriod = Query(default="month"),
    year: int = Query(default=2026, ge=2020, le=2100),
    month: int = Query(default=7, ge=1, le=12),
    classroom_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    recap = _build_recap(db, current_user, period, year, month, classroom_id, status_filter, q)

    buf = io.StringIO()
    # UTF-8 BOM for clean Excel compatibility
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["No", "Nama Siswa", "Kelas", "Periode", "Tanggal Mulai", "Tanggal Selesai", "Hadir (H)", "Sakit (S)", "Izin (I)", "Alpa (A)", "Total Terisi", "% Hadir"])

    for idx, row in enumerate(recap.rows, start=1):
        writer.writerow([
            idx,
            row.student_name,
            row.classroom_name,
            recap.period_label,
            recap.start_date.isoformat(),
            recap.end_date.isoformat(),
            row.H,
            row.S,
            row.I,
            row.A,
            row.total_filled,
            f"{row.attendance_pct:.1f}%" if row.attendance_pct is not None else "-",
        ])

    filename = f"rekap_absensi_{recap.period}_{recap.start_date.isoformat()}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

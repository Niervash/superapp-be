import calendar
import uuid
from datetime import UTC, date, datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import require_roles, resolve_owner_id
from app.core.sync import (
    get_idempotent_response,
    has_optimistic_conflict,
    raise_sync_conflict,
    record_idempotent_response,
)
from app.modules.attendance.models import Attendance
from app.modules.attendance.schemas import (
    AttendanceClassroomOption,
    AttendanceOptionsResponse,
    BatchAttendanceRequest,
    BatchAttendanceResponse,
    DailyAttendanceResponse,
    DailyStudentAttendance,
    MonthlyAttendanceResponse,
    MonthlyDateSummary,
    MonthlyStudentSummary,
    StatusCounts,
)
from app.modules.auth.models import User
from app.modules.students.models import Classroom, Student
from app.modules.teaching.models import TeacherAssignment

router = APIRouter(prefix="/attendance", tags=["attendance"])


def _get_teacher_assigned_classrooms(db: Session, teacher_id: uuid.UUID) -> tuple[bool, list[Classroom]]:
    assignments = list(
        db.scalars(
            select(TeacherAssignment)
            .options(joinedload(TeacherAssignment.classrooms).joinedload(Classroom.education_level))
            .where(
                TeacherAssignment.teacher_id == teacher_id,
                TeacherAssignment.active.is_(True),
            )
        )
        .unique()
        .all()
    )
    classroom_map: dict[uuid.UUID, Classroom] = {}
    for asg in assignments:
        for cls in asg.classrooms:
            if cls.active:
                classroom_map[cls.id] = cls
    sorted_cls = sorted(
        classroom_map.values(),
        key=lambda c: (c.grade_level is None, c.grade_level or 0, c.name.lower()),
    )
    return len(assignments) > 0, sorted_cls


def _ensure_attendance_classroom_access(
    db: Session, current_user: User, classroom_id: uuid.UUID
) -> Classroom:
    if current_user.role == "pengguna":
        _, assigned_classrooms = _get_teacher_assigned_classrooms(db, current_user.id)
        allowed_ids = {c.id for c in assigned_classrooms}
        if classroom_id not in allowed_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Anda tidak ditugaskan untuk mengakses atau mengelola absensi kelas ini.",
            )

    classroom = db.get(Classroom, classroom_id)
    if not classroom:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kelas tidak ditemukan.")
    if not classroom.active and current_user.role == "pengguna":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Kelas ini sedang nonaktif dan tidak dapat diakses.",
        )
    return classroom


def _owner_filter(owner_id: uuid.UUID | None):
    return Attendance.owner_id == owner_id if owner_id is not None else Attendance.owner_id.is_(None)


def _compute_counts(statuses: list[str | None]) -> StatusCounts:
    counts = StatusCounts()
    for st in statuses:
        if st == "H":
            counts.H += 1
        elif st == "S":
            counts.S += 1
        elif st == "I":
            counts.I += 1
        elif st == "A":
            counts.A += 1
        else:
            counts.unmarked += 1
    return counts


@router.get("/options", response_model=AttendanceOptionsResponse)
def get_attendance_options(
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    counts = dict(
        db.execute(
            select(Student.classroom_id, func.count(Student.id))
            .where(Student.active.is_(True))
            .group_by(Student.classroom_id)
        ).all()
    )

    if current_user.role == "pengguna":
        has_assignment, classrooms = _get_teacher_assigned_classrooms(db, current_user.id)
    else:
        has_assignment = True
        classrooms = list(
            db.scalars(
                select(Classroom)
                .options(joinedload(Classroom.education_level))
                .where(Classroom.active.is_(True))
                .order_by(Classroom.grade_level.asc().nulls_last(), Classroom.name.asc())
            ).all()
        )

    return AttendanceOptionsResponse(
        role=current_user.role,
        has_assignment=has_assignment,
        classrooms=[
            AttendanceClassroomOption(
                id=c.id,
                name=c.name,
                grade_level=c.grade_level,
                academic_year=c.academic_year,
                education_level_code=c.education_level.code if c.education_level else None,
                student_count=int(counts.get(c.id, 0)),
            )
            for c in classrooms
        ],
    )


@router.get("/daily", response_model=DailyAttendanceResponse)
def get_daily_attendance(
    classroom_id: uuid.UUID = Query(...),
    attendance_date: date = Query(..., alias="date"),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    owner_id = resolve_owner_id(current_user)
    classroom = _ensure_attendance_classroom_access(db, current_user, classroom_id)

    students = list(
        db.scalars(
            select(Student)
            .where(Student.classroom_id == classroom_id, Student.active.is_(True))
            .order_by(Student.name.asc())
        ).all()
    )
    existing_records = {
        rec.student_id: rec
        for rec in db.scalars(
            select(Attendance).where(
                _owner_filter(owner_id),
                Attendance.classroom_id == classroom_id,
                Attendance.attendance_date == attendance_date,
            )
        ).all()
    }

    items: list[DailyStudentAttendance] = []
    statuses: list[str | None] = []
    for student in students:
        rec = existing_records.get(student.id)
        st = rec.status if rec else None
        statuses.append(st)
        items.append(
            DailyStudentAttendance(
                student_id=student.id,
                student_name=student.name,
                status=st,  # type: ignore[arg-type]
                note=rec.note if rec else None,
                updated_at=rec.updated_at if rec else None,
            )
        )

    return DailyAttendanceResponse(
        classroom_id=classroom.id,
        classroom_name=classroom.name,
        attendance_date=attendance_date,
        is_saved=len(existing_records) > 0,
        counts=_compute_counts(statuses),
        students=items,
    )


@router.get("/monthly", response_model=MonthlyAttendanceResponse)
def get_monthly_attendance(
    classroom_id: uuid.UUID = Query(...),
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    owner_id = resolve_owner_id(current_user)
    classroom = _ensure_attendance_classroom_access(db, current_user, classroom_id)

    last_day = calendar.monthrange(year, month)[1]
    start_date = date(year, month, 1)
    end_date = date(year, month, last_day)

    students = list(
        db.scalars(
            select(Student)
            .where(Student.classroom_id == classroom_id, Student.active.is_(True))
            .order_by(Student.name.asc())
        ).all()
    )
    records = list(
        db.scalars(
            select(Attendance)
            .where(
                _owner_filter(owner_id),
                Attendance.classroom_id == classroom_id,
                Attendance.attendance_date >= start_date,
                Attendance.attendance_date <= end_date,
            )
            .order_by(Attendance.attendance_date.asc())
        ).all()
    )

    date_map: dict[date, MonthlyDateSummary] = {}
    student_map: dict[uuid.UUID, MonthlyStudentSummary] = {
        s.id: MonthlyStudentSummary(student_id=s.id, student_name=s.name, records_by_date={})
        for s in students
    }

    for rec in records:
        ds = date_map.setdefault(rec.attendance_date, MonthlyDateSummary(attendance_date=rec.attendance_date))
        setattr(ds, rec.status, getattr(ds, rec.status) + 1)

        if rec.student_id in student_map:
            sm = student_map[rec.student_id]
            setattr(sm, rec.status, getattr(sm, rec.status) + 1)
            sm.records_by_date[rec.attendance_date.isoformat()] = rec.status  # type: ignore[assignment]

    return MonthlyAttendanceResponse(
        classroom_id=classroom.id,
        classroom_name=classroom.name,
        year=year,
        month=month,
        dates=sorted(date_map.values(), key=lambda d: d.attendance_date),
        students=list(student_map.values()),
    )


@router.put("/batch", response_model=BatchAttendanceResponse)
def upsert_batch_attendance(
    payload: BatchAttendanceRequest,
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    cached_resp = get_idempotent_response(
        db, current_user.id, payload.client_mutation_id, BatchAttendanceResponse
    )
    if cached_resp is not None:
        return cached_resp

    owner_id = resolve_owner_id(current_user)
    classroom = _ensure_attendance_classroom_access(db, current_user, payload.classroom_id)

    student_map = {
        s.id: s
        for s in db.scalars(
            select(Student).where(Student.classroom_id == payload.classroom_id, Student.active.is_(True))
        ).all()
    }
    valid_student_ids = set(student_map.keys())

    existing_map = {
        rec.student_id: rec
        for rec in db.scalars(
            select(Attendance).where(
                _owner_filter(owner_id),
                Attendance.classroom_id == payload.classroom_id,
                Attendance.attendance_date == payload.attendance_date,
            )
        ).all()
    }

    if payload.check_conflicts and not payload.force_overwrite:
        conflicts = []
        for item in payload.records:
            existing = existing_map.get(item.student_id)
            if existing and has_optimistic_conflict(existing.updated_at, item.base_updated_at):
                student = student_map.get(item.student_id)
                conflicts.append(
                    {
                        "student_id": str(item.student_id),
                        "student_name": student.name if student else str(item.student_id),
                        "field": "Absensi",
                        "local_value": item.status,
                        "server_value": existing.status,
                        "server_updated_at": existing.updated_at.isoformat(),
                    }
                )
        if conflicts:
            raise_sync_conflict(conflicts)

    now = datetime.now(UTC)
    saved_statuses: list[str | None] = []

    try:
        for item in payload.records:
            if item.student_id not in valid_student_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Ada siswa yang tidak terdaftar aktif pada kelas ini.",
                )

            existing = existing_map.get(item.student_id)
            if existing:
                existing.status = item.status
                existing.note = item.note.strip() if item.note else None
                existing.updated_by = current_user.id
                existing.updated_at = now
            else:
                db.add(
                    Attendance(
                        owner_id=owner_id,
                        student_id=item.student_id,
                        classroom_id=payload.classroom_id,
                        attendance_date=payload.attendance_date,
                        status=item.status,
                        note=item.note.strip() if item.note else None,
                        created_by=current_user.id,
                        updated_by=current_user.id,
                        created_at=now,
                        updated_at=now,
                    )
                )
            saved_statuses.append(item.status)

        resp = BatchAttendanceResponse(
            classroom_id=payload.classroom_id,
            attendance_date=payload.attendance_date,
            saved_count=len(payload.records),
            counts=_compute_counts(saved_statuses),
        )
        record_idempotent_response(
            db, current_user.id, payload.client_mutation_id, "attendance_batch", resp
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Gagal menyimpan absensi: {exc}")

    return resp

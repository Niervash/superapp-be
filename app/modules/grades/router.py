import uuid
from datetime import UTC, datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import require_roles, resolve_owner_id
from app.modules.auth.models import User
from app.modules.grades.models import StudentGrade
from app.modules.grades.schemas import (
    AccumulationResponse,
    AccumulationStudentRow,
    BatchUhGradeRequest,
    BatchUhGradeResponse,
    GradeClassroomOption,
    GradeOptionsResponse,
    GradeSubjectOption,
    UhGradesResponse,
    UhStudentGradeRow,
)
from app.modules.students.models import Classroom, Student
from app.modules.students.schemas import normalize_name
from app.modules.teaching.models import Subject, TeacherAssignment

router = APIRouter(prefix="/grades", tags=["grades"])


def _owner_filter(owner_id: uuid.UUID | None):
    return StudentGrade.owner_id == owner_id if owner_id is not None else StudentGrade.owner_id.is_(None)


def _get_teacher_assignments(
    db: Session,
    teacher_id: uuid.UUID,
    academic_year: str | None = None,
) -> list[TeacherAssignment]:
    stmt = (
        select(TeacherAssignment)
        .options(
            joinedload(TeacherAssignment.classrooms),
            joinedload(TeacherAssignment.subjects),
        )
        .where(
            TeacherAssignment.teacher_id == teacher_id,
            TeacherAssignment.active.is_(True),
        )
    )
    if academic_year and academic_year.strip():
        stmt = stmt.where(TeacherAssignment.academic_year == academic_year.strip())
    return list(db.scalars(stmt).unique().all())


def _resolve_grade_access(
    db: Session,
    current_user: User,
    subject_id: uuid.UUID,
    classroom_id: uuid.UUID | None = None,
    academic_year: str | None = None,
) -> tuple[Subject, set[uuid.UUID] | None]:
    """Validate subject existence/activity and enforce teacher assignment scope for 'pengguna'."""
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mata pelajaran tidak ditemukan.")
    if not subject.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Mata pelajaran '{subject.name}' sedang nonaktif.",
        )

    if current_user.role != "pengguna":
        return subject, None

    assignments = _get_teacher_assignments(db, current_user.id, academic_year)
    matching = [
        a for a in assignments if any(s.id == subject_id and s.active for s in a.subjects)
    ]
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki penugasan aktif untuk mata pelajaran ini.",
        )

    allowed_classroom_ids = {c.id for a in matching for c in a.classrooms if c.active}
    if not allowed_classroom_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tidak ada kelas aktif yang ditugaskan untuk mata pelajaran ini.",
        )

    if classroom_id is not None and classroom_id not in allowed_classroom_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak ditugaskan untuk mengelola nilai kelas ini pada mata pelajaran tersebut.",
        )

    return subject, allowed_classroom_ids


def _query_active_students(
    db: Session,
    classroom_id: uuid.UUID | None,
    q: str | None,
    allowed_classroom_ids: set[uuid.UUID] | None = None,
):
    stmt = (
        select(Student, Classroom.name)
        .join(Classroom, Student.classroom_id == Classroom.id)
        .where(Student.active.is_(True), Classroom.active.is_(True))
    )
    if allowed_classroom_ids is not None:
        if not allowed_classroom_ids:
            return []
        stmt = stmt.where(Student.classroom_id.in_(allowed_classroom_ids))
    if classroom_id is not None:
        stmt = stmt.where(Student.classroom_id == classroom_id)
    if q and q.strip():
        stmt = stmt.where(Student.name_normalized.like(f"%{normalize_name(q)}%"))
    return db.execute(stmt.order_by(Classroom.name.asc(), Student.name.asc())).all()


@router.get("/options", response_model=GradeOptionsResponse)
def get_grade_options(
    academic_year: str | None = Query(default=None),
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
        all_assignments = _get_teacher_assignments(db, current_user.id, None)
        academic_years = sorted({a.academic_year for a in all_assignments}, reverse=True)
        filtered = (
            [a for a in all_assignments if a.academic_year == academic_year.strip()]
            if academic_year and academic_year.strip()
            else all_assignments
        )

        subject_map: dict[uuid.UUID, Subject] = {}
        subject_years: dict[uuid.UUID, set[str]] = {}
        classroom_map: dict[uuid.UUID, Classroom] = {}
        subject_classrooms: dict[str, set[uuid.UUID]] = {}

        for a in filtered:
            active_cls = [c for c in a.classrooms if c.active]
            for c in active_cls:
                classroom_map[c.id] = c
            for s in a.subjects:
                if not s.active:
                    continue
                subject_map[s.id] = s
                subject_years.setdefault(s.id, set()).add(a.academic_year)
                sc_set = subject_classrooms.setdefault(str(s.id), set())
                for c in active_cls:
                    sc_set.add(c.id)

        subjects_out = [
            GradeSubjectOption(
                id=s.id,
                code=s.code,
                name=s.name,
                academic_years=sorted(subject_years.get(s.id, set()), reverse=True),
            )
            for s in sorted(subject_map.values(), key=lambda item: item.name.lower())
        ]
        classrooms_out = [
            GradeClassroomOption(
                id=c.id,
                name=c.name,
                grade_level=c.grade_level,
                academic_year=c.academic_year,
                student_count=int(counts.get(c.id, 0)),
            )
            for c in sorted(
                classroom_map.values(),
                key=lambda item: (item.grade_level is None, item.grade_level or 0, item.name.lower()),
            )
        ]
        return GradeOptionsResponse(
            role=current_user.role,
            has_assignment=len(all_assignments) > 0,
            academic_years=academic_years,
            subjects=subjects_out,
            classrooms=classrooms_out,
            subject_classrooms={
                sid: sorted(cids, key=str) for sid, cids in subject_classrooms.items()
            },
        )

    # Admin & Petugas: all active subjects & classrooms
    active_subjects = list(
        db.scalars(select(Subject).where(Subject.active.is_(True)).order_by(Subject.name.asc())).all()
    )
    cls_stmt = select(Classroom).where(Classroom.active.is_(True))
    all_active_cls = list(
        db.scalars(cls_stmt.order_by(Classroom.grade_level.asc().nulls_last(), Classroom.name.asc())).all()
    )
    academic_years = sorted({c.academic_year for c in all_active_cls}, reverse=True)
    if academic_year and academic_year.strip():
        target_year = academic_year.strip()
        all_active_cls = [c for c in all_active_cls if c.academic_year == target_year]

    return GradeOptionsResponse(
        role=current_user.role,
        has_assignment=True,
        academic_years=academic_years,
        subjects=[
            GradeSubjectOption(id=s.id, code=s.code, name=s.name, academic_years=academic_years)
            for s in active_subjects
        ],
        classrooms=[
            GradeClassroomOption(
                id=c.id,
                name=c.name,
                grade_level=c.grade_level,
                academic_year=c.academic_year,
                student_count=int(counts.get(c.id, 0)),
            )
            for c in all_active_cls
        ],
        subject_classrooms={},
    )


@router.get("/uh", response_model=UhGradesResponse)
def get_uh_grades(
    subject_id: uuid.UUID = Query(...),
    uh_number: int = Query(..., ge=1, le=6),
    classroom_id: uuid.UUID | None = Query(default=None),
    academic_year: str | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, subject_id, classroom_id, academic_year
    )
    owner_id = resolve_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q, allowed_classroom_ids)
    student_ids = [s.id for s, _ in student_rows]

    grade_map: dict[uuid.UUID, StudentGrade] = {}
    if student_ids:
        grade_map = {
            g.student_id: g
            for g in db.scalars(
                select(StudentGrade).where(
                    _owner_filter(owner_id),
                    StudentGrade.subject_id == subject_id,
                    StudentGrade.uh_number == uh_number,
                    StudentGrade.student_id.in_(student_ids),
                )
            ).all()
        }

    items: list[UhStudentGradeRow] = []
    filled_count = 0
    for student, cls_name in student_rows:
        g = grade_map.get(student.id)
        score = g.score if g else None
        if score is not None:
            filled_count += 1
        items.append(
            UhStudentGradeRow(
                student_id=student.id,
                student_name=student.name,
                classroom_id=student.classroom_id,
                classroom_name=cls_name,
                score=score,
                updated_at=g.updated_at if g else None,
            )
        )

    return UhGradesResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        uh_number=uh_number,
        filled_count=filled_count,
        unfilled_count=len(items) - filled_count,
        students=items,
    )


@router.put("/uh/batch", response_model=BatchUhGradeResponse)
def upsert_uh_grades_batch(
    payload: BatchUhGradeRequest,
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    _, allowed_classroom_ids = _resolve_grade_access(db, current_user, payload.subject_id)

    student_ids = [item.student_id for item in payload.records]
    active_students = {
        s.id: s
        for s in db.scalars(
            select(Student).where(Student.id.in_(student_ids), Student.active.is_(True))
        ).all()
    }
    if len(active_students) != len(set(student_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ada siswa yang tidak ditemukan atau tidak aktif.",
        )

    if allowed_classroom_ids is not None:
        unauthorized = [
            s.name for s in active_students.values() if s.classroom_id not in allowed_classroom_ids
        ]
        if unauthorized:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Ada siswa dari kelas yang tidak ditugaskan kepada Anda untuk mata pelajaran ini.",
            )

    owner_id = resolve_owner_id(current_user)
    existing_map = {
        g.student_id: g
        for g in db.scalars(
            select(StudentGrade).where(
                _owner_filter(owner_id),
                StudentGrade.subject_id == payload.subject_id,
                StudentGrade.uh_number == payload.uh_number,
                StudentGrade.student_id.in_(student_ids),
            )
        ).all()
    }

    now = datetime.now(UTC)
    try:
        for item in payload.records:
            student = active_students[item.student_id]
            existing = existing_map.get(item.student_id)
            if existing:
                existing.score = item.score
                existing.classroom_id = student.classroom_id
                existing.updated_by = current_user.id
                existing.updated_at = now
            elif item.score is not None:
                db.add(
                    StudentGrade(
                        owner_id=owner_id,
                        student_id=item.student_id,
                        classroom_id=student.classroom_id,
                        subject_id=payload.subject_id,
                        uh_number=payload.uh_number,
                        score=item.score,
                        created_by=current_user.id,
                        updated_by=current_user.id,
                        created_at=now,
                        updated_at=now,
                    )
                )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal menyimpan nilai: {exc}",
        )

    return BatchUhGradeResponse(
        subject_id=payload.subject_id,
        uh_number=payload.uh_number,
        saved_count=len(payload.records),
    )


@router.get("/accumulation", response_model=AccumulationResponse)
def get_grades_accumulation(
    subject_id: uuid.UUID = Query(...),
    classroom_id: uuid.UUID | None = Query(default=None),
    academic_year: str | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    subject, allowed_classroom_ids = _resolve_grade_access(
        db, current_user, subject_id, classroom_id, academic_year
    )
    owner_id = resolve_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q, allowed_classroom_ids)
    student_ids = [s.id for s, _ in student_rows]

    scores_by_student: dict[uuid.UUID, dict[int, int | None]] = {sid: {} for sid in student_ids}
    if student_ids:
        for g in db.scalars(
            select(StudentGrade).where(
                _owner_filter(owner_id),
                StudentGrade.subject_id == subject_id,
                StudentGrade.student_id.in_(student_ids),
            )
        ).all():
            scores_by_student[g.student_id][g.uh_number] = g.score

    rows: list[AccumulationStudentRow] = []
    for student, cls_name in student_rows:
        smap = scores_by_student[student.id]
        filled_scores = [smap[i] for i in range(1, 7) if smap.get(i) is not None]
        filled_count = len(filled_scores)
        avg = round(sum(filled_scores) / filled_count, 1) if filled_count > 0 else None

        rows.append(
            AccumulationStudentRow(
                student_id=student.id,
                student_name=student.name,
                classroom_id=student.classroom_id,
                classroom_name=cls_name,
                uh1=smap.get(1),
                uh2=smap.get(2),
                uh3=smap.get(3),
                uh4=smap.get(4),
                uh5=smap.get(5),
                uh6=smap.get(6),
                filled_count=filled_count,
                average=avg,
            )
        )

    return AccumulationResponse(
        subject_id=subject.id,
        subject_name=subject.name,
        rows=rows,
    )

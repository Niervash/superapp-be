import uuid
from datetime import UTC, datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.modules.auth.models import User
from app.modules.grades.models import StudentGrade
from app.modules.grades.schemas import (
    AccumulationResponse,
    AccumulationStudentRow,
    BatchUhGradeRequest,
    BatchUhGradeResponse,
    UhGradesResponse,
    UhStudentGradeRow,
)
from app.modules.students.models import Classroom, Student
from app.modules.students.schemas import normalize_name

router = APIRouter(prefix="/grades", tags=["grades"])


def _resolve_grade_owner_id(user: User) -> uuid.UUID | None:
    """Isolate grades per user for 'pengguna' role; 'admin' and 'petugas' share NULL owner_id."""
    return user.id if user.role == "pengguna" else None


def _owner_filter(owner_id: uuid.UUID | None):
    return StudentGrade.owner_id == owner_id if owner_id is not None else StudentGrade.owner_id.is_(None)


def _query_active_students(db: Session, classroom_id: uuid.UUID | None, q: str | None):
    stmt = (
        select(Student, Classroom.name)
        .join(Classroom, Student.classroom_id == Classroom.id)
        .where(Student.active.is_(True))
    )
    if classroom_id is not None:
        stmt = stmt.where(Student.classroom_id == classroom_id)
    if q and q.strip():
        stmt = stmt.where(Student.name_normalized.like(f"%{normalize_name(q)}%"))
    return db.execute(stmt.order_by(Classroom.name.asc(), Student.name.asc())).all()


@router.get("/uh", response_model=UhGradesResponse)
def get_uh_grades(
    uh_number: int = Query(..., ge=1, le=6),
    classroom_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    owner_id = _resolve_grade_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q)
    student_ids = [s.id for s, _ in student_rows]

    grade_map: dict[uuid.UUID, StudentGrade] = {}
    if student_ids:
        grade_map = {
            g.student_id: g
            for g in db.scalars(
                select(StudentGrade).where(
                    _owner_filter(owner_id),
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
        uh_number=uh_number,
        filled_count=filled_count,
        unfilled_count=len(items) - filled_count,
        students=items,
    )


@router.put("/uh/batch", response_model=BatchUhGradeResponse)
def upsert_uh_grades_batch(
    payload: BatchUhGradeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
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

    owner_id = _resolve_grade_owner_id(current_user)
    existing_map = {
        g.student_id: g
        for g in db.scalars(
            select(StudentGrade).where(
                _owner_filter(owner_id),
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

    return BatchUhGradeResponse(uh_number=payload.uh_number, saved_count=len(payload.records))


@router.get("/accumulation", response_model=AccumulationResponse)
def get_grades_accumulation(
    classroom_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    owner_id = _resolve_grade_owner_id(current_user)
    student_rows = _query_active_students(db, classroom_id, q)
    student_ids = [s.id for s, _ in student_rows]

    scores_by_student: dict[uuid.UUID, dict[int, int | None]] = {sid: {} for sid in student_ids}
    if student_ids:
        for g in db.scalars(
            select(StudentGrade).where(
                _owner_filter(owner_id),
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

    return AccumulationResponse(rows=rows)

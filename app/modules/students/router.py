import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import require_admin, require_roles
from app.modules.auth.models import User
from app.modules.students.models import Classroom, Student
from app.modules.teaching.models import EducationLevel
from app.modules.students.schemas import (
    ClassroomCreate,
    ClassroomOut,
    ClassroomUpdate,
    StudentCreate,
    StudentListResponse,
    StudentOut,
    StudentUpdate,
    normalize_name,
)

router = APIRouter(tags=["students"])


def _classroom_to_out(c: Classroom, student_count: int) -> ClassroomOut:
    return ClassroomOut(
        id=c.id,
        name=c.name,
        homeroom_teacher=c.homeroom_teacher,
        academic_year=c.academic_year,
        education_level_id=c.education_level_id,
        education_level_code=c.education_level.code if c.education_level else None,
        education_level_name=c.education_level.name if c.education_level else None,
        grade_level=c.grade_level,
        active=c.active,
        student_count=student_count,
        created_at=c.created_at,
    )


def _validate_level_and_grade(
    db: Session, education_level_id: uuid.UUID | None, grade_level: int | None
) -> None:
    if education_level_id is None:
        return
    level = db.get(EducationLevel, education_level_id)
    if not level:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Jenjang pendidikan tidak ditemukan.")
    if not level.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Jenjang {level.code} sedang nonaktif.",
        )
    if grade_level is not None and (grade_level < level.min_grade or grade_level > level.max_grade):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tingkat kelas untuk jenjang {level.code} harus antara {level.min_grade} sampai {level.max_grade}.",
        )


@router.get("/classrooms", response_model=list[ClassroomOut])
def list_classrooms(
    active_only: bool = Query(default=False),
    education_level_id: uuid.UUID | None = Query(default=None),
    _: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    stmt = select(Classroom).options(joinedload(Classroom.education_level))
    if active_only:
        stmt = stmt.where(Classroom.active.is_(True))
    if education_level_id is not None:
        stmt = stmt.where(Classroom.education_level_id == education_level_id)
    classrooms = list(db.scalars(stmt.order_by(Classroom.grade_level.asc().nulls_last(), Classroom.name.asc())).all())

    counts = dict(
        db.execute(
            select(Student.classroom_id, func.count(Student.id))
            .where(Student.active.is_(True))
            .group_by(Student.classroom_id)
        ).all()
    )
    return [_classroom_to_out(c, int(counts.get(c.id, 0))) for c in classrooms]


@router.post("/classrooms", response_model=ClassroomOut, status_code=status.HTTP_201_CREATED)
def create_classroom(
    payload: ClassroomCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    clean_name = payload.name.strip()
    existing = db.scalar(select(Classroom).where(func.lower(Classroom.name) == clean_name.lower()))
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Nama kelas sudah terdaftar.")

    _validate_level_and_grade(db, payload.education_level_id, payload.grade_level)

    classroom = Classroom(
        name=clean_name,
        homeroom_teacher=payload.homeroom_teacher.strip() if payload.homeroom_teacher else None,
        academic_year=payload.academic_year.strip(),
        education_level_id=payload.education_level_id,
        grade_level=payload.grade_level,
        active=True,
    )
    db.add(classroom)
    db.commit()
    db.refresh(classroom)
    return _classroom_to_out(classroom, 0)


@router.patch("/classrooms/{classroom_id}", response_model=ClassroomOut)
def update_classroom(
    classroom_id: uuid.UUID,
    payload: ClassroomUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    classroom = db.get(Classroom, classroom_id)
    if not classroom:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kelas tidak ditemukan.")

    if payload.name is not None:
        clean_name = payload.name.strip()
        dup = db.scalar(
            select(Classroom).where(func.lower(Classroom.name) == clean_name.lower(), Classroom.id != classroom_id)
        )
        if dup:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Nama kelas sudah digunakan.")
        classroom.name = clean_name
    if payload.homeroom_teacher is not None:
        classroom.homeroom_teacher = payload.homeroom_teacher.strip() or None
    if payload.academic_year is not None:
        classroom.academic_year = payload.academic_year.strip()
    if "education_level_id" in payload.model_fields_set:
        classroom.education_level_id = payload.education_level_id
    if "grade_level" in payload.model_fields_set:
        classroom.grade_level = payload.grade_level
    if payload.active is not None:
        classroom.active = payload.active

    _validate_level_and_grade(db, classroom.education_level_id, classroom.grade_level)

    db.commit()
    db.refresh(classroom)
    count = db.scalar(
        select(func.count(Student.id)).where(Student.classroom_id == classroom.id, Student.active.is_(True))
    )
    return _classroom_to_out(classroom, int(count or 0))


@router.get("/students", response_model=StudentListResponse)
def list_students(
    classroom_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None),
    active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: User = Depends(require_roles("admin", "petugas", "pengguna")),
    db: Session = Depends(get_db),
):
    base_stmt = select(Student, Classroom.name).join(Classroom, Student.classroom_id == Classroom.id)
    count_stmt = select(func.count(Student.id))

    if classroom_id is not None:
        base_stmt = base_stmt.where(Student.classroom_id == classroom_id)
        count_stmt = count_stmt.where(Student.classroom_id == classroom_id)
    if active is not None:
        base_stmt = base_stmt.where(Student.active.is_(active))
        count_stmt = count_stmt.where(Student.active.is_(active))
    if q and q.strip():
        needle = f"%{normalize_name(q)}%"
        base_stmt = base_stmt.where(Student.name_normalized.like(needle))
        count_stmt = count_stmt.where(Student.name_normalized.like(needle))

    total = int(db.scalar(count_stmt) or 0)
    rows = db.execute(
        base_stmt.order_by(Classroom.name.asc(), Student.name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = [
        StudentOut(
            id=student.id,
            name=student.name,
            classroom_id=student.classroom_id,
            classroom_name=classroom_name,
            active=student.active,
            created_at=student.created_at,
            updated_at=student.updated_at,
        )
        for student, classroom_name in rows
    ]
    return StudentListResponse(items=items, total=total, page=page, page_size=page_size)


@router.post("/students", response_model=StudentOut, status_code=status.HTTP_201_CREATED)
def create_student(
    payload: StudentCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    classroom = db.get(Classroom, payload.classroom_id)
    if not classroom:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kelas tidak ditemukan.")

    norm = normalize_name(payload.name)
    existing = db.scalar(
        select(Student).where(Student.classroom_id == classroom.id, Student.name_normalized == norm)
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Siswa dengan nama ini sudah ada di kelas tersebut.")

    student = Student(
        name=payload.name.strip(),
        name_normalized=norm,
        classroom_id=classroom.id,
        active=True,
    )
    db.add(student)
    db.commit()
    db.refresh(student)
    return StudentOut(
        id=student.id,
        name=student.name,
        classroom_id=student.classroom_id,
        classroom_name=classroom.name,
        active=student.active,
        created_at=student.created_at,
        updated_at=student.updated_at,
    )


@router.patch("/students/{student_id}", response_model=StudentOut)
def update_student(
    student_id: uuid.UUID,
    payload: StudentUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    student = db.get(Student, student_id)
    if not student:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Siswa tidak ditemukan.")

    target_classroom_id = payload.classroom_id or student.classroom_id
    classroom = db.get(Classroom, target_classroom_id)
    if not classroom:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kelas tujuan tidak ditemukan.")

    target_name = payload.name.strip() if payload.name is not None else student.name
    target_norm = normalize_name(target_name)

    dup = db.scalar(
        select(Student).where(
            Student.classroom_id == target_classroom_id,
            Student.name_normalized == target_norm,
            Student.id != student_id,
        )
    )
    if dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nama siswa sudah digunakan di kelas tersebut.",
        )

    student.name = target_name
    student.name_normalized = target_norm
    student.classroom_id = target_classroom_id
    if payload.active is not None:
        student.active = payload.active

    db.commit()
    db.refresh(student)
    return StudentOut(
        id=student.id,
        name=student.name,
        classroom_id=student.classroom_id,
        classroom_name=classroom.name,
        active=student.active,
        created_at=student.created_at,
        updated_at=student.updated_at,
    )

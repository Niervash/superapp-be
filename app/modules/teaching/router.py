import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import require_admin
from app.modules.auth.models import User
from app.modules.students.models import Classroom
from app.modules.students.schemas import normalize_name
from app.modules.teaching.models import EducationLevel, Subject, TeacherAssignment
from app.modules.teaching.schemas import (
    AssignedClassroomSummary,
    AssignedSubjectSummary,
    EducationLevelCreate,
    EducationLevelOut,
    EducationLevelUpdate,
    SubjectCreate,
    SubjectOut,
    SubjectUpdate,
    TeacherAssignmentCreate,
    TeacherAssignmentOut,
    TeacherAssignmentUpdate,
)

router = APIRouter(prefix="/teaching", tags=["teaching"])


def _assignment_to_out(a: TeacherAssignment) -> TeacherAssignmentOut:
    return TeacherAssignmentOut(
        id=a.id,
        teacher_id=a.teacher_id,
        teacher_name=a.teacher.name,
        teacher_username=a.teacher.username,
        teacher_active=a.teacher.active,
        education_level_id=a.education_level_id,
        education_level_code=a.education_level.code,
        education_level_name=a.education_level.name,
        academic_year=a.academic_year,
        notes=a.notes,
        active=a.active,
        classrooms=[
            AssignedClassroomSummary(
                id=c.id,
                name=c.name,
                grade_level=c.grade_level,
                active=c.active,
            )
            for c in a.classrooms
        ],
        subjects=[
            AssignedSubjectSummary(
                id=s.id,
                code=s.code,
                name=s.name,
                active=s.active,
            )
            for s in a.subjects
        ],
        created_at=a.created_at,
        updated_at=a.updated_at,
    )


def _dedupe_uuids(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(ids))


def _load_valid_classrooms(
    db: Session, classroom_ids: list[uuid.UUID], education_level: EducationLevel
) -> list[Classroom]:
    unique_ids = _dedupe_uuids(classroom_ids)
    if not unique_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pilih minimal satu kelas untuk penugasan guru.",
        )
    classrooms = list(db.scalars(select(Classroom).where(Classroom.id.in_(unique_ids))).all())
    found_map = {c.id: c for c in classrooms}
    missing = [str(cid) for cid in unique_ids if cid not in found_map]
    if missing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sebagian kelas tidak ditemukan.")

    inactive = [c.name for c in classrooms if not c.active]
    if inactive:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Kelas berikut sedang nonaktif dan tidak dapat ditugaskan: {', '.join(inactive)}.",
        )

    mismatched = [
        c.name
        for c in classrooms
        if c.education_level_id is not None and c.education_level_id != education_level.id
    ]
    if mismatched:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Kelas {', '.join(mismatched)} tidak sesuai dengan jenjang {education_level.code}.",
        )
    return [found_map[cid] for cid in unique_ids]


def _load_valid_subjects(db: Session, subject_ids: list[uuid.UUID]) -> list[Subject]:
    unique_ids = _dedupe_uuids(subject_ids)
    if not unique_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pilih minimal satu mata pelajaran untuk penugasan guru.",
        )
    subjects = list(db.scalars(select(Subject).where(Subject.id.in_(unique_ids))).all())
    found_map = {s.id: s for s in subjects}
    if len(found_map) != len(unique_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sebagian mata pelajaran tidak ditemukan.",
        )

    inactive = [s.name for s in subjects if not s.active]
    if inactive:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Mata pelajaran berikut sedang nonaktif dan tidak dapat ditugaskan: {', '.join(inactive)}.",
        )
    return [found_map[sid] for sid in unique_ids]


# --- Education Levels (Jenjang) ---


@router.get("/levels", response_model=list[EducationLevelOut])
def list_levels(
    active_only: bool = Query(default=False),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(EducationLevel)
    if active_only:
        stmt = stmt.where(EducationLevel.active.is_(True))
    return list(db.scalars(stmt.order_by(EducationLevel.min_grade.asc(), EducationLevel.code.asc())).all())


@router.post("/levels", response_model=EducationLevelOut, status_code=status.HTTP_201_CREATED)
def create_level(
    payload: EducationLevelCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    clean_code = payload.code.strip().upper()
    existing = db.scalar(select(EducationLevel).where(func.upper(EducationLevel.code) == clean_code))
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Jenjang {clean_code} sudah terdaftar.")

    level = EducationLevel(
        code=clean_code,
        name=payload.name.strip(),
        min_grade=payload.min_grade,
        max_grade=payload.max_grade,
        active=True,
    )
    db.add(level)
    db.commit()
    db.refresh(level)
    return level


@router.patch("/levels/{level_id}", response_model=EducationLevelOut)
def update_level(
    level_id: uuid.UUID,
    payload: EducationLevelUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    level = db.get(EducationLevel, level_id)
    if not level:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Jenjang tidak ditemukan.")

    if payload.code is not None:
        clean_code = payload.code.strip().upper()
        dup = db.scalar(
            select(EducationLevel).where(
                func.upper(EducationLevel.code) == clean_code,
                EducationLevel.id != level_id,
            )
        )
        if dup:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Kode jenjang {clean_code} sudah digunakan.")
        level.code = clean_code

    if payload.name is not None:
        level.name = payload.name.strip()
    if payload.min_grade is not None:
        level.min_grade = payload.min_grade
    if payload.max_grade is not None:
        level.max_grade = payload.max_grade
    if level.max_grade < level.min_grade:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tingkat akhir harus lebih besar atau sama dengan tingkat awal.",
        )
    if payload.active is not None:
        level.active = payload.active

    db.commit()
    db.refresh(level)
    return level


# --- Subjects (Mata Pelajaran) ---


@router.get("/subjects", response_model=list[SubjectOut])
def list_subjects(
    active_only: bool = Query(default=False),
    q: str | None = Query(default=None),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(Subject)
    if active_only:
        stmt = stmt.where(Subject.active.is_(True))
    if q and q.strip():
        like_q = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            Subject.name_normalized.like(like_q) | func.lower(func.coalesce(Subject.code, "")).like(like_q)
        )
    return list(db.scalars(stmt.order_by(Subject.name.asc())).all())


@router.post("/subjects", response_model=SubjectOut, status_code=status.HTTP_201_CREATED)
def create_subject(
    payload: SubjectCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    clean_name = payload.name.strip()
    norm_name = normalize_name(clean_name)
    dup_name = db.scalar(select(Subject).where(Subject.name_normalized == norm_name))
    if dup_name:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Mata pelajaran '{clean_name}' sudah ada.",
        )

    clean_code = payload.code.strip().upper() if payload.code and payload.code.strip() else None
    if clean_code:
        dup_code = db.scalar(select(Subject).where(func.upper(Subject.code) == clean_code))
        if dup_code:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Kode mata pelajaran '{clean_code}' sudah digunakan.",
            )

    subject = Subject(
        code=clean_code,
        name=clean_name,
        name_normalized=norm_name,
        active=True,
    )
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return subject


@router.patch("/subjects/{subject_id}", response_model=SubjectOut)
def update_subject(
    subject_id: uuid.UUID,
    payload: SubjectUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mata pelajaran tidak ditemukan.")

    if payload.name is not None:
        clean_name = payload.name.strip()
        norm_name = normalize_name(clean_name)
        dup_name = db.scalar(
            select(Subject).where(Subject.name_normalized == norm_name, Subject.id != subject_id)
        )
        if dup_name:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Mata pelajaran '{clean_name}' sudah ada.",
            )
        subject.name = clean_name
        subject.name_normalized = norm_name

    if "code" in payload.model_fields_set:
        clean_code = payload.code.strip().upper() if payload.code and payload.code.strip() else None
        if clean_code:
            dup_code = db.scalar(
                select(Subject).where(func.upper(Subject.code) == clean_code, Subject.id != subject_id)
            )
            if dup_code:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Kode mata pelajaran '{clean_code}' sudah digunakan.",
                )
        subject.code = clean_code

    if payload.active is not None:
        subject.active = payload.active

    db.commit()
    db.refresh(subject)
    return subject


# --- Teacher Assignments (Penugasan Guru) ---


@router.get("/assignments", response_model=list[TeacherAssignmentOut])
def list_assignments(
    q: str | None = Query(default=None),
    education_level_id: uuid.UUID | None = Query(default=None),
    classroom_id: uuid.UUID | None = Query(default=None),
    subject_id: uuid.UUID | None = Query(default=None),
    academic_year: str | None = Query(default=None),
    active_only: bool = Query(default=False),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = (
        select(TeacherAssignment)
        .options(
            joinedload(TeacherAssignment.teacher),
            joinedload(TeacherAssignment.education_level),
            joinedload(TeacherAssignment.classrooms),
            joinedload(TeacherAssignment.subjects),
        )
        .order_by(TeacherAssignment.updated_at.desc())
    )

    if active_only:
        stmt = stmt.where(TeacherAssignment.active.is_(True))
    if education_level_id is not None:
        stmt = stmt.where(TeacherAssignment.education_level_id == education_level_id)
    if academic_year and academic_year.strip():
        stmt = stmt.where(TeacherAssignment.academic_year == academic_year.strip())
    if classroom_id is not None:
        stmt = stmt.where(TeacherAssignment.classrooms.any(Classroom.id == classroom_id))
    if subject_id is not None:
        stmt = stmt.where(TeacherAssignment.subjects.any(Subject.id == subject_id))
    if q and q.strip():
        like_q = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            TeacherAssignment.teacher.has(
                func.lower(User.name).like(like_q) | func.lower(User.username).like(like_q)
            )
        )

    rows = list(db.scalars(stmt).unique().all())
    return [_assignment_to_out(a) for a in rows]


@router.post("/assignments", response_model=TeacherAssignmentOut, status_code=status.HTTP_201_CREATED)
def create_assignment(
    payload: TeacherAssignmentCreate,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    teacher = db.get(User, payload.teacher_id)
    if not teacher:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pengguna guru tidak ditemukan.")
    if teacher.role != "pengguna":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Penugasan hanya dapat diberikan kepada pengguna dengan peran guru (pengguna).",
        )
    if not teacher.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Akun guru '{teacher.name}' sedang nonaktif.",
        )

    level = db.get(EducationLevel, payload.education_level_id)
    if not level:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Jenjang pendidikan tidak ditemukan.")
    if not level.active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Jenjang {level.code} sedang nonaktif dan tidak dapat dipilih.",
        )

    clean_year = payload.academic_year.strip()
    duplicate = db.scalar(
        select(TeacherAssignment).where(
            TeacherAssignment.teacher_id == teacher.id,
            TeacherAssignment.education_level_id == level.id,
            TeacherAssignment.academic_year == clean_year,
        )
    )
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Guru {teacher.name} sudah memiliki penugasan pada jenjang {level.code} "
                f"tahun ajaran {clean_year}. Silakan ubah penugasan yang ada."
            ),
        )

    classrooms = _load_valid_classrooms(db, payload.classroom_ids, level)
    subjects = _load_valid_subjects(db, payload.subject_ids)

    assignment = TeacherAssignment(
        teacher_id=teacher.id,
        education_level_id=level.id,
        academic_year=clean_year,
        notes=payload.notes.strip() if payload.notes and payload.notes.strip() else None,
        active=True,
        created_by=current_admin.id,
        updated_by=current_admin.id,
        classrooms=classrooms,
        subjects=subjects,
    )
    db.add(assignment)
    db.commit()
    db.refresh(assignment)
    return _assignment_to_out(assignment)


@router.patch("/assignments/{assignment_id}", response_model=TeacherAssignmentOut)
def update_assignment(
    assignment_id: uuid.UUID,
    payload: TeacherAssignmentUpdate,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    assignment = db.scalar(
        select(TeacherAssignment)
        .options(
            joinedload(TeacherAssignment.teacher),
            joinedload(TeacherAssignment.education_level),
            joinedload(TeacherAssignment.classrooms),
            joinedload(TeacherAssignment.subjects),
        )
        .where(TeacherAssignment.id == assignment_id)
    )
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Penugasan guru tidak ditemukan.")

    target_level = assignment.education_level
    if payload.education_level_id is not None and payload.education_level_id != assignment.education_level_id:
        new_level = db.get(EducationLevel, payload.education_level_id)
        if not new_level:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Jenjang pendidikan tidak ditemukan.")
        if not new_level.active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Jenjang {new_level.code} sedang nonaktif.",
            )
        target_level = new_level

    target_year = payload.academic_year.strip() if payload.academic_year is not None else assignment.academic_year

    if target_level.id != assignment.education_level_id or target_year != assignment.academic_year:
        dup = db.scalar(
            select(TeacherAssignment).where(
                TeacherAssignment.teacher_id == assignment.teacher_id,
                TeacherAssignment.education_level_id == target_level.id,
                TeacherAssignment.academic_year == target_year,
                TeacherAssignment.id != assignment.id,
            )
        )
        if dup:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Guru {assignment.teacher.name} sudah memiliki penugasan pada jenjang {target_level.code} "
                    f"tahun ajaran {target_year}."
                ),
            )
        assignment.education_level_id = target_level.id
        assignment.education_level = target_level
        assignment.academic_year = target_year

    if payload.classroom_ids is not None:
        assignment.classrooms = _load_valid_classrooms(db, payload.classroom_ids, target_level)
    elif target_level.id != assignment.education_level_id:
        # Validate existing classrooms if jenjang changed
        _load_valid_classrooms(db, [c.id for c in assignment.classrooms], target_level)

    if payload.subject_ids is not None:
        assignment.subjects = _load_valid_subjects(db, payload.subject_ids)

    if "notes" in payload.model_fields_set:
        assignment.notes = payload.notes.strip() if payload.notes and payload.notes.strip() else None
    if payload.active is not None:
        assignment.active = payload.active

    assignment.updated_by = current_admin.id
    db.commit()
    db.refresh(assignment)
    return _assignment_to_out(assignment)

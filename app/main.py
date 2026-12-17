from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.modules.arsip_surat.router import router as arsip_surat_router
from app.modules.attendance.router import router as attendance_router
from app.modules.auth.models import User
from app.modules.auth.router import router as auth_router
from app.modules.grades.router import router as grades_router
from app.modules.importer.router import router as importer_router
from app.modules.reports.router import router as reports_router
from app.modules.sarpras.router import router as sarpras_router
from app.modules.students.router import router as students_router
from app.modules.teaching.models import EducationLevel
from app.modules.teaching.router import router as teaching_router
from app.modules.tu.router import router as tu_router


def seed_initial_admin() -> None:
    """Seed an initial admin account from env vars if no users exist yet."""
    settings = get_settings()
    with SessionLocal() as db:
        user_count = db.scalar(select(func.count(User.id))) or 0
        if user_count == 0:
            admin = User(
                name=settings.SEED_ADMIN_NAME,
                username=settings.SEED_ADMIN_USERNAME,
                password_hash=hash_password(settings.SEED_ADMIN_PASSWORD),
                role="admin",
                active=True,
            )
            db.add(admin)
            db.commit()


def seed_default_education_levels() -> None:
    """Ensure default SD, SMP, and SMA education levels exist if table is empty."""
    with SessionLocal() as db:
        level_count = db.scalar(select(func.count(EducationLevel.id))) or 0
        if level_count == 0:
            db.add_all(
                [
                    EducationLevel(code="SD", name="Sekolah Dasar", min_grade=1, max_grade=6, active=True),
                    EducationLevel(code="SMP", name="Sekolah Menengah Pertama", min_grade=7, max_grade=9, active=True),
                    EducationLevel(code="SMA", name="Sekolah Menengah Atas", min_grade=10, max_grade=12, active=True),
                ]
            )
            db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed_initial_admin()
    seed_default_education_levels()
    yield


settings = get_settings()
app = FastAPI(title=settings.APP_NAME, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def healthcheck():
    return {"status": "ok", "app": settings.APP_NAME}


app.include_router(auth_router, prefix="/api")
app.include_router(students_router, prefix="/api")
app.include_router(importer_router, prefix="/api")
app.include_router(attendance_router, prefix="/api")
app.include_router(reports_router, prefix="/api")
app.include_router(grades_router, prefix="/api")
app.include_router(teaching_router, prefix="/api")
app.include_router(sarpras_router, prefix="/api")
app.include_router(arsip_surat_router, prefix="/api")
app.include_router(tu_router, prefix="/api")
